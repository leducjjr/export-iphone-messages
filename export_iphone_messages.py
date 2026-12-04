#!/usr/bin/env python3
"""
export_iphone_messages.py

Reads the newest *unencrypted* iPhone backup made by Apple Devices (or iTunes)
and writes a full Messages export into a NEW time-stamped folder every run:

    <output-root>/Messages_YYYY-MM-DD_HHMMSS/
        messages.csv            one row per message (open in Excel)
        conversations.csv       one row per conversation (participants, counts, date range)
        handles.csv             every phone number / email seen, with matched contact name
        index.html              clickable list of conversations
        conversations/*.html    readable transcript per conversation (photos inline)
        attachments/<conv>/...  photos, videos, voice memos, files (original names)
        raw/sms.db              snapshot of the original databases
        raw/AddressBook.sqlitedb
        export_summary.txt      what was exported, from which backup, and any warnings

Standard library only. Python 3.9+.

Usage examples (Windows):
    py export_iphone_messages.py
    py export_iphone_messages.py --since 2025-01-01
    py export_iphone_messages.py --no-attachments
    py export_iphone_messages.py --output-root "D:\\Archives\\iPhone Messages"
    py export_iphone_messages.py --list-backups
"""
import argparse
import csv
import datetime as dt
import html
import json
import os
import plistlib
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

APPLE_EPOCH = dt.datetime(2001, 1, 1, tzinfo=dt.timezone.utc)

# (domain, relativePath) inside the backup, plus the well-known hashed file names as a fallback
SMS_DB = ("HomeDomain", "Library/SMS/sms.db", "3d0d7e5fb2ce288813306e4d4636395e047a3d28")
ADDRESSBOOK_DB = ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb",
                  "31bb7ba8914766d4ba40d6dfb6113c8b614be442")

TAPBACKS = {
    2000: "\u2764\ufe0f Loved", 2001: "\U0001F44D Liked", 2002: "\U0001F44E Disliked",
    2003: "\U0001F602 Laughed", 2004: "\u203c\ufe0f Emphasized", 2005: "\u2753 Questioned",
    2006: "Reacted", 2007: "Sticker",
}
EFFECTS = {
    "com.apple.MobileSMS.expressivesend.impact": "Slam",
    "com.apple.MobileSMS.expressivesend.loud": "Loud",
    "com.apple.MobileSMS.expressivesend.gentle": "Gentle",
    "com.apple.MobileSMS.expressivesend.invisibleink": "Invisible ink",
    "com.apple.messages.effect.CKConfettiEffect": "Confetti",
    "com.apple.messages.effect.CKFireworksEffect": "Fireworks",
    "com.apple.messages.effect.CKHappyBirthdayEffect": "Balloons",
    "com.apple.messages.effect.CKHeartEffect": "Love",
    "com.apple.messages.effect.CKLasersEffect": "Lasers",
    "com.apple.messages.effect.CKShootingStarEffect": "Shooting star",
    "com.apple.messages.effect.CKSparklesEffect": "Celebration",
    "com.apple.messages.effect.CKSpotlightEffect": "Spotlight",
    "com.apple.messages.effect.CKEchoEffect": "Echo",
}
APP_LABELS = {
    "com.apple.messages.URLBalloonProvider": "Link",
    "com.apple.PassbookUIService.PeerPaymentMessagesExtension": "Apple Cash",
    "com.apple.findmy.FindMyMessagesApp": "Location",
    "com.apple.messages.MSMessageExtensionBalloonPlugin": "App",
    "com.google.Maps.MessagesExtension": "Google Maps",
    "com.apple.Handwriting.HandwritingProvider": "Handwriting",
    "com.apple.DigitalTouchBalloonProvider": "Digital Touch",
    "com.apple.Stickers.UserGenerated.MessagesExtension": "Sticker",
}
INLINE_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
INLINE_VIDEO_EXT = {".mp4", ".mov", ".m4v"}
INLINE_AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac"}


# --------------------------------------------------------------------------- helpers
def log(msg):
    print(msg, flush=True)


def safe_name(s, maxlen=80):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s or "").strip(" .")
    return (s[:maxlen].rstrip(" .") or "untitled")


def apple_time(v):
    """Messages stores nanoseconds since 2001-01-01 (older iOS: seconds)."""
    if v in (None, 0, "0"):
        return None
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    if v <= 0:                     # placeholder values (e.g. INT64_MIN) used by iOS for "no date"
        return None
    secs = v / 1e9 if v > 100_000_000_000 else v
    try:
        t = APPLE_EPOCH + dt.timedelta(seconds=secs)
    except OverflowError:
        return None
    if t > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=366):
        return None
    return t


def fmt_local(t):
    return t.astimezone().strftime("%Y-%m-%d %H:%M:%S") if t else ""


def fmt_utc(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def norm_handle(h):
    """Normalise a phone number / email so backup handles match address-book entries."""
    h = (h or "").strip()
    if "@" in h:
        return h.lower()
    digits = re.sub(r"\D", "", h)
    return digits[-10:] if len(digits) >= 10 else digits


def canonical_handle(h):
    """
    One spelling per phone number / email, so '8325550123', '18325550123' and
    '+18325550123' (or 'Name@Mail.com' vs 'name@mail.com') become the same conversation.
    US/Canada numbers become +1XXXXXXXXXX; short codes and other numbers are left as digits.
    """
    h = (h or "").strip()
    if not h:
        return ""
    if "@" in h:
        return h.lower()
    if not re.fullmatch(r"[+\d\s().\-]+", h):     # sender IDs with letters (e.g. AB1234) stay as-is
        return h
    digits = re.sub(r"\D", "", h)
    if not digits:
        return h
    if len(digits) == 10 and digits[0] in "23456789":
        return "+1" + digits
    if len(digits) == 11 and digits[0] == "1" and digits[1] in "23456789":
        return "+" + digits
    if h.startswith("+"):
        return "+" + digits
    return digits


def pretty_number(h):
    """+18325550123 -> +1 (832) 555-0123; anything else is returned unchanged."""
    m = re.fullmatch(r"\+1(\d{3})(\d{3})(\d{4})", h or "")
    return f"+1 ({m.group(1)}) {m.group(2)}-{m.group(3)}" if m else (h or "")


def decode_attributed_body(blob):
    """
    Newer iOS versions often leave message.text empty and keep the text only in
    attributedBody, an NSArchiver 'typedstream' of an NSAttributedString.
    The plain string follows the 'NSString' class marker and a '+' byte, prefixed
    by its length (0x81 = 2-byte length follows, 0x82 = 4-byte length follows).
    """
    if not blob:
        return ""
    b = bytes(blob)
    i = b.find(b"NSString")
    if i < 0:
        return ""
    j = b.find(b"\x2b", i + 8, i + 24)
    if j < 0:
        return ""
    j += 1
    if j >= len(b):
        return ""
    n = b[j]
    if n == 0x81:
        length, start = int.from_bytes(b[j + 1:j + 3], "little"), j + 3
    elif n == 0x82:
        length, start = int.from_bytes(b[j + 1:j + 5], "little"), j + 5
    else:
        length, start = n, j + 1
    return b[start:start + length].decode("utf-8", "replace")


def table_columns(con, table):
    try:
        return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def select_cols(wanted, available, prefix=""):
    return ", ".join(f"{prefix}{c}" if c in available else f"NULL AS {c}" for c in wanted)


# --------------------------------------------------------------------------- classification
TOLL_FREE = {"800", "833", "844", "855", "866", "877", "888"}


def handle_kind(h):
    """Kind of a canonical handle: phone, email, shortcode, alpha (letters), tollfree, carrier."""
    if not h:
        return "unknown"
    if "@" in h:
        return "email"
    if not re.fullmatch(r"\+?\d+", h):
        return "alpha"
    d = h.lstrip("+")
    if len(d) <= 6:
        return "shortcode"
    if h.startswith("+1") and len(d) == 11 and d[1:4] in TOLL_FREE:
        return "tollfree"
    if re.fullmatch(r"[89]000\d{8}", d):
        return "carrier"
    return "phone"


def override_key(v):
    v = (v or "").strip()
    return canonical_handle(v) if re.fullmatch(r"[+\d\s().\-]+", v) else v.lower()


def load_overrides(path):
    """conversation_categories.csv: columns 'match' (conversation name or number) and 'category'."""
    ov = {}
    if not path or not Path(path).exists():
        return ov
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            cat = (row.get("category") or "").strip().lower()
            key = override_key(row.get("match") or row.get("conversation"))
            if key and cat in ("people", "automated"):
                ov[key] = cat
    return ov


def classify(conv_name, handles_set, is_group, sent_count, has_contact, overrides):
    """Return (category, reason). category is 'people' or 'automated'."""
    for k in [override_key(conv_name)] + [override_key(h) for h in handles_set]:
        if k in overrides:
            return overrides[k], "your override"
    if is_group:
        return "people", "group chat"
    kinds = {handle_kind(h) for h in handles_set} or {"unknown"}
    if "phone" in kinds:
        return "people", ""
    if kinds & {"shortcode", "alpha", "tollfree", "carrier"}:
        label = {"shortcode": "short code", "alpha": "sender ID", "tollfree": "toll-free number",
                 "carrier": "carrier/system number"}
        return "automated", ", ".join(label[k] for k in sorted(kinds & set(label)))
    if kinds == {"email"} and not has_contact and sent_count == 0:
        return "automated", "unknown email, never replied"
    return "people", ""


# --------------------------------------------------------------------------- previous export
def find_previous_export(out):
    prev = sorted(d for d in out.parent.glob("Messages_*")
                  if d.is_dir() and d.name < out.name and (d / "messages.csv").exists())
    return prev[-1] if prev else None


def load_previous_export(d):
    info = {"folder": d, "guids": {}, "handles": set(), "summary": {}}
    try:
        info["summary"] = json.loads((d / "export_summary.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    with open(d / "messages.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row.get("guid"):
                info["guids"][row["guid"]] = (row.get("conversation", ""), canonical_handle(row.get("contact_number", "")),
                                              row.get("date_local", ""), row.get("text", "")[:200])
    if (d / "handles.csv").exists():
        with open(d / "handles.csv", newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                info["handles"].add(canonical_handle(row.get("handle", "")))
    return info


# --------------------------------------------------------------------------- backups
def default_backup_roots():
    home = Path.home()
    roots = [home / "Apple" / "MobileSync" / "Backup"]                      # Apple Devices app
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "Apple Computer" / "MobileSync" / "Backup")  # iTunes
    roots.append(home / "Library" / "Application Support" / "MobileSync" / "Backup")  # macOS
    return [r for r in roots if r.is_dir()]


def read_plist(path):
    try:
        with open(path, "rb") as f:
            return plistlib.load(f)
    except Exception:
        return {}


def describe_backup(d):
    info = read_plist(d / "Info.plist")
    manifest = read_plist(d / "Manifest.plist")
    last = info.get("Last Backup Date")
    if isinstance(last, dt.datetime):
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
    else:
        last = dt.datetime.fromtimestamp(d.stat().st_mtime, dt.timezone.utc)
    return {
        "path": d,
        "device_name": info.get("Device Name") or info.get("Display Name") or d.name,
        "product": info.get("Product Type", ""),
        "ios": info.get("Product Version", ""),
        "last_backup": last,
        "encrypted": bool(manifest.get("IsEncrypted", False)),
    }


def find_backups(roots):
    found = []
    for root in roots:
        for d in root.iterdir():
            if d.is_dir() and (d / "Manifest.db").exists():
                found.append(describe_backup(d))
    return sorted(found, key=lambda b: b["last_backup"], reverse=True)


class Backup:
    def __init__(self, path):
        self.path = Path(path)
        self.manifest = sqlite3.connect(str(self.path / "Manifest.db"))

    def file_path(self, file_id):
        p = self.path / file_id[:2] / file_id
        if p.exists():
            return p
        p = self.path / file_id            # very old flat layout
        return p if p.exists() else None

    def locate(self, domain, rel, fallback_id=None):
        row = self.manifest.execute(
            "SELECT fileID FROM Files WHERE domain=? AND relativePath=?", (domain, rel)).fetchone()
        if row:
            p = self.file_path(row[0])
            if p:
                return p
        return self.file_path(fallback_id) if fallback_id else None

    def attachment_index(self):
        idx = {}
        q = ("SELECT fileID, relativePath FROM Files WHERE domain='MediaDomain' "
             "AND (relativePath LIKE 'Library/SMS/%')")
        for fid, rel in self.manifest.execute(q):
            idx[rel] = fid
        return idx


def attachment_relpath(fn):
    if not fn:
        return None
    fn = fn.replace("\\", "/")
    for p in ("~/", "/private/var/mobile/", "/var/mobile/"):
        if fn.startswith(p):
            return fn[len(p):]
    return fn.lstrip("/")


# --------------------------------------------------------------------------- contacts
def load_contacts(path):
    names = {}
    if not path:
        return names
    try:
        con = sqlite3.connect(str(path))
        q = ("SELECT p.First, p.Last, p.Organization, p.Nickname, mv.value "
             "FROM ABPerson p JOIN ABMultiValue mv ON mv.record_id = p.ROWID "
             "WHERE mv.property IN (3, 4) AND mv.value IS NOT NULL")
        for first, last, org, nick, val in con.execute(q):
            name = " ".join(x for x in (first, last) if x) or org or nick
            if name:
                names.setdefault(norm_handle(val), name)
        con.close()
    except sqlite3.Error as e:
        log(f"  ! Could not read contacts: {e}")
    return names


# --------------------------------------------------------------------------- page assets
CSS = """body{font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:980px;margin:20px auto;padding:0 12px;background:#f5f5f7;color:#111}
h1{font-size:20px}h2{font-size:16px;margin:22px 0 8px}.count{color:#888;font-weight:normal}
.day{text-align:center;color:#888;font-size:12px;margin:18px 0 6px}
.m{display:flex;flex-direction:column;margin:4px 0}.m.sent{align-items:flex-end}.m.received{align-items:flex-start}
.b{max-width:70%;padding:8px 12px;border-radius:16px;white-space:pre-wrap;word-wrap:break-word}
.sent .b{background:#0a84ff;color:#fff}.sent.SMS .b{background:#30d158}.received .b{background:#e5e5ea}
.m:target .b{box-shadow:0 0 0 3px #ff9f0a}.ev:target{background:#fff4e0}
.meta{font-size:11px;color:#888;margin:2px 6px}.ev{text-align:center;color:#888;font-size:12px;font-style:italic;margin:8px}
.b img,.b video{max-width:320px;max-height:320px;border-radius:10px;display:block;margin-top:4px}.b a{color:inherit}
.rx{font-size:11px;color:#555;margin:2px 6px}.rp{font-size:11px;color:#666;border-left:3px solid #bbb;padding-left:6px;margin:2px 6px}
.switch{display:flex;align-items:center;gap:12px;margin:28px 0 18px;color:#a15c00;font-size:13px}
.switch::before,.switch::after{content:"";flex:1;border-top:4px double #e3a446}
.switch span{background:#fff4e0;border:1px solid #e3a446;border-radius:12px;padding:4px 12px;white-space:nowrap}
.newtag{background:#ff9f0a;color:#fff;border-radius:8px;padding:0 6px;font-size:10px;font-weight:600;font-style:normal}
.mem{width:auto;margin:6px 0 14px}.mem td,.mem th{font-size:12px;padding:3px 10px}td.num{color:#555;font-size:13px;white-space:nowrap}
table{border-collapse:collapse;width:100%;background:#fff}td,th{padding:6px 8px;border-bottom:1px solid #ddd;text-align:left;font-size:14px;vertical-align:top}
th.n,td.n{text-align:right}td.dt{white-space:nowrap}table.sortable th{cursor:pointer;user-select:none;white-space:nowrap}
table.sortable th.asc::after{content:" \\25B2";font-size:10px}table.sortable th.desc::after{content:" \\25BC";font-size:10px}
.searchbar,.filterbar{display:flex;gap:8px;align-items:center;margin:10px 0}
.searchbar input{flex:1;font-size:16px;padding:8px 10px;border:1px solid #bbb;border-radius:8px}
.searchbar button{font-size:15px;padding:8px 16px;border-radius:8px;border:1px solid #0a84ff;background:#0a84ff;color:#fff;cursor:pointer}
.filterbar input[type=text],#flt{flex:1;font-size:14px;padding:6px 8px;border:1px solid #ccc;border-radius:6px}
.filterbar label{font-size:13px;color:#444;white-space:nowrap}
.banner{background:#fff;border-left:4px solid #ff9f0a;padding:8px 12px;margin:10px 0;font-size:14px}
.banner:empty{display:none}mark{background:#ffe27a;color:inherit;padding:0 1px}
.small{font-size:12px;color:#666}"""

SORT_FILTER_JS = r"""
(function(){
  function key(td, numeric){ var t = td ? td.textContent.trim() : '';
    if (numeric) { var n = parseFloat(t.replace(/[^0-9.\-]/g,'')); return isNaN(n) ? -1 : n; } return t.toLowerCase(); }
  document.querySelectorAll('table.sortable').forEach(function(tbl){
    tbl.querySelectorAll('thead th').forEach(function(th, i){
      th.addEventListener('click', function(){
        var asc = !th.classList.contains('asc');
        tbl.querySelectorAll('thead th').forEach(function(x){ x.classList.remove('asc','desc'); });
        th.classList.add(asc ? 'asc' : 'desc');
        var numeric = th.classList.contains('n'), body = tbl.tBodies[0];
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function(a,b){ var x=key(a.cells[i],numeric), y=key(b.cells[i],numeric);
          return (x<y?-1:x>y?1:0) * (asc?1:-1); });
        rows.forEach(function(r){ body.appendChild(r); });
      });
    });
  });
  var flt = document.getElementById('flt'), auto = document.getElementById('showauto'),
      sec = document.getElementById('autosec');
  function apply(){
    var q = flt ? flt.value.trim().toLowerCase() : '', qd = q.replace(/\D/g,'');
    document.querySelectorAll('table.sortable tbody tr').forEach(function(r){
      var t = r.textContent.toLowerCase(), td = t.replace(/\D/g,'');
      r.style.display = (!q || t.indexOf(q) >= 0 || (qd.length >= 3 && td.indexOf(qd) >= 0)) ? '' : 'none';
    });
    if (sec) sec.style.display = ((auto && auto.checked) || q) ? '' : 'none';
  }
  if (flt) flt.addEventListener('input', apply);
  if (auto) auto.addEventListener('change', apply);
})();
"""

SEARCH_HTML = r"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>Search messages</title><style>/*CSS*/
#res td.d{white-space:nowrap;color:#555;font-size:13px}#res td.c{font-size:13px}#res td.t{white-space:pre-wrap;word-break:break-word}
#res tr.sent td.t{color:#0a5bd6}#status{font-size:13px;color:#555;margin:6px 0}
.opts{display:flex;flex-wrap:wrap;gap:10px;align-items:center;font-size:13px;margin:6px 0 10px}
.opts input,.opts select{font-size:13px;padding:4px 6px;border:1px solid #ccc;border-radius:6px}
</style></head><body>
<p><a href='index.html'>&larr; All conversations</a></p>
<h1>Search messages</h1>
<div class='searchbar'><input id='q' placeholder='Words to find (all must match). Use "quotes" for an exact phrase.' autofocus></div>
<div class='opts'>
  Conversation <input id='conv' list='convlist' placeholder='type to filter&hellip;' style='width:220px'><datalist id='convlist'></datalist>
  <select id='cat'><option value=''>People &amp; automated</option><option value='people' selected>People only</option><option value='automated'>Automated only</option></select>
  <select id='dir'><option value=''>Sent &amp; received</option><option value='1'>Sent by me</option><option value='0'>Received</option></select>
  From <input type='date' id='from'> to <input type='date' id='to'>
</div>
<div id='status'>Loading messages&hellip;</div>
<table class='sortable' id='res'><thead><tr><th data-k='1'>Date</th><th data-k='0'>Conversation</th><th data-k='3'>From</th><th data-k='4'>Message</th></tr></thead><tbody></tbody></table>
<script src='search_data.js'></script>
<script>
(function(){
  var LIMIT = 500, $ = function(id){ return document.getElementById(id); };
  if (!window.MSGS) { $('status').textContent = 'search_data.js could not be loaded (keep it in the same folder as this page).'; return; }
  var LOW = MSGS.map(function(m){ return m[4].toLowerCase(); });
  var dl = $('convlist'); CONVS.forEach(function(c){ var o=document.createElement('option'); o.value=c[0]; dl.appendChild(o); });
  var sortK = 1, sortAsc = false, timer = null;
  function esc(s){ return s.replace(/[&<>"']/g, function(ch){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]; }); }
  function terms(s){ var out=[], re=/"([^"]+)"|(\S+)/g, m; while((m=re.exec(s.toLowerCase()))) out.push(m[1]||m[2]); return out; }
  function snippet(t, ts){
    if (t.length <= 400) return t;
    var i = ts.length ? t.toLowerCase().indexOf(ts[0]) : 0; i = Math.max(0, i - 150);
    return (i ? '…' : '') + t.substr(i, 400) + (i + 400 < t.length ? '…' : '');
  }
  function mark(html, ts){
    ts.forEach(function(t){ if (!t) return; var e = esc(t).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
      html = html.replace(new RegExp('(' + e + ')(?![^<]*>)', 'gi'), '<mark>$1</mark>'); });
    return html;
  }
  function run(){
    var ts = terms($('q').value), cv = $('conv').value.trim().toLowerCase(), cat = $('cat').value,
        dir = $('dir').value, f = $('from').value, to = $('to').value;
    if (!ts.length && !cv) { $('status').textContent = MSGS.length.toLocaleString() + ' messages loaded. Type a word to search.';
      $('res').tBodies[0].innerHTML = ''; return; }
    var hits = [];
    for (var i = 0; i < MSGS.length; i++) {
      var m = MSGS[i], c = CONVS[m[0]];
      if (cat && c[2] !== cat) continue;
      if (dir !== '' && String(m[2]) !== dir) continue;
      if (f && m[1].substr(0,10) < f) continue;
      if (to && m[1].substr(0,10) > to) continue;
      if (cv && c[0].toLowerCase().indexOf(cv) < 0) continue;
      var ok = true, low = LOW[i];
      for (var j = 0; j < ts.length; j++) if (low.indexOf(ts[j]) < 0) { ok = false; break; }
      if (ok) hits.push(m);
    }
    hits.sort(function(a,b){
      var x = sortK === 0 ? CONVS[a[0]][0].toLowerCase() : String(a[sortK]).toLowerCase(),
          y = sortK === 0 ? CONVS[b[0]][0].toLowerCase() : String(b[sortK]).toLowerCase();
      return (x<y?-1:x>y?1:0) * (sortAsc?1:-1); });
    var rows = hits.slice(0, LIMIT).map(function(m){
      var c = CONVS[m[0]], link = c[1] + '#m' + m[5];
      return "<tr class='" + (m[2] ? 'sent' : '') + "'><td class='d'><a href='" + encodeURI(link) + "'>" + esc(m[1]) + "</a></td>" +
        "<td class='c'><a href='" + encodeURI(c[1]) + "'>" + esc(c[0]) + "</a></td><td class='c'>" + esc(m[3]) + "</td>" +
        "<td class='t'>" + mark(esc(snippet(m[4], ts)), ts) + "</td></tr>"; });
    $('res').tBodies[0].innerHTML = rows.join('');
    $('status').textContent = hits.length.toLocaleString() + ' match' + (hits.length === 1 ? '' : 'es') +
      (hits.length > LIMIT ? ' – showing the first ' + LIMIT + ' (narrow the search to see more)' : '') +
      '. Click a date to open the message in its conversation.';
  }
  function later(){ clearTimeout(timer); timer = setTimeout(run, 200); }
  ['q','conv'].forEach(function(id){ $(id).addEventListener('input', later); });
  ['cat','dir','from','to'].forEach(function(id){ $(id).addEventListener('change', run); });
  document.querySelectorAll('#res thead th').forEach(function(th){
    th.addEventListener('click', function(){
      var k = +th.getAttribute('data-k'); sortAsc = (k === sortK) ? !sortAsc : k !== 1; sortK = k;
      document.querySelectorAll('#res thead th').forEach(function(x){ x.classList.remove('asc','desc'); });
      th.classList.add(sortAsc ? 'asc' : 'desc'); run(); });
  });
  document.querySelector('#res thead th[data-k="1"]').classList.add('desc');
  var p = new URLSearchParams(location.search);
  if (p.get('q')) $('q').value = p.get('q');
  if (p.get('cat') !== null) $('cat').value = p.get('cat');
  run();
})();
</script></body></html>"""


def plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def build_whats_new(prev, records, conv_rows, convs, new_guids, handles, contacts, out, stamp, b, since_used=False):
    """Compare with the previous export. Writes whats_new.csv and returns the page HTML, an index banner
    and new-message counts per conversation."""
    E = html.escape
    head = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>What's new</title><style>/*CSS*/</style></head><body>"
            "<p><a href='index.html'>&larr; All conversations</a> &nbsp;|&nbsp; <a href='search.html'>Search</a></p>"
            "<h1>What&rsquo;s new since the last export</h1>")
    result = {"new_by_conv": {}, "banner": "", "summary": {}}
    if not prev:
        result["html"] = head + ("<p>This is the first export in this folder, so there is nothing to compare with yet. "
                                 "Next time the script runs, this page lists new messages, new contacts, number changes "
                                 "and messages that are no longer on the phone.</p></body></html>")
        result["banner"] = "First export in this folder &ndash; the next run will show what changed."
        return result

    psum = prev["summary"]
    prev_label = prev["folder"].name.replace("Messages_", "")
    prev_backup = (psum.get("backup_date") or "")[:16].replace("T", " ")
    conv_by_name = {c["conversation"]: c for c in conv_rows}
    new_recs = [r for r in records if r["guid"] in new_guids]
    by_conv = defaultdict(list)
    for r in new_recs:
        by_conv[r["conversation"]].append(r)
    result["new_by_conv"] = {k: len(v) for k, v in by_conv.items()}
    brand_new = {name for name in by_conv if len(by_conv[name]) == len(convs[name])}

    # number changes: a 1:1 conversation that existed before and now uses a number not seen in it before
    prev_nums = defaultdict(set)
    for conv, num, _, _ in prev["guids"].values():
        if num:
            prev_nums[conv].add(num)
    changes = []
    for name, msgs in by_conv.items():
        c = conv_by_name[name]
        if name in brand_new or len(c["_members"]) != 1:
            continue
        seen = set(prev_nums.get(name, set()))
        for r in msgs:
            n = r["contact_number"]
            if n and n not in seen:
                changes.append((name, sorted(seen), n, r["date_local"], r["message_id"]))
                seen.add(n)

    # new phone numbers / emails
    new_handles = []
    if prev["handles"]:
        cur = {canonical_handle(h["id"]) for h in handles.values()}
        for h in sorted(cur - prev["handles"]):
            if h:
                new_handles.append((h, contacts.get(norm_handle(h), "")))

    # messages that were in the previous export but are no longer on the phone
    removed = defaultdict(list)
    compare_removed = not psum.get("since_filter") and not since_used
    if compare_removed:
        cur_guids = {r["guid"] for r in records if r["guid"]}
        for g, (conv, _, date, text) in prev["guids"].items():
            if g not in cur_guids:
                removed[conv].append((date, text))

    # whats_new.csv
    with open(out / "whats_new.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["change", "date_local", "conversation", "category", "sender", "direction", "contact_number", "text"])
        for r in new_recs:
            w.writerow(["new message", r["date_local"], r["conversation"], r["category"], r["sender"], r["direction"],
                        r["contact_number"], r["text"]])
        for name, old, new, date, _ in changes:
            w.writerow(["number change", date, name, conv_by_name[name]["category"], "", "", new,
                        "previously " + ", ".join(old)])
        for h, nm in new_handles:
            w.writerow(["new number/email", "", nm, "", "", "", h, ""])
        for conv, items in removed.items():
            for date, text in items:
                w.writerow(["no longer on phone", date, conv, "", "", "", "", text])

    n_people = sum(len(v) for k, v in by_conv.items() if conv_by_name[k]["category"] == "people")
    n_auto = len(new_recs) - n_people
    n_removed = sum(len(v) for v in removed.values())
    bits = [f"<b>{len(new_recs):,}</b> new message{'s' if len(new_recs) != 1 else ''} in {len(by_conv)} conversation"
            f"{'s' if len(by_conv) != 1 else ''}"]
    if brand_new:
        bits.append(f"{len(brand_new)} new conversation{'s' if len(brand_new) != 1 else ''}")
    if changes:
        bits.append(f"{len(changes)} number change{'s' if len(changes) != 1 else ''}")
    if n_removed:
        bits.append(f"{n_removed} no longer on the phone")
    result["banner"] = (f"<a href='whats_new.html'>Since the last export ({E(prev_label)})</a>: " + " &middot; ".join(bits))
    result["summary"] = {"compared_with": prev["folder"].name, "new_messages": len(new_recs),
                         "new_people_messages": n_people, "new_automated_messages": n_auto,
                         "new_conversations": len(brand_new), "number_changes": len(changes),
                         "new_numbers": len(new_handles), "no_longer_on_phone": n_removed}

    h = [head, f"<p class='meta'>Compared with export {E(prev_label)} (backup made {E(prev_backup)}) &rarr; "
               f"this export {E(stamp)} (backup made {b['last_backup'].astimezone():%Y-%m-%d %H:%M}).</p>",
         "<ul>",
         f"<li><b>{plural(len(new_recs), 'new message')}</b> ({n_people:,} from people, {n_auto:,} automated) "
         f"in {plural(len(by_conv), 'conversation')}</li>",
         f"<li>{plural(len(brand_new), 'new conversation')}</li>",
         f"<li>{plural(len(changes), 'contact')} started using a different number</li>",
         f"<li>{plural(len(new_handles), 'phone number or email', 'phone numbers or emails')} seen for the first time</li>"
         if prev["handles"] else "",
         f"<li>{plural(n_removed, 'message')} from the last export no longer on the phone</li>" if compare_removed else "",
         "</ul><p class='small'>All changes are also in <a href='whats_new.csv'>whats_new.csv</a>.</p>"]

    if by_conv:
        h.append("<h2>New messages</h2><table class='sortable'><thead><tr><th>Conversation</th><th>Type</th>"
                 "<th class='n'>New</th><th class='n'>Sent</th><th class='n'>Received</th><th>First new</th><th>Last new</th>"
                 "</tr></thead><tbody>")
        order = sorted(by_conv, key=lambda k: (conv_by_name[k]["category"] != "people", -len(by_conv[k])))
        for name in order:
            msgs, c = by_conv[name], conv_by_name[name]
            link = f"{c['file']}#m{msgs[0]['message_id']}"
            h.append(f"<tr><td><a href='{E(link)}'>{E(pretty_number(name))}</a>"
                     f"{' <span class=newtag>NEW CONVERSATION</span>' if name in brand_new else ''}</td>"
                     f"<td>{'Automated' if c['category'] == 'automated' else 'People'}</td>"
                     f"<td class='n'>{len(msgs)}</td><td class='n'>{sum(m['direction'] == 'sent' for m in msgs)}</td>"
                     f"<td class='n'>{sum(m['direction'] == 'received' for m in msgs)}</td>"
                     f"<td>{E(msgs[0]['date_local'][:16])}</td><td>{E(msgs[-1]['date_local'][:16])}</td></tr>")
        h.append("</tbody></table>")
    if changes:
        h.append("<h2>Number changes</h2><table class='sortable'><thead><tr><th>Contact</th><th>Previously</th>"
                 "<th>Now using</th><th>First seen</th></tr></thead><tbody>")
        for name, old, new, date, mid in changes:
            c = conv_by_name[name]
            h.append(f"<tr><td><a href='{E(c['file'])}#m{mid}'>{E(pretty_number(name))}</a></td>"
                     f"<td>{E(', '.join(pretty_number(o) for o in old))}</td><td><b>{E(pretty_number(new))}</b></td>"
                     f"<td>{E(date[:16])}</td></tr>")
        h.append("</tbody></table>")
    if new_handles:
        h.append("<h2>Numbers and emails seen for the first time</h2><table class='sortable'><thead><tr>"
                 "<th>Number / email</th><th>Contact name</th></tr></thead><tbody>")
        for hd, nm in new_handles:
            h.append(f"<tr><td>{E(pretty_number(hd))}</td><td>{E(nm) or '<span class=small>(not in contacts)</span>'}</td></tr>")
        h.append("</tbody></table>")
    if removed:
        h.append("<h2>No longer on the phone</h2><p class='small'>These were in the last export but not in this one "
                 "&ndash; deleted on the phone, or removed by a Messages setting such as &ldquo;Keep Messages: 1 Year&rdquo;. "
                 "They are still in the earlier export folder.</p><table class='sortable'><thead><tr><th>Conversation</th>"
                 "<th class='n'>Messages</th><th>From</th><th>To</th><th>Example</th></tr></thead><tbody>")
        for conv, items in sorted(removed.items(), key=lambda kv: -len(kv[1])):
            items.sort()
            h.append(f"<tr><td>{E(pretty_number(conv))}</td><td class='n'>{len(items)}</td><td>{E(items[0][0][:10])}</td>"
                     f"<td>{E(items[-1][0][:10])}</td><td class='small'>{E(next((t for _, t in items if t), '')[:120])}</td></tr>")
        h.append("</tbody></table>")
    if not (by_conv or changes or new_handles or removed):
        h.append("<p>No changes since the last export.</p>")
    h.append("<script>/*JS*/</script></body></html>")
    result["html"] = "".join(h)
    return result


# --------------------------------------------------------------------------- export
MESSAGE_FIELDS = [
    "ROWID", "guid", "text", "attributedBody", "date", "date_read", "date_delivered",
    "date_edited", "date_retracted", "is_from_me", "handle_id", "service", "subject",
    "item_type", "group_title", "group_action_type", "other_handle",
    "associated_message_guid", "associated_message_type", "associated_message_emoji",
    "thread_originator_guid", "expressive_send_style_id", "balloon_bundle_id",
    "is_audio_message", "cache_has_attachments",
]


def run_export(args):
    roots = [Path(args.backup)] if args.backup else default_backup_roots()
    if args.backup:
        b = describe_backup(Path(args.backup))
        backups = [b]
    else:
        if not roots:
            sys.exit("No backup folder found. Back up the iPhone to this computer with the "
                     "Apple Devices app first, or pass --backup <folder>.")
        backups = find_backups(roots)

    if args.list_backups:
        for b in backups:
            log(f"{b['last_backup'].astimezone():%Y-%m-%d %H:%M}  {b['device_name']}  iOS {b['ios']}  "
                f"{'ENCRYPTED' if b['encrypted'] else 'unencrypted'}  {b['path']}")
        return
    if not backups:
        sys.exit("No iPhone backups found in: " + "; ".join(map(str, roots)))

    b = backups[0]
    log(f"Using backup: {b['device_name']} (iOS {b['ios']}), made "
        f"{b['last_backup'].astimezone():%Y-%m-%d %H:%M}\n  {b['path']}")
    if b["encrypted"]:
        sys.exit("This backup is encrypted. Turn off 'Encrypt local backup' in Apple Devices and "
                 "make a new backup, or decrypt it first.")

    age_days = (dt.datetime.now(dt.timezone.utc) - b["last_backup"]).days
    warnings = []
    if age_days >= 1:
        warnings.append(f"The newest backup is {age_days} day(s) old - messages since then are not included.")

    since = None
    if args.since:
        since = dt.datetime.strptime(args.since, "%Y-%m-%d").astimezone()

    # ---- output folder
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = Path(args.output_root).expanduser() / f"Messages_{stamp}"
    n = 2
    while out.exists():                     # two runs in the same second
        out = Path(args.output_root).expanduser() / f"Messages_{stamp}_{n}"
        n += 1
    (out / "raw").mkdir(parents=True)
    (out / "conversations").mkdir()
    log(f"Writing to: {out}")

    bk = Backup(b["path"])
    sms_src = bk.locate(*SMS_DB)
    if not sms_src:
        sys.exit("sms.db was not found in this backup.")
    sms_copy = out / "raw" / "sms.db"
    shutil.copy2(sms_src, sms_copy)
    ab_src = bk.locate(*ADDRESSBOOK_DB)
    ab_copy = None
    if ab_src:
        ab_copy = out / "raw" / "AddressBook.sqlitedb"
        shutil.copy2(ab_src, ab_copy)
    else:
        warnings.append("Address book not found in backup - senders shown as numbers/emails.")

    contacts = load_contacts(ab_copy)
    log(f"  Contacts loaded: {len(contacts)} phone numbers/emails")

    con = sqlite3.connect(str(sms_copy))
    con.row_factory = sqlite3.Row

    # ---- handles
    handles = {}
    for r in con.execute("SELECT ROWID, id, service FROM handle"):
        handles[r["ROWID"]] = {"id": r["id"], "service": r["service"]}

    def handle_label(hid):
        h = handles.get(hid)
        if not h:
            return "", ""
        canon = canonical_handle(h["id"])
        return contacts.get(norm_handle(h["id"]), canon), canon

    # ---- chats and participants
    chat_cols = table_columns(con, "chat")
    chats = {}
    for r in con.execute(f"SELECT {select_cols(['ROWID','guid','chat_identifier','display_name','service_name','style'], chat_cols)} FROM chat"):
        chats[r["ROWID"]] = dict(r)
    participants = defaultdict(list)
    for r in con.execute("SELECT chat_id, handle_id FROM chat_handle_join"):
        participants[r["chat_id"]].append(r["handle_id"])

    def chat_name(cid):
        c = chats.get(cid)
        if not c:
            return "(unknown conversation)"
        if c.get("display_name"):
            return c["display_name"]
        names = sorted({handle_label(h)[0] for h in participants.get(cid, []) if handle_label(h)[0]})
        if names:
            return ", ".join(names)
        ident = canonical_handle(c.get("chat_identifier"))
        return contacts.get(norm_handle(ident), ident or f"chat {cid}")

    msg_chat, msg_join_date = {}, {}
    cmj_cols = table_columns(con, "chat_message_join")
    for r in con.execute(f"SELECT chat_id, message_id, {select_cols(['message_date'], cmj_cols)} FROM chat_message_join"):
        msg_chat[r["message_id"]] = r["chat_id"]
        if r["message_date"]:
            msg_join_date[r["message_id"]] = r["message_date"]
    recently_deleted = set()
    if table_columns(con, "chat_recoverable_message_join"):
        for r in con.execute("SELECT chat_id, message_id FROM chat_recoverable_message_join"):
            recently_deleted.add(r["message_id"])
            msg_chat.setdefault(r["message_id"], r["chat_id"])

    # ---- attachments
    att_cols = table_columns(con, "attachment")
    msg_atts = defaultdict(list)
    if att_cols:
        q = (f"SELECT maj.message_id, {select_cols(['ROWID','filename','mime_type','transfer_name','total_bytes'], att_cols, 'a.')} "
             "FROM message_attachment_join maj JOIN attachment a ON a.ROWID = maj.attachment_id")
        for r in con.execute(q):
            msg_atts[r["message_id"]].append(dict(r))
    att_index = bk.attachment_index() if not args.no_attachments else {}

    # ---- messages
    mcols = table_columns(con, "message")
    rows = list(con.execute(f"SELECT {select_cols(MESSAGE_FIELDS, mcols)} FROM message"))
    log(f"  Messages in database: {len(rows)}")

    # Some rows carry a placeholder in 'date'; fall back to the chat join date, then delivered/read times.
    eff_time = {}
    for r in rows:
        eff_time[r["ROWID"]] = (apple_time(r["date"]) or apple_time(msg_join_date.get(r["ROWID"]))
                                or apple_time(r["date_delivered"]) or apple_time(r["date_read"]))
    far_past = dt.datetime(1, 1, 1, tzinfo=dt.timezone.utc)
    rows.sort(key=lambda r: (eff_time[r["ROWID"]] or far_past, r["ROWID"]))
    undated = sum(1 for v in eff_time.values() if v is None)

    by_guid_text = {}
    reactions = defaultdict(dict)          # target guid -> {sender: label}
    regular = []
    for r in rows:
        amt = r["associated_message_type"] or 0
        if 2000 <= amt < 4000 and r["associated_message_guid"]:
            target = r["associated_message_guid"].split("/")[-1].split(":")[-1]
            sender = "Me" if r["is_from_me"] else (handle_label(r["handle_id"])[0] or "Unknown")
            if amt >= 3000:
                reactions[target].pop(sender, None)
            else:
                label = TAPBACKS.get(amt, f"Reaction {amt}")
                if amt == 2006 and r["associated_message_emoji"]:
                    label = f"{r['associated_message_emoji']} Reacted"
                reactions[target][sender] = label
            continue
        regular.append(r)

    empty_stubs = 0
    used_att_names = defaultdict(set)
    records = []
    missing_atts = copied_atts = 0
    for r in regular:
        t = eff_time[r["ROWID"]]
        text = r["text"] or decode_attributed_body(r["attributedBody"])
        text = (text or "").replace("\ufffc", "").strip()
        by_guid_text[r["guid"]] = text
        # Empty stub rows: no date, no text, no attachment, no event - nothing to export
        if (t is None and not text and not msg_atts.get(r["ROWID"]) and not (r["item_type"] or 0)):
            empty_stubs += 1
            continue
        app = (r["balloon_bundle_id"] or "").split(":")[-1]
        if not text and app:
            text = f"[{APP_LABELS.get(app, app.split('.')[-2] if app.count('.') >= 2 else app)} message]"
        if since and t and t < since:
            continue

        cid = msg_chat.get(r["ROWID"])
        conv = chat_name(cid) if cid else (handle_label(r["handle_id"])[0] or "(no conversation)")
        if r["is_from_me"]:
            sender, sender_handle = "Me", ""
        else:
            sender, sender_handle = handle_label(r["handle_id"])
            sender = sender or "Unknown"

        # group events (member added/removed, renamed, left)
        event = ""
        it = r["item_type"] or 0
        if it == 1:
            other = handle_label(r["other_handle"])[0] or "someone"
            event = f"{sender} {'removed' if r['group_action_type'] == 1 else 'added'} {other}"
        elif it == 2:
            event = f"{sender} named the conversation \u201c{r['group_title'] or ''}\u201d"
        elif it == 3:
            event = f"{sender} left the conversation" if r["group_action_type"] == 0 else f"{sender} changed the group photo"
        elif it not in (0, None):
            event = f"(system event type {it})"

        # attachments
        att_out = []
        for a in msg_atts.get(r["ROWID"], []):
            orig = a.get("transfer_name") or (Path(a["filename"]).name if a.get("filename") else "attachment")
            rec = {"name": orig, "mime": a.get("mime_type") or "", "path": ""}
            if not args.no_attachments:
                rel = attachment_relpath(a.get("filename"))
                fid = att_index.get(rel) if rel else None
                src = bk.file_path(fid) if fid else None
                if src:
                    folder = safe_name(conv)
                    base = f"{t.astimezone():%Y-%m-%d_%H%M%S}_{safe_name(orig, 100)}" if t else safe_name(orig, 100)
                    name, n = base, 1
                    while name.lower() in used_att_names[folder]:
                        stem, ext = os.path.splitext(base)
                        name, n = f"{stem}_{n}{ext}", n + 1
                    used_att_names[folder].add(name.lower())
                    dest = out / "attachments" / folder / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
                    rec["path"] = f"attachments/{folder}/{name}"
                    copied_atts += 1
                else:
                    missing_atts += 1
            att_out.append(rec)

        peer = ""
        if not r["is_from_me"]:
            peer = sender_handle
        elif cid:
            ph = participants.get(cid, [])
            if len(ph) == 1:
                peer = handle_label(ph[0])[1]
            elif not ph and (chats.get(cid) or {}).get("style") != 43:
                peer = canonical_handle((chats.get(cid) or {}).get("chat_identifier"))
            elif not ph and r["handle_id"]:
                peer = handle_label(r["handle_id"])[1]
        records.append({
            "message_id": r["ROWID"],
            "date_local": fmt_local(t),
            "date_utc": fmt_utc(t),
            "conversation": conv,
            "category": "",
            "chat_id": cid or "",
            "chat_identifier": (chats.get(cid) or {}).get("chat_identifier", "") if cid else "",
            "sender": sender,
            "sender_handle": sender_handle,
            "contact_number": peer,
            "direction": "sent" if r["is_from_me"] else "received",
            "service": r["service"] or "",
            "subject": r["subject"] or "",
            "text": text if not event else (text or event),
            "event": event,
            "attachments": " | ".join(a["path"] or f"[not in backup] {a['name']}" for a in att_out),
            "_atts": att_out,
            "reactions": "; ".join(f"{who}: {lbl}" for who, lbl in reactions.get(r["guid"], {}).items()),
            "reply_to": "",
            "_reply_guid": r["thread_originator_guid"],
            "edited": "yes" if r["date_edited"] else "",
            "unsent": "yes" if r["date_retracted"] else "",
            "recently_deleted": "yes" if r["ROWID"] in recently_deleted else "",
            "read_at_local": fmt_local(apple_time(r["date_read"])),
            "delivered_at_local": fmt_local(apple_time(r["date_delivered"])),
            "effect": EFFECTS.get(r["expressive_send_style_id"] or "", r["expressive_send_style_id"] or ""),
            "app_or_link_type": (r["balloon_bundle_id"] or "").split(":")[-1],
            "audio_message": "yes" if r["is_audio_message"] else "",
            "guid": r["guid"],
        })

    for rec in records:
        if rec["_reply_guid"]:
            excerpt = by_guid_text.get(rec["_reply_guid"], "")
            rec["reply_to"] = (excerpt[:80] + "\u2026") if len(excerpt) > 80 else (excerpt or "(earlier message)")

    # ---- handles.csv
    with open(out / "handles.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["handle", "service", "contact_name"])
        merged = defaultdict(set)
        for h in handles.values():
            merged[canonical_handle(h["id"])].add(h["service"] or "")
        for canon in sorted(merged):
            w.writerow([canon, ", ".join(sorted(x for x in merged[canon] if x)), contacts.get(norm_handle(canon), "")])

    # ---- conversations (SMS / iMessage / RCS threads with the same name are merged, like the Messages app)
    overrides = load_overrides(args.categories)
    if overrides:
        log(f"  Category overrides loaded: {len(overrides)}")
    convs = defaultdict(list)
    for rec in records:
        convs[rec["conversation"]].append(rec)
    conv_rows = []
    used_files = set()
    for name, msgs in convs.items():
        fname, n = safe_name(name), 2
        while fname.lower() in used_files:          # two long names can shorten to the same file name
            fname, n = f"{safe_name(name, 76)} ({n})", n + 1
        used_files.add(fname.lower())
        cids = sorted({m["chat_id"] for m in msgs if m["chat_id"]})
        people = sorted({handle_label(h)[0] for c in cids for h in participants.get(c, [])})
        # name -> set of numbers/emails, from the chat members plus anyone who actually sent a message
        member_nums = defaultdict(set)
        for c in cids:
            for h in participants.get(c, []):
                label, canon = handle_label(h)
                if label:
                    member_nums[label].add(canon)
        for m in msgs:
            if m["direction"] == "received" and m["sender_handle"]:
                member_nums[m["sender"]].add(m["sender_handle"])
        members = []                       # [(name, "number, number")]; name == number when no contact
        for label in sorted(member_nums):
            nums = ", ".join(pretty_number(x) for x in sorted(member_nums[label]) if x and x != label)
            members.append((label, nums))
        has_contact = any(nums for _, nums in members)     # a name that is not just the number
        category, reason = classify(name, {h for hs in member_nums.values() for h in hs},
                                    len(members) > 1, sum(m["direction"] == "sent" for m in msgs),
                                    has_contact, overrides)
        for m in msgs:
            m["category"] = category
        conv_rows.append({
            "conversation": name,
            "category": category,
            "category_reason": reason,
            "participants": "; ".join(people),
            "participant_numbers": "; ".join(f"{n} ({nums})" if nums else pretty_number(n) for n, nums in members),
            "_members": members,
            "group_chat": "yes" if len(people) > 1 else "",
            "messages": len(msgs),
            "sent": sum(m["direction"] == "sent" for m in msgs),
            "received": sum(m["direction"] == "received" for m in msgs),
            "attachments": sum(len(m["_atts"]) for m in msgs),
            "first_message": msgs[0]["date_local"],
            "last_message": msgs[-1]["date_local"],
            "chat_ids": ";".join(map(str, cids)),
            "file": f"conversations/{fname}.html",
        })
    conv_rows.sort(key=lambda c: c["last_message"], reverse=True)
    with open(out / "conversations.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=[k for k in conv_rows[0] if not k.startswith("_")] if conv_rows else ["conversation"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(conv_rows)

    # ---- messages.csv
    csv_cols = [k for k in records[0].keys() if not k.startswith("_")] if records else []
    with open(out / "messages.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=csv_cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)


    # ---- compare with the previous export (what's new)
    prev_dir = None if args.no_compare else find_previous_export(out)
    prev = load_previous_export(prev_dir) if prev_dir else None
    new_guids = set()
    if prev:
        new_guids = {r["guid"] for r in records if r["guid"] and r["guid"] not in prev["guids"]}
    conv_by_name = {c["conversation"]: c for c in conv_rows}

    css = CSS
    sortjs = SORT_FILTER_JS

    # ---- HTML transcripts
    for c in conv_rows:
        msgs = convs[c["conversation"]]
        parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(c['conversation'])}</title>"
                 f"<style>{css}</style></head><body><p><a href='../index.html'>&larr; All conversations</a> &nbsp;|&nbsp; "
                 f"<a href='../search.html'>Search</a></p>"
                 f"<h1>{html.escape(pretty_number(c['conversation']))}</h1><p class='meta'>{c['messages']} messages, "
                 f"{html.escape(c['first_message'])} to {html.escape(c['last_message'])}"
                 f"{' &middot; automated (' + html.escape(c['category_reason']) + ')' if c['category'] == 'automated' else ''}</p>"]
        if c["_members"]:
            rows = "".join(f"<tr><td>{html.escape(n) if nums else '(not in contacts)'}</td>"
                           f"<td>{html.escape(nums or pretty_number(n))}</td></tr>" for n, nums in c["_members"])
            parts.append(f"<table class='mem'><tr><th>{'Members' if len(c['_members']) > 1 else 'Contact'}</th>"
                         f"<th>Number / email</th></tr>{rows}</table>")
        one_to_one = len(c["_members"]) == 1
        multi_num = one_to_one and "," in c["_members"][0][1]
        last_peer = None
        last_day = None
        for m in msgs:
            anchor = f"m{m['message_id']}"
            is_new = m["guid"] in new_guids
            new_tag = " &middot; <span class='newtag'>NEW</span>" if is_new else ""
            day = m["date_local"][:10]
            if day != last_day:
                parts.append(f"<div class='day'>{html.escape(day)}</div>")
                last_day = day
            if m["event"]:
                parts.append(f"<div class='ev' id='{anchor}'>{html.escape(m['event'])} &middot; "
                             f"{html.escape(m['date_local'][11:16])}{new_tag}</div>")
                continue
            body = html.escape(m["text"])
            for a in m["_atts"]:
                if a["path"]:
                    href = "../" + a["path"]
                    ext = os.path.splitext(a["path"])[1].lower()
                    if ext in INLINE_IMAGE_EXT:
                        body += f"<a href='{html.escape(href)}'><img src='{html.escape(href)}' loading='lazy'></a>"
                    elif ext in INLINE_VIDEO_EXT:
                        body += f"<video controls preload='none' src='{html.escape(href)}'></video>"
                    elif ext in INLINE_AUDIO_EXT:
                        body += f"<audio controls preload='none' src='{html.escape(href)}'></audio>"
                    else:
                        body += f"<div>\U0001F4CE <a href='{html.escape(href)}'>{html.escape(a['name'])}</a></div>"
                else:
                    body += f"<div>\U0001F4CE {html.escape(a['name'])} (not in backup)</div>"
            flags = [x for x in ("edited" if m["edited"] else "", "unsent" if m["unsent"] else "",
                                 "recently deleted" if m["recently_deleted"] else "", m["effect"]) if x]
            peer_txt = pretty_number(m["contact_number"])
            if multi_num and m["contact_number"] and m["contact_number"] != last_peer:
                if last_peer is not None:
                    parts.append(f"<div class='switch'><span>Number changed: {html.escape(pretty_number(last_peer))} "
                                 f"&rarr; <b>{html.escape(peer_txt)}</b></span></div>")
                last_peer = m["contact_number"]
            if m["direction"] == "sent":
                who = f"to {html.escape(peer_txt)} &middot; " if multi_num and peer_txt else ""
            elif multi_num and peer_txt:
                who = f"{html.escape(m['sender'])} &middot; {html.escape(peer_txt)} &middot; "
            else:
                num = pretty_number(m["sender_handle"]) if m["sender_handle"] != m["sender"] else ""
                if num and len(c["_members"]) > 1:      # group chat: show which number sent it
                    who = f"{html.escape(m['sender'])} ({html.escape(num)}) &middot; "
                else:
                    who = f"<span title='{html.escape(num)}'>{html.escape(pretty_number(m['sender']))}</span> &middot; "
            reply = f"<div class='rp'>↩ {html.escape(m['reply_to'])}</div>" if m["reply_to"] else ""
            rx = f"<div class='rx'>{html.escape(m['reactions'])}</div>" if m["reactions"] else ""
            parts.append(f"<div class='m {m['direction']} {html.escape(m['service'])}' id='{anchor}'>{reply}"
                         f"<div class='b'>{body}</div>{rx}"
                         f"<div class='meta'>{who}{html.escape(m['date_local'][11:16])} &middot; {html.escape(m['service'])}"
                         f"{' &middot; ' + html.escape(', '.join(flags)) if flags else ''}{new_tag}</div></div>")
        parts.append("</body></html>")
        (out / c["file"]).write_text("".join(parts), encoding="utf-8")

    # ---- search page + its data file
    conv_index = {c["conversation"]: i for i, c in enumerate(conv_rows)}
    search_convs = [[pretty_number(c["conversation"]), c["file"], c["category"]] for c in conv_rows]
    search_msgs = []
    for r in records:
        text = r["text"]
        att_names = " ".join(a["name"] for a in r["_atts"])
        if att_names:
            text = (text + " \U0001F4CE " + att_names).strip()
        if not text:
            continue
        search_msgs.append([conv_index[r["conversation"]], r["date_local"][:16], 1 if r["direction"] == "sent" else 0,
                            "Me" if r["direction"] == "sent" else pretty_number(r["sender"]), text, r["message_id"]])
    with open(out / "search_data.js", "w", encoding="utf-8") as f:
        f.write("window.CONVS=")
        json.dump(search_convs, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\nwindow.MSGS=")
        json.dump(search_msgs, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")
    (out / "search.html").write_text(SEARCH_HTML.replace("/*CSS*/", css), encoding="utf-8")

    # ---- what's new
    wn = build_whats_new(prev, records, conv_rows, convs, new_guids, handles, contacts, out, stamp, b,
                         since_used=bool(args.since))
    (out / "whats_new.html").write_text(wn["html"].replace("/*CSS*/", css).replace("/*JS*/", sortjs), encoding="utf-8")

    # ---- index
    def conv_table(rows, title, table_id):
        t = [f"<h2>{title} <span class='count'>({len(rows)})</span></h2>"
             f"<table class='sortable' id='{table_id}'><thead><tr><th>Conversation</th><th>Number</th>"
             f"<th class='n'>Messages</th><th class='n'>New</th><th>First</th><th>Last</th></tr></thead><tbody>"]
        for c in rows:
            mem = c["_members"]
            numcell = mem[0][1] if len(mem) == 1 else (f"{len(mem)} members" if mem else "")
            n_new = wn["new_by_conv"].get(c["conversation"], 0)
            t.append(f"<tr><td><a href='{html.escape(c['file'])}'>{html.escape(pretty_number(c['conversation']))}</a></td>"
                     f"<td class='num'>{html.escape(numcell)}</td><td class='n'>{c['messages']}</td>"
                     f"<td class='n'>{('<span class=newtag>' + str(n_new) + '</span>') if n_new else ''}</td>"
                     f"<td class='dt'>{c['first_message'][:10]}</td><td class='dt'>{c['last_message'][:10]}</td></tr>")
        t.append("</tbody></table>")
        return "".join(t)

    people_rows = [c for c in conv_rows if c["category"] == "people"]
    auto_rows = [c for c in conv_rows if c["category"] == "automated"]
    idx = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Messages export {stamp}</title><style>{css}</style></head><body>"
           f"<h1>Messages export &ndash; {html.escape(b['device_name'])}</h1>"
           f"<p class='meta'>Backup made {b['last_backup'].astimezone():%Y-%m-%d %H:%M}; exported {stamp}</p>"
           f"<form class='searchbar' action='search.html' method='get'><input name='q' placeholder='Search all messages&hellip;' "
           f"autofocus><button>Search</button></form>"
           f"<div class='banner'>{wn['banner']}</div>"
           f"<div class='filterbar'><input id='flt' placeholder='Filter conversations by name or number&hellip;'>"
           f" <label><input type='checkbox' id='showauto'> Show automated</label></div>"
           + conv_table(people_rows, "People", "tp")
           + f"<div id='autosec' style='display:none'>{conv_table(auto_rows, 'Automated &amp; businesses', 'ta')}"
           f"<p class='meta'>Automated = short codes, sender IDs, toll-free and carrier numbers, and unknown email senders "
           f"you never replied to. To move a conversation, add it to conversation_categories.csv next to the script.</p></div>"
           f"<p class='meta'>{len(auto_rows)} automated conversation(s) hidden &ndash; tick &ldquo;Show automated&rdquo; to see them.</p>"
           f"<script>{sortjs}</script></body></html>"]
    (out / "index.html").write_text("".join(idx), encoding="utf-8")

    # ---- summary
    if missing_atts:
        warnings.append(f"{missing_atts} attachment(s) are referenced but not in the backup "
                        "(usually stored only in iCloud because of Messages in iCloud / Optimize Storage).")
    if empty_stubs:
        warnings.append(f"{empty_stubs} empty placeholder row(s) skipped (no date, text or attachment in the database).")
    undated_kept = sum(1 for rec in records if not rec["date_local"])
    if undated_kept:
        warnings.append(f"{undated_kept} message(s) have no usable date; they are listed first with a blank date.")
    blanks = sum(1 for r in records if not r["text"] and not r["_atts"] and not r["event"])
    if blanks:
        warnings.append(f"{blanks} message(s) have no text or attachment (stickers, app messages, or undecodable text).")
    summary = {
        "exported_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "backup_folder": str(b["path"]),
        "device_name": b["device_name"],
        "ios_version": b["ios"],
        "backup_date": b["last_backup"].astimezone().isoformat(timespec="seconds"),
        "since_filter": args.since or "",
        "messages_exported": len(records),
        "empty_placeholders_skipped": empty_stubs,
        "conversations": len(conv_rows),
        "people_conversations": sum(c["category"] == "people" for c in conv_rows),
        "automated_conversations": sum(c["category"] == "automated" for c in conv_rows),
        "whats_new": wn["summary"],
        "reactions_applied": sum(len(v) for v in reactions.values()),
        "attachments_copied": copied_atts,
        "attachments_missing": missing_atts,
        "first_message": records[0]["date_local"] if records else "",
        "last_message": records[-1]["date_local"] if records else "",
        "warnings": warnings,
    }
    (out / "export_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [f"{k.replace('_', ' ').capitalize()}: {v}" for k, v in summary.items() if k != "warnings"]
    lines += ["", "Warnings:"] + [f"  - {w}" for w in warnings] if warnings else []
    (out / "export_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    log(f"Done: {len(records)} messages in {len(conv_rows)} conversations, {copied_atts} attachments copied.")
    for w in warnings:
        log(f"  ! {w}")
    log(f"Open: {out / 'index.html'}")


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    p = argparse.ArgumentParser(description="Export iPhone Messages from a local unencrypted backup.")
    p.add_argument("--backup", help="Path to a specific backup folder (default: newest backup found)")
    p.add_argument("--output-root", default=str(Path.home() / "Documents" / "iPhone Message Exports"),
                   help="Folder that will receive a new Messages_YYYY-MM-DD_HHMMSS folder each run")
    p.add_argument("--since", help="Only export messages on/after this date (YYYY-MM-DD)")
    p.add_argument("--no-attachments", action="store_true", help="Skip copying photos/videos/files")
    p.add_argument("--list-backups", action="store_true", help="List backups found and exit")
    p.add_argument("--categories", default=str(Path(__file__).resolve().parent / "conversation_categories.csv"),
                   help="CSV of category overrides (columns: match, category). Default: next to this script")
    p.add_argument("--no-compare", action="store_true", help="Don't compare with the previous export")
    run_export(p.parse_args())


if __name__ == "__main__":
    main()
