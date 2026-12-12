#!/usr/bin/env python3
# SPDX-License-Identifier: MIT  (see LICENSE; https://github.com/leducjjr/export-iphone-messages)
"""
export_iphone_messages.py

Reads the newest *unencrypted* iPhone backup made by Apple Devices (or iTunes)
and writes a full Messages export into a NEW time-stamped folder every run:

    <output-root>/Messages_YYYY-MM-DD_HHMMSS/
        messages.csv            one record per message (open in Excel; a message with line breaks
                                spans several lines in a text editor, but is still one record)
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
import hashlib
import html
import json
import os
import platform
import plistlib
import re
import shutil
import sqlite3
import sys
import time as time_module
import subprocess
import urllib.parse
import urllib.request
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


def decode_edit_history(blob):
    """
    message.message_summary_info is a plist. Its 'ec' key maps each message part ("0", "1", ...)
    to a list of edit events {d: seconds since 2001, t: attributedBody typedstream}; the first event
    is the original text and the last is the current text. Returns [(datetime, text), ...] oldest
    first, or [] when there is no history.
    """
    if not blob:
        return []
    try:
        info = plistlib.loads(bytes(blob))
    except Exception:
        return []
    ec = info.get("ec") if isinstance(info, dict) else None
    if not isinstance(ec, dict):
        return []
    events = []
    for part in sorted(ec, key=lambda k: int(k) if str(k).isdigit() else 0):
        for ev in ec[part] if isinstance(ec[part], list) else []:
            if not isinstance(ev, dict):
                continue
            t = ev.get("t")
            text = decode_attributed_body(t) if isinstance(t, (bytes, bytearray)) else (t if isinstance(t, str) else "")
            d = ev.get("d")
            events.append((apple_time(int(d)) if isinstance(d, (int, float)) else None, text or ""))
    return events if len(events) > 1 else []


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
    if re.fullmatch(r"[89]000\d{8}", d) or (not h.startswith("+") and len(d) > 11):
        return "carrier"                    # carrier/system senders, e.g. 12+ digits with no country code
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
        try:
            entries = list(root.iterdir())
        except PermissionError:
            if sys.platform == "darwin":
                log(f"macOS blocked access to {root}.\n  Give your terminal app Full Disk Access: System Settings > "
                    f"Privacy & Security > Full Disk Access, turn on Terminal (or iTerm), then reopen it and try again.")
            else:
                log(f"No permission to read {root}.")
            continue
        for d in entries:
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
class ContactNames(dict):
    """normalised number/email -> first contact name; .all[normalised] = every card it's saved on."""

    def __init__(self):
        super().__init__()
        self.all = defaultdict(set)


def load_contacts(path):
    names = ContactNames()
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
                names.all[norm_handle(val)].add(name)
        con.close()
    except sqlite3.Error as e:
        log(f"  ! Could not read contacts: {e}")
    return names


# --------------------------------------------------------------------------- page assets
CSS = """body{font-family:-apple-system,Segoe UI,Arial,sans-serif;max-width:980px;margin:20px auto;padding:0 12px;background:#f5f5f7;color:#111}
body.side{max-width:none;margin:0;padding:16px 24px 24px 252px}body.side>:not(nav):not(script){max-width:1060px}
nav.side{position:fixed;top:0;left:0;bottom:0;width:228px;overflow-y:auto;background:#fff;border-right:1px solid #e3e3e8;
  padding:14px 10px;box-sizing:border-box;font-size:14px}
nav.side .brand{display:block;font-weight:600;font-size:15px;color:#111;text-decoration:none;padding:4px 8px 8px}
nav.side .brand span{display:block;font-weight:400;font-size:12px;color:#777}
nav.side .brand .logo{float:left;width:34px;height:34px;margin:1px 9px 0 0}nav.side .brand::after{content:"";display:block;clear:both}
nav.side h4{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#777;margin:14px 8px 4px}
nav.side a:not(.brand){display:block;padding:5px 8px;border-radius:6px;color:#0645ad;text-decoration:none}
nav.side a:not(.brand):hover{background:#f0f0f5}nav.side a.cur{background:#e6efff;color:#111;font-weight:600}
@media (max-width:860px){body.side{padding:0 12px 16px}nav.side{position:static;width:auto;border-right:0;
  border-bottom:1px solid #ddd;margin:0 -12px 12px;display:flex;flex-wrap:wrap;gap:2px 6px;align-items:baseline}
  nav.side h4{width:100%;margin:8px 8px 0}nav.side .brand{width:100%}}
@media print{nav.side{display:none}body.side{padding:0}}
h1{font-size:20px}h2{font-size:16px;margin:22px 0 8px}.count{color:#888;font-weight:normal}
.day{height:0;margin-top:18px;scroll-margin-top:4px}.m,.ev{scroll-margin-top:44px}
.dh{position:sticky;top:8px;z-index:3;width:max-content;margin:0 auto 6px;padding:3px 12px;border-radius:12px;
  background:#fff;color:#555;font-size:12px}
@media print{.dh{position:static}}
body.tlon{padding-right:226px}
aside.tl{position:fixed;top:0;right:0;bottom:0;width:200px;overflow-y:auto;background:#fff;border-left:1px solid #e3e3e8;
  padding:12px 10px;box-sizing:border-box;font-size:13px}
aside.tl .tlh{display:flex;justify-content:space-between;margin-bottom:8px}
aside.tl .tlb{padding:3px 6px;border:1px solid #d6d6de;border-radius:6px;text-decoration:none;color:#0645ad;font-size:12px}
aside.tl label{display:block;margin-bottom:6px}aside.tl input{width:100%;box-sizing:border-box;margin-top:3px;font-size:13px}
aside.tl summary{cursor:pointer;padding:4px;font-weight:600}
aside.tl summary span,aside.tl a span{float:right;color:#888;font-weight:400;font-size:12px}
aside.tl details a{display:block;padding:2px 6px 2px 18px;border-radius:5px;color:#0645ad;text-decoration:none}
aside.tl details a:hover{background:#f0f0f5}aside.tl details a.cur{background:#e6efff;color:#111;font-weight:600}
@media (max-width:1150px){aside.tl{display:none}body.tlon{padding-right:24px}}
@media print{aside.tl{display:none}body.tlon{padding-right:0}}
.m{display:flex;flex-direction:column;margin:4px 0}.m.sent{align-items:flex-end}.m.received{align-items:flex-start}
.b{max-width:70%;padding:8px 12px;border-radius:16px;white-space:pre-wrap;word-wrap:break-word}
.sent .b{background:#0a84ff;color:#fff}.sent.SMS .b,.sent.MMS .b{background:#30d158}.received .b{background:#e5e5ea}
.m:target .b{box-shadow:0 0 0 3px #ff9f0a}.ev:target{background:#fff4e0}
.meta{font-size:11px;color:#888;margin:2px 6px}.ev{text-align:center;color:#888;font-size:12px;font-style:italic;margin:8px}
.b img,.b video{max-width:320px;max-height:320px;border-radius:10px;display:block;margin-top:4px}.b a{color:inherit}
.rx{font-size:11px;color:#555;margin:2px 6px}
.note{background:#fff8e1;border:1px solid #f0d58a;border-radius:8px;padding:10px 12px;margin:10px 0;font-size:14px}
code.fp{font-size:12px}button.cp{font-size:12px;padding:2px 8px;border:1px solid #bbb;border-radius:6px;background:#fff;cursor:pointer}
.eh{font-size:12px;color:#444;margin:2px 6px}.eh summary{cursor:pointer;color:#0645ad}.eh ol{margin:4px 0 4px 18px;padding:0}
.eh li{margin:2px 0}.eh .dt{color:#777;margin-right:4px}.rp{font-size:11px;color:#666;border-left:3px solid #bbb;padding-left:6px;margin:2px 6px}
.switch{display:flex;align-items:center;gap:12px;margin:28px 0 18px;color:#a15c00;font-size:13px}
.switch::before,.switch::after{content:"";flex:1;border-top:4px double #e3a446}
.switch span{background:#fff4e0;border:1px solid #e3a446;border-radius:12px;padding:4px 12px;white-space:nowrap}
.gonetag{background:#eee;color:#a33;border:1px solid #d99;border-radius:8px;padding:0 6px;font-size:10px;font-style:normal}
.m.gone .b{opacity:.75;outline:1px dashed #c66}
.newtag{background:#ff9f0a;color:#fff;border-radius:8px;padding:0 6px;font-size:10px;font-weight:600;font-style:normal}
.mem{width:auto;margin:6px 0 14px}.mem td,.mem th{font-size:12px;padding:3px 10px}td.num{color:#555;font-size:13px;white-space:nowrap}
table{border-collapse:collapse;width:100%;background:#fff}td,th{padding:6px 8px;border-bottom:1px solid #ddd;text-align:left;font-size:14px;vertical-align:top}
th.n,td.n{text-align:right}td.dt{white-space:nowrap}table.sortable th{cursor:pointer;user-select:none;white-space:nowrap}
table.sortable th.asc::after{content:" \\25B2";font-size:10px}table.sortable th.desc::after{content:" \\25BC";font-size:10px}
.searchbar,.filterbar{display:flex;gap:8px;align-items:center;margin:10px 0}
.searchbar input{flex:1;font-size:16px;padding:8px 10px;border:1px solid #bbb;border-radius:8px}
.searchbar button{font-size:15px;padding:8px 16px;border-radius:8px;border:1px solid #0a84ff;background:#0a84ff;color:#fff;cursor:pointer}
.filterbar input[type=text],.filterbar input:not([type]),#flt{flex:1;font-size:14px;padding:6px 8px;border:1px solid #ccc;border-radius:6px}
.filterbar label{font-size:13px;color:#444;white-space:nowrap}
.banner{background:#fff;border-left:4px solid #ff9f0a;padding:8px 12px;margin:10px 0;font-size:14px}
.banner:empty{display:none}mark{background:#ffe27a;color:inherit;padding:0 1px}
.small{font-size:12px;color:#666}.thumb{width:72px;height:54px;object-fit:cover;border-radius:6px;display:block;background:#e5e5ea}
td.pv{width:76px;padding:4px 6px}td.pv a{display:block;position:relative;text-decoration:none}
.tile{display:flex;align-items:center;justify-content:center;width:72px;height:54px;border-radius:6px;background:#e5e5ea;
color:#555;font-size:11px;font-weight:600}.vid .play{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
width:22px;height:22px;border-radius:50%;background:rgba(0,0,0,.55);color:#fff;font-size:10px;display:flex;align-items:center;
justify-content:center}.kind{font-size:12px;padding:1px 7px;border-radius:9px;background:#eee;white-space:nowrap}
.k-Photo{background:#dbeafe;color:#1d4ed8}.k-Video{background:#fde4d4;color:#b4471a}.k-Voice{background:#e0f2e9;color:#0a6b3d}
table.atts td{vertical-align:middle}td.why{min-width:170px}
.chips{line-height:2}.chip{display:inline-block;background:#fff;border:1px solid #ddd;border-radius:12px;padding:0 9px;
font-size:12px;text-decoration:none;color:#333;margin:0 2px}.chip b{color:#0a84ff;font-weight:600}
.filterbar select{font-size:13px;padding:5px;border:1px solid #ccc;border-radius:6px}.wide{overflow-x:auto}.wide td,.wide th{white-space:nowrap}
.chart{background:#fff;padding:10px;border-radius:8px}.chart svg{width:100%;height:auto;display:block}
.chart .ax{font-size:11px;fill:#666}.legend{font-size:13px;color:#444;margin:4px 0}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 5px 0 10px;vertical-align:middle}
.tip{position:fixed;display:none;background:#fff;border:1px solid #ddd;border-radius:6px;padding:6px 9px;font-size:12px;
box-shadow:0 2px 8px rgba(0,0,0,.12);pointer-events:none;z-index:9}#actwho{font-size:14px;padding:6px 8px;border:1px solid #ccc;
border-radius:6px;width:260px}#actscope{font-size:14px;padding:5px}.reports{font-size:14px;margin:6px 0}"""

SORT_FILTER_JS = r"""
(function(){
  function key(td, numeric){ var t = td ? td.textContent.trim() : '';
    if (td && td.dataset && td.dataset.s !== undefined) return td.dataset.s === '' ? -1 : +td.dataset.s;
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
#res td.d{white-space:nowrap;color:#555;font-size:13px}#res td.c{font-size:13px;max-width:200px;overflow-wrap:anywhere}#res td.t{white-space:pre-wrap;word-break:break-word}
#res tr.sent td.t{color:#0a5bd6}#status{font-size:13px;color:#555;margin:6px 0}
.opts{display:flex;flex-wrap:wrap;gap:10px;align-items:center;font-size:13px;margin:6px 0 10px}
.opts input,.opts select{font-size:13px;padding:4px 6px;border:1px solid #ccc;border-radius:6px}
.pv{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}.pv img{height:90px;max-width:160px;object-fit:cover;border-radius:6px;display:block}
.pv .tl{display:inline-flex;align-items:center;justify-content:center;height:60px;min-width:80px;padding:0 8px;background:#e8e8ec;
  border-radius:6px;font-size:12px;color:#333;text-decoration:none}.pv .tl.ic{color:#777;background:#f0f0f3;border:1px dashed #c9c9d1}
</style></head><body class='side'>/*NAV*/
<h1>Search messages</h1>
<div class='searchbar'><input id='q' placeholder='Words to find (all must match). Use "quotes" for an exact phrase.' autofocus></div>
<div class='opts'>
  <select id='mode' title='How words are matched'><option value='word' selected>Whole words</option>
    <option value='part'>Anywhere in a word</option><option value='re'>Regular expression</option></select>
  <span id='hint' class='small'></span> <a class='small' href='search_help.html'>Search help &amp; pattern examples</a>
</div>
<div class='opts'>
  Conversation <input id='conv' list='convlist' placeholder='type to filter&hellip;' style='width:220px'><datalist id='convlist'></datalist>
  <select id='cat'><option value=''>People &amp; automated</option><option value='people' selected>People only</option><option value='automated'>Automated only</option></select>
  <select id='dir'><option value=''>Sent &amp; received</option><option value='1'>Sent by me</option><option value='0'>Received</option></select>
  From <input type='date' id='from'> to <input type='date' id='to'>
  <label><input type='checkbox' id='ed'> Edited messages only</label>
  <label><input type='checkbox' id='pv' checked> Previews</label>
</div>
<p id='slot' class='small' style='display:none'><span class='chip'><span id='slottxt'></span>
  <a href='#' id='slotx' title='Remove this filter'>&times;</a></span></p>
<div id='status'>Loading messages&hellip;</div>
<p><button id='csv' type='button' style='display:none'>Save all matches as CSV</button></p>
<table class='sortable' id='res'><thead><tr><th data-k='1'>Date</th><th data-k='0'>Conversation</th><th data-k='3'>From</th><th data-k='4'>Message</th></tr></thead><tbody></tbody></table>
<script src='search_data.js'></script>
<script>
(function(){
  var LIMIT = 500, $ = function(id){ return document.getElementById(id); };
  if (!window.MSGS) { $('status').textContent = 'search_data.js could not be loaded (keep it in the same folder as this page).'; return; }
  // earlier versions of edited messages are searched too
  var TXT = MSGS.map(function(m){ return m[4] + (m[8] ? '\n' + m[8].map(function(e){ return e[1]; }).join('\n') : ''); });
  var HINTS = {word: 'cat finds \u201ccat\u201d but not \u201clocation\u201d. Use * for any letters (cat* finds cats, catering) and ? for one letter.',
               part: 'cat also finds \u201clocation\u201d and \u201ccatering\u201d.',
               re: 'A JavaScript regular expression, not case-sensitive, e.g. \\bcats?\\b or \\d{3}-\\d{4}.'};
  var W = '[\\p{L}\\p{N}_]';                         // a letter or digit in any language
  // Returns {res: [RegExp...], err: message}. Every regex must match for a message to count.
  function matchers(){
    var q = $('q').value, mode = $('mode').value;
    if (!q.trim()) return {res: []};
    if (mode === 're') { try { return {res: [new RegExp(q, 'isu')]}; } catch (e) { return {res: [], err: e.message}; } }
    return {res: terms(q).map(function(t){
      var e = t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+');
      if (mode === 'word') e = '(?<!' + W + ')' + e.replace(/\\\*/g, W + '*').replace(/\\\?/g, W) + '(?!' + W + ')';
      return new RegExp(e, 'iu'); })};
  }
  function ranges(t, res){                              // [start, end) of every match, merged
    var out = [];
    res.forEach(function(r){ var g = new RegExp(r.source, r.flags + 'g'), x, n = 0;
      while ((x = g.exec(t)) && n++ < 200) { if (!x[0].length) { g.lastIndex++; continue; } out.push([x.index, x.index + x[0].length]); } });
    out.sort(function(a, b){ return a[0] - b[0]; });
    var m = [];
    out.forEach(function(r){ if (m.length && r[0] <= m[m.length - 1][1]) m[m.length - 1][1] = Math.max(m[m.length - 1][1], r[1]); else m.push(r); });
    return m;
  }
  function previews(m){
    if (!m[7] || !$('pv').checked) return '';
    return "<div class='pv'>" + m[7].map(function(a){
      if (a[2] === 'c') return "<span class='tl ic' title='" + esc(a[3] || '') +
        " is not in the backup (stored only in iCloud)'>iCloud</span>";
      var h = esc(encodeURI(a[0]));
      if (a[1]) return "<a href='" + h + "'><img loading='lazy' src='" + esc(encodeURI(a[1])) + "'></a>";
      return "<a class='tl' href='" + h + "'>" + (a[2] === 'v' ? '&#9654; Video' : esc(a[0].split('.').pop().toUpperCase())) + "</a>";
    }).join('') + "</div>";
  }
  function earlier(m, ts){
    if (!m[8]) return '';
    var hit = ts.length && m[8].some(function(e){ return ranges(e[1], ts).length; });
    return "<details class='eh'" + (hit ? " open" : "") + "><summary>Edited " + m[8].length + " time" + (m[8].length === 1 ? '' : 's') +
      ": show earlier text</summary><ol>" + m[8].map(function(e, i){
        return "<li><span class='dt'>" + esc(e[0]) + "</span> " + mark(e[1], ts) + (i ? '' : ' <b>(original)</b>') + "</li>"; })
      .join('') + "</ol></details>";
  }
  var EXACT = {};                                     // a full name picked from the list matches only that conversation
  CONVS.forEach(function(c){ EXACT[c[0].toLowerCase()] = 1; });
  var dl = $('convlist'); CONVS.forEach(function(c){ var o=document.createElement('option'); o.value=c[0]; dl.appendChild(o); });
  var sortK = 1, sortAsc = false, timer = null, last = [];
  // weekday (Mon = 0) and hour filters, set from the Activity page's heatmap
  var WD = null, HR = null, WDN = ['Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays', 'Sundays'];
  function wdOf(m){ var d = new Date(+m[1].substr(0, 4), +m[1].substr(5, 2) - 1, +m[1].substr(8, 2)); return (d.getDay() + 6) % 7; }
  function hourName(h){ return (h % 12 || 12) + (h < 12 ? ' AM' : ' PM'); }
  function slotText(){ return 'Only ' + (WD !== null ? WDN[WD] : 'every day') +
    (HR !== null ? ', ' + hourName(HR) + ' to ' + hourName((HR + 1) % 24) : ''); }
  $('csv').addEventListener('click', function(){       // every match, not just the first 500 shown
    function q(v){ v = String(v == null ? '' : v); return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }
    var lines = ['date_local,conversation,from,direction,message,earlier_versions,no_longer_on_phone'].concat(last.map(function(m){
      var ev = m[8] ? m[8].map(function(e){ return e[0] + ': ' + e[1]; }).join(' | ') : '';
      return [m[1], CONVS[m[0]][0], m[3], m[2] ? 'sent' : 'received', m[4], ev, m[6] ? 'yes' : ''].map(q).join(','); }));
    var a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv'}));
    a.download = 'search_results.csv'; document.body.appendChild(a); a.click(); a.remove(); });
  function esc(s){ return s.replace(/[&<>"']/g, function(ch){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]; }); }
  function terms(s){ var out=[], re=/"([^"]+)"|(\S+)/g, m; while((m=re.exec(s.toLowerCase()))) out.push(m[1]||m[2]); return out; }
  function snippet(t, ts){
    if (t.length <= 400) return t;
    var r = ts.length ? ranges(t, ts) : [], i = Math.max(0, (r.length ? r[0][0] : 0) - 150);
    return (i ? '…' : '') + t.substr(i, 400) + (i + 400 < t.length ? '…' : '');
  }
  function mark(t, ts){                                 // escape plain text, highlighting the matches
    if (!ts.length) return esc(t);
    var out = '', at = 0;
    ranges(t, ts).forEach(function(r){ out += esc(t.slice(at, r[0])) + '<mark>' + esc(t.slice(r[0], r[1])) + '</mark>'; at = r[1]; });
    return out + esc(t.slice(at));
  }
  function run(){
    $('hint').textContent = HINTS[$('mode').value];
    var mt = matchers(), ts = mt.res, cv = $('conv').value.trim().toLowerCase(), cat = $('cat').value,
        dir = $('dir').value, f = $('from').value, to = $('to').value, edOnly = $('ed').checked;
    $('slot').style.display = (WD !== null || HR !== null) ? '' : 'none';
    if (mt.err) { $('status').textContent = 'That regular expression isn\u2019t valid: ' + mt.err;
      $('res').tBodies[0].innerHTML = ''; $('csv').style.display = 'none'; last = []; return; }
    if (!ts.length && !cv && !f && !to && !edOnly && WD === null && HR === null) { $('status').textContent = MSGS.length.toLocaleString() +
      ' messages loaded. Type a word, pick a conversation, or choose dates to list messages.';
      $('res').tBodies[0].innerHTML = ''; $('csv').style.display = 'none'; last = []; return; }
    var hits = [];
    for (var i = 0; i < MSGS.length; i++) {
      var m = MSGS[i], c = CONVS[m[0]];
      if (cat && c[2] !== cat) continue;
      if (dir !== '' && String(m[2]) !== dir) continue;
      if (f && m[1].substr(0,10) < f) continue;
      if (to && m[1].substr(0,10) > to) continue;
      if (cv && (EXACT[cv] ? c[0].toLowerCase() !== cv : c[0].toLowerCase().indexOf(cv) < 0)) continue;
      if (edOnly && !m[8]) continue;
      if (WD !== null && wdOf(m) !== WD) continue;
      if (HR !== null && +m[1].substr(11, 2) !== HR) continue;
      var ok = true, txt = TXT[i];
      for (var j = 0; j < ts.length; j++) if (!ts[j].test(txt)) { ok = false; break; }
      if (ok) hits.push(m);
    }
    hits.sort(function(a,b){
      var x = sortK === 0 ? CONVS[a[0]][0].toLowerCase() : String(a[sortK]).toLowerCase(),
          y = sortK === 0 ? CONVS[b[0]][0].toLowerCase() : String(b[sortK]).toLowerCase();
      return (x<y?-1:x>y?1:0) * (sortAsc?1:-1); });
    var rows = hits.slice(0, LIMIT).map(function(m){
      var c = CONVS[m[0]], link = c[1] + '#' + m[5];
      return "<tr class='" + (m[2] ? 'sent' : '') + "'><td class='d'><a href='" + encodeURI(link) + "'>" + esc(m[1]) + "</a></td>" +
        "<td class='c'><a href='" + encodeURI(c[1]) + "'>" + esc(c[0]) + "</a></td><td class='c'>" + esc(m[3]) + "</td>" +
        "<td class='t'>" + mark(snippet(m[4], ts), ts) +
        (m[6] ? " <span class='gonetag'>no longer on phone</span>" : "") + previews(m) + earlier(m, ts) + "</td></tr>"; });
    $('res').tBodies[0].innerHTML = rows.join('');
    last = hits; $('csv').style.display = hits.length ? '' : 'none';
    $('status').textContent = hits.length.toLocaleString() + ' match' + (hits.length === 1 ? '' : 'es') +
      (hits.length > LIMIT ? ' – showing the first ' + LIMIT + ' (narrow the search, or save them all as CSV)' : '') +
      '. Click a date to open the message in its conversation.';
  }
  function later(){ clearTimeout(timer); timer = setTimeout(run, 200); }
  ['q','conv'].forEach(function(id){ $(id).addEventListener('input', later); });
  ['cat','dir','from','to','pv','ed','mode'].forEach(function(id){ $(id).addEventListener('change', run); });
  document.querySelectorAll('#res thead th').forEach(function(th){
    th.addEventListener('click', function(){
      var k = +th.getAttribute('data-k'); sortAsc = (k === sortK) ? !sortAsc : k !== 1; sortK = k;
      document.querySelectorAll('#res thead th').forEach(function(x){ x.classList.remove('asc','desc'); });
      th.classList.add(sortAsc ? 'asc' : 'desc'); run(); });
  });
  document.querySelector('#res thead th[data-k="1"]').classList.add('desc');
  var p = new URLSearchParams(location.search);
  if (p.get('q')) $('q').value = p.get('q');
  if (p.get('mode')) $('mode').value = p.get('mode');
  ['conv', 'from', 'to'].forEach(function(k){ if (p.get(k)) $(k).value = p.get(k); });
  if (p.get('wd') !== null && p.get('wd') !== '') WD = +p.get('wd');
  if (p.get('hr') !== null && p.get('hr') !== '') HR = +p.get('hr');
  $('slottxt').textContent = slotText();
  $('slotx').addEventListener('click', function(e){ e.preventDefault(); WD = HR = null; run(); });
  if (p.get('cat') !== null) $('cat').value = p.get('cat');
  run();
})();
</script></body></html>"""


def plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def build_whats_new(prev, records, conv_rows, convs, new_guids, handles, contacts, out, stamp, b, since_used=False,
                    link_prefix=""):
    """Compare with the previous export. Writes whats_new.csv and returns the page HTML, an index banner
    and new-message counts per conversation."""
    E = html.escape
    head = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>What's new</title><style>/*CSS*/</style></head>"
            f"<body class='side'>{sidebar(link_prefix)}<h1>What&rsquo;s new since the last export</h1>")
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
                changes.append((name, sorted(seen), n, r["date_local"], anchor_of(r)))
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
    bits = ([f"<b>{len(new_recs):,}</b> new message{'s' if len(new_recs) != 1 else ''} in {len(by_conv)} conversation"
             f"{'s' if len(by_conv) != 1 else ''}"] if new_recs else ["no new messages"])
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
            link = f"{link_prefix}{c['file']}#{anchor_of(msgs[0])}"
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
            h.append(f"<tr><td><a href='{E(link_prefix + c['file'])}#{mid}'>{E(pretty_number(name))}</a></td>"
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
                 "They are kept in the archive, marked &ldquo;no longer on phone&rdquo;.</p><table class='sortable'><thead><tr><th>Conversation</th>"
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


# --------------------------------------------------------------------------- cumulative archive
class Archive:
    """
    exports/Archive/archive.db: every message ever exported, keyed by the message guid.
    A message is never deleted from the archive. When it disappears from the phone it is
    marked on_phone=0 with the export stamp of the run that first noticed (removed_on).
    """

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "archive.db"
        self.is_new = not path.exists()
        self.db = sqlite3.connect(str(path))
        self.db.execute("CREATE TABLE IF NOT EXISTS messages(guid TEXT PRIMARY KEY, data TEXT NOT NULL, "
                        "first_seen TEXT, last_seen TEXT, on_phone INTEGER, removed_on TEXT)")
        self.db.commit()

    def merge(self, recs, stamp, mark_removed=True):
        existing = {g: (d, on) for g, d, on in self.db.execute("SELECT guid, data, on_phone FROM messages")}
        seen, added, updated = set(), 0, 0
        for r in recs:
            g = r.get("guid")
            if not g:
                continue
            seen.add(g)
            if g in existing:
                old = json.loads(existing[g][0])
                # keep attachment files the archive already has (e.g. now offloaded to iCloud on the phone)
                have = {a["name"]: a["path"] for a in old.get("_atts", []) if a.get("path")}
                for a in r.get("_atts", []):
                    if not a.get("path") and a.get("name") in have:
                        a["path"] = have[a["name"]]
                if not r.get("_chat_members") and old.get("_chat_members"):
                    r["_chat_members"] = old["_chat_members"]
                if not r.get("_edits") and old.get("_edits"):
                    r["_edits"], r["earlier_text"] = old["_edits"], old.get("earlier_text", "")
                self.db.execute("UPDATE messages SET data=?, last_seen=?, on_phone=1, removed_on=NULL WHERE guid=?",
                                (json.dumps(r, ensure_ascii=False), stamp, g))
                updated += 1
            else:
                self.db.execute("INSERT INTO messages VALUES(?,?,?,?,1,NULL)",
                                (g, json.dumps(r, ensure_ascii=False), stamp, stamp))
                added += 1
        removed = 0
        if mark_removed:
            for g, (d, on) in existing.items():
                if on and g not in seen and '"_imported"' not in d:   # imported messages were never on this phone
                    self.db.execute("UPDATE messages SET on_phone=0, removed_on=? WHERE guid=?", (stamp, g))
                    removed += 1
        self.db.commit()
        return {"added": added, "updated": updated, "newly_removed": removed}

    def record_run(self, stamp, summary):
        self.db.execute("CREATE TABLE IF NOT EXISTS runs(stamp TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.execute("INSERT OR REPLACE INTO runs VALUES(?, ?)", (stamp, json.dumps(summary, ensure_ascii=False)))
        self.db.commit()

    def runs(self):
        self.db.execute("CREATE TABLE IF NOT EXISTS runs(stamp TEXT PRIMARY KEY, data TEXT NOT NULL)")
        return [(st, json.loads(d)) for st, d in self.db.execute("SELECT stamp, data FROM runs ORDER BY stamp DESC")]

    def count_removed(self):
        return self.db.execute("SELECT COUNT(*) FROM messages WHERE on_phone=0").fetchone()[0]

    def all_records(self):
        out = []
        for data, first, last, on, removed in self.db.execute(
                "SELECT data, first_seen, last_seen, on_phone, removed_on FROM messages"):
            r = json.loads(data)
            r.update(on_phone="" if r.get("_imported") else ("yes" if on else "no"), first_seen_export=first or "", last_seen_export=last or "",
                     removed_from_phone_by=removed or "")
            out.append(r)
        out.sort(key=lambda r: (r.get("date_local") or "", r.get("message_id") or 0))
        return out


def seed_archive(archive, root, current, archive_dir):
    """First run with an archive: load earlier Messages_* folders (oldest first) from their messages.csv."""
    folders = sorted(d for d in root.glob("Messages_*") if d.is_dir() and d != current and (d / "messages.csv").exists())
    for d in folders:
        try:
            since = json.loads((d / "export_summary.json").read_text(encoding="utf-8")).get("since_filter")
        except Exception:
            since = ""
        recs = []
        with open(d / "messages.csv", newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if not row.get("guid") or (row.get("date_local") or "0") < "2001":
                    continue                     # no id, or a placeholder date from an early script version
                atts = []
                for part in filter(None, (x.strip() for x in (row.get("attachments") or "").split(" | "))):
                    if part.startswith("[not in backup]"):
                        atts.append({"name": part[len("[not in backup]"):].strip(), "mime": "", "path": ""})
                        continue
                    rel = part[len("../Archive/"):] if part.startswith("../Archive/") else part
                    src, dest = (d / part), (archive_dir / rel)
                    if src.exists() and not dest.exists():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dest)
                    name = re.sub(r"^\d{4}-\d{2}-\d{2}_\d{6}_", "", rel.rsplit("/", 1)[-1])
                    atts.append({"name": name, "mime": "", "path": rel if dest.exists() else ""})
                if not (row.get("text") or atts or row.get("event")):
                    continue                     # empty stub rows from early script versions
                r = dict(row)
                r["message_id"] = int(row["message_id"]) if (row.get("message_id") or "").isdigit() else 0
                r["_atts"], r["_reply_guid"], r["_chat_members"] = atts, None, []
                for k in ("contact_number", "category", "event", "reactions", "reply_to", "sender_handle"):
                    r.setdefault(k, "")
                recs.append(r)
        archive.merge(recs, d.name.replace("Messages_", ""), mark_removed=not since)
    return len(folders) + load_imported(archive, root)


IMPORTED_GLOB, IMPORTED_FILE = "Imported_*", "messages.jsonl"


def load_imported(archive, root):
    """Imported_*/messages.jsonl: messages added from another source (e.g. an old Android phone's backup),
    one full record per line with "_imported" set. Read when the archive is rebuilt; never cleaned up."""
    n = 0
    for d in sorted(x for x in root.glob(IMPORTED_GLOB) if x.is_dir() and (x / IMPORTED_FILE).exists()):
        with open(d / IMPORTED_FILE, encoding="utf-8") as f:
            recs = [json.loads(line) for line in f if line.strip()]
        archive.merge([r for r in recs if r.get("guid") and r.get("_imported")], "import " + d.name, mark_removed=False)
        n += 1
    return n


def relabel_imported(records, contacts):
    """Imported messages carry numbers, not names: name them from the current address book on every run,
    the way the phone's own messages are, so adding or renaming a contact reaches them too."""
    for r in records:
        if not r.get("_imported"):
            continue
        members = [[contacts.get(norm_handle(canon), canon), canon] for _, canon in r.get("_chat_members") or []]
        if not members:
            continue
        r["_chat_members"] = members
        r["conversation"] = ", ".join(sorted({label for label, _ in members}))
        if r.get("direction") == "received" and r.get("sender_handle"):
            r["sender"] = contacts.get(norm_handle(r["sender_handle"]), r["sender_handle"])


def _retry(fn, attempts=8, delay=0.5):
    """Windows: OneDrive syncing or an open Explorer/browser window can lock a file for a moment."""
    import time
    for i in range(attempts):
        try:
            return fn()
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay * (i + 1))


# The app's logo: two speech bubbles on a blue tile (an original design; also docs/images/logo.svg).
LOGO_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="logo-g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3d93f2"/><stop offset="1" stop-color="#1b5fc2"/></linearGradient></defs><rect width="64" height="64" rx="14" fill="url(#logo-g)"/><path d="M24 9h26a6 6 0 0 1 6 6v14a6 6 0 0 1-6 6H24a6 6 0 0 1-6-6V15a6 6 0 0 1 6-6z" fill="#fff" opacity=".45"/><path d="M13 21h30a6 6 0 0 1 6 6v15a6 6 0 0 1-6 6H27l-9 7v-7h-5a6 6 0 0 1-6-6V27a6 6 0 0 1 6-6z" fill="#fff"/><rect x="14" y="29" width="26" height="4.5" rx="2.25" fill="#2275d8"/><rect x="14" y="37" width="17" height="4.5" rx="2.25" fill="#2275d8" opacity=".5"/></svg>')
FAVICON = ("<link rel='icon' type='image/svg+xml' href='data:image/svg+xml,"
           + urllib.parse.quote(LOGO_SVG, safe=" =:/\"") + "'>")


def write_file(path, text, encoding="utf-8"):
    path = Path(path)
    if path.suffix == ".html" and "<meta charset='utf-8'>" in text and "rel='icon'" not in text:
        text = text.replace("<meta charset='utf-8'>", "<meta charset='utf-8'>" + FAVICON, 1)   # browser-tab icon
    _retry(lambda: path.write_text(text, encoding=encoding, newline=""))


def remove_file(path):
    """Best effort: a file we can't remove right now is simply left for the next run."""
    try:
        _retry(lambda: Path(path).unlink(), attempts=3)
        return True
    except OSError:
        return False


DAILY_RE = re.compile(r"^Messages_(\d{4}-\d{2}-\d{2})_\d{6}(_\d+)?$")


def _rm_readonly(func, path, _exc):
    os.chmod(path, 0o666)                   # OneDrive / Windows can mark files read-only
    func(path)


KEEP_MARKER = "KEEP"


def is_kept(folder):
    """A file named KEEP (any extension: Explorer's 'New > Text Document' makes KEEP.txt) keeps the folder."""
    try:
        return any(p.is_file() and p.stem.upper() == KEEP_MARKER for p in folder.iterdir())
    except OSError:
        return False


def cleanup_daily_folders(root, current, archive, keep_days, min_keep=5):
    """
    Delete Messages_* folders older than keep_days (by the date in the folder name, not file times,
    which OneDrive changes). Always keeps the current folder and the newest `min_keep` folders, and
    never deletes a folder holding a message the archive doesn't have. Returns (deleted, kept_back).
    """
    if not keep_days or keep_days <= 0:
        return [], []
    folders = sorted(d for d in root.iterdir() if d.is_dir() and DAILY_RE.match(d.name))
    protected = set(folders[-min_keep:]) | {current}
    cutoff = (dt.date.today() - dt.timedelta(days=keep_days)).isoformat()
    in_archive = {g for (g,) in archive.db.execute("SELECT guid FROM messages")}
    deleted, kept_back = [], []
    for d in folders:
        if d in protected or DAILY_RE.match(d.name).group(1) >= cutoff:
            continue
        if is_kept(d):                                # kept on purpose (e.g. evidence): never cleaned up
            continue
        missing = 0
        if (d / "messages.csv").exists():
            with open(d / "messages.csv", newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    g = row.get("guid")
                    if g and g not in in_archive and (row.get("date_local") or "0") >= "2001" \
                            and (row.get("text") or row.get("attachments") or row.get("event")):
                        missing += 1
        if missing:
            kept_back.append(f"{d.name} ({missing} message(s) not in the archive)")
            continue
        try:
            if sys.version_info >= (3, 12):
                _retry(lambda: shutil.rmtree(d, onexc=_rm_readonly), attempts=3)
            else:
                _retry(lambda: shutil.rmtree(d, onerror=_rm_readonly), attempts=3)
            deleted.append(d.name)
        except OSError as e:
            kept_back.append(f"{d.name} (could not delete: {e})")
    return deleted, kept_back


def backfill_runs(archive, root):
    """Add runs the log doesn't know yet (folders from before the log existed, or runs that failed)."""
    known = {st for st, _ in archive.runs()}
    for d in sorted(root.iterdir()):
        if not d.is_dir() or not DAILY_RE.match(d.name):
            continue
        stamp = d.name.replace("Messages_", "")
        if stamp in known:
            continue
        try:
            summary = json.loads((d / "export_summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            summary = {"incomplete": True}
        if (d / INTEGRITY_FILE).exists() and not summary.get("integrity_sha256"):
            summary["integrity_sha256"] = sha256_file(d / INTEGRITY_FILE)
        archive.record_run(stamp, summary)


# --------------------------------------------------------------------------- integrity fingerprints
INTEGRITY_FILE = "integrity.json"
ATT_HASHES = "attachment_hashes.csv"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def attachment_hashes(site, paths):
    """
    SHA-256 of each archive attachment, kept in Archive/attachment_hashes.csv so each file is hashed
    once (attachments are stored once and never changed). Returns {path: (bytes, sha256)}.
    """
    book = site / ATT_HASHES
    known = {}
    if book.exists():
        with open(book, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                known[r["path"]] = (int(r["bytes"]), r["sha256"], r["first_hashed"])
    today = dt.date.today().isoformat()
    added = 0
    for rel in paths:
        p = site / rel
        if not p.is_file():
            continue
        size = p.stat().st_size
        if rel not in known or known[rel][0] != size:
            known[rel] = (size, sha256_file(p), known.get(rel, (0, "", today))[2] or today)
            added += 1
    if added:
        write_csv(book, [{"path": k, "bytes": v[0], "sha256": v[1], "first_hashed": v[2]} for k, v in sorted(known.items())])
    return {k: v[:2] for k, v in known.items()}, added


def write_integrity(out, site, b, sources, att_paths):
    """
    Write <run folder>/integrity.json: SHA-256 fingerprints of every file in the run folder, of the
    backup files that were read, and of the archive attachments this run's messages refer to, plus
    the device and backup details. Returns (fingerprint of integrity.json, attachments newly hashed).
    Daily folders are never edited afterwards, so every listed file can be checked later with --verify.
    """
    files = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != INTEGRITY_FILE:
            files.append({"file": p.relative_to(out).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    hashes, added = attachment_hashes(site, sorted(set(att_paths)))
    atts = [{"file": "../Archive/" + rel, "bytes": hashes[rel][0], "sha256": hashes[rel][1]}
            for rel in sorted(set(att_paths)) if rel in hashes]
    src = []
    for role, p in sources:
        if p and Path(p).is_file():
            src.append({"role": role, "path": str(p), "bytes": Path(p).stat().st_size, "sha256": sha256_file(p)})
    by_name = {f["file"]: f["sha256"] for f in files}
    raw_match = {}
    for role, copy in (("sms.db", "raw/sms.db"), ("AddressBook.sqlitedb", "raw/AddressBook.sqlitedb")):
        orig = next((x["sha256"] for x in src if x["role"] == role), None)
        if orig and copy in by_name:
            raw_match[copy] = "identical to the backup file" if by_name[copy] == orig else "DIFFERENT from the backup file"
    script = Path(__file__).resolve()
    doc = {
        "about": "SHA-256 fingerprints recorded when this export ran. Re-check with: "
                 "py export_iphone_messages.py --verify \"<this folder>\"",
        "created_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "computer": platform.node(),
        "device_name": b["device_name"], "device_model": b.get("product", ""), "ios_version": b["ios"],
        "device_id": Path(b["path"]).name,
        "backup_date": b["last_backup"].astimezone().isoformat(timespec="seconds"),
        "backup_folder": str(b["path"]),
        "tool": {"file": script.name, "sha256": sha256_file(script)},
        "raw_copies": raw_match,
        "backup_source_files": src,
        "run_folder_files": files,
        "archive_attachments": atts,
    }
    write_file(out / INTEGRITY_FILE, json.dumps(doc, indent=2, ensure_ascii=False))
    return sha256_file(out / INTEGRITY_FILE), added


def verify_folder(folder):
    """--verify: recompute every fingerprint in <folder>/integrity.json. Returns True if all match."""
    folder = Path(folder).expanduser()
    if folder.name == INTEGRITY_FILE:
        folder = folder.parent
    man = folder / INTEGRITY_FILE
    if not man.exists():
        log(f"No {INTEGRITY_FILE} in {folder} (runs before fingerprints were added don't have one).")
        return False
    doc = json.loads(man.read_text(encoding="utf-8"))
    log(f"Checking {folder}")
    log(f"  Fingerprint of {INTEGRITY_FILE}: {sha256_file(man)}")
    log(f"  Recorded {doc.get('created_at')} on {doc.get('computer')}; {doc.get('device_name')} "
        f"(iOS {doc.get('ios_version')}), backup made {doc.get('backup_date')}")
    ok = changed = missing = 0
    for group in ("run_folder_files", "archive_attachments"):
        for f in doc.get(group, []):
            p = (folder / f["file"]).resolve()
            if not p.is_file():
                missing += 1
                log(f"  MISSING  {f['file']}")
            elif sha256_file(p) != f["sha256"]:
                changed += 1
                log(f"  CHANGED  {f['file']}")
            else:
                ok += 1
    for copy, state in (doc.get("raw_copies") or {}).items():
        log(f"  At export time, {copy} was {state}.")
    log(f"  {ok:,} file(s) unchanged, {changed:,} changed, {missing:,} missing.")
    if changed or missing:
        log("  RESULT: some files differ from when they were exported.")
        return False
    log("  RESULT: every file matches its recorded fingerprint.")
    return True


def build_evidence_page(site, archive, root, keep_days):
    """Archive/evidence.html: a step-by-step guide to using exports as evidence, with each run's fingerprint."""
    E = html.escape
    win = sys.platform == "win32"
    script_dir = Path(__file__).resolve().parent
    py = "py" if win else "python3"
    cd = f'cd /d "{script_dir}"' if win else f'cd "{script_dir}"'
    rows = []
    for stamp, sm in archive.runs():
        folder = root / f"Messages_{stamp}"
        fp = sm.get("integrity_sha256") or ""
        if not fp or not folder.is_dir():
            continue
        when = f"{stamp[:10]} {stamp[11:13]}:{stamp[13:15]}"
        kept = is_kept(folder)
        if kept:
            keep_txt = "<b>Kept</b> (has a KEEP file)"
        elif keep_days and keep_days > 0:
            until = (dt.date.fromisoformat(stamp[:10]) + dt.timedelta(days=keep_days)).isoformat()
            keep_txt = f"Removed after {until} unless kept"
        else:
            keep_txt = "Kept (cleanup is off)"
        verify = f'{cd}\n{py} export_iphone_messages.py --verify "{folder.resolve()}"'
        mail = ("mailto:?subject=" + urllib.parse.quote(f"iPhone Messages export fingerprint {when}") + "&body=" +
                urllib.parse.quote(f"Fingerprint (SHA-256) of integrity.json for my iPhone Messages export made "
                                   f"{when} (folder Messages_{stamp}, phone backup made "
                                   f"{(sm.get('backup_date') or '')[:16].replace('T', ' ')}):\n\n{fp}\n"))
        rows.append(f"<tr><td class='dt'><a href='../Messages_{E(stamp)}/'>{E(when)}</a></td>"
                    f"<td class='dt'>{E((sm.get('backup_date') or '')[:16].replace('T', ' '))}</td>"
                    f"<td><code class='fp' title='{E(fp)}'>{E(fp[:16])}&hellip;</code> "
                    f"<button type='button' class='cp' data-t='{E(fp)}'>Copy</button></td>"
                    f"<td class='small'>{keep_txt}</td>"
                    f"<td><a href='{E(mail)}'>Email it</a> &middot; "
                    f"<button type='button' class='cp' data-t='{E(verify)}'>Copy check command</button></td></tr>")
    table = ("<div class='filterbar'><input id='flt' placeholder='Filter by date&hellip;'></div>"
             "<div class='wide'><table class='sortable'><thead><tr><th>Export</th><th>Backup made</th>"
             "<th>Fingerprint</th><th>Folder</th><th>Send or check</th></tr></thead><tbody>" + "".join(rows) +
             "</tbody></table></div>") if rows else "<p><i>No exports with fingerprints yet. Run the export once.</i></p>"
    open_cmd = ("In File Explorer, open the folder that holds <code>export_iphone_messages.py</code>, click the "
                "address bar at the top, type <code>cmd</code> and press Enter. A Command Prompt window opens in "
                "that folder." if win else
                "Open Terminal, then type <code>cd</code>, a space, drag the folder that holds "
                "<code>export_iphone_messages.py</code> into the window, and press Return.")
    sep = "\\" if win else "/"
    new_file = ("open the export's folder in File Explorer (click its date in the table). Right-click an empty "
                "spot, choose <b>New &rarr; Text Document</b>, and name it <b>KEEP</b>. (Windows may add "
                "&ldquo;.txt&rdquo; out of sight; that's fine.)" if win else
                "open the export's folder (click its date in the table) and create an empty file named "
                "<b>KEEP</b> in it, for example with <code>touch KEEP</code> in Terminal.")
    body = f"""
<div class='note'><b>Not legal advice.</b> This page explains what the export tool records and how to preserve
and check it. Ask your attorney what they need before relying on it. They may also want a forensic copy taken
directly from the phone.</div>

<h2>1. Make a fresh backup and export</h2>
<ol>
<li>Connect the iPhone and back it up (Apple Devices app on Windows, Finder on a Mac). Make sure
<b>Encrypt local backup</b> is off.</li>
<li>Run the export ({'double-click <code>export_iphone_messages.bat</code>' if win else
'run <code>./export_iphone_messages.sh</code> in Terminal'}). Each run makes a
new <code>Messages_&hellip;</code> folder and lists it in the table below.</li>
<li>At the end, the window shows a line starting <b>Fingerprint of this run</b>. That code is also in the table.</li>
</ol>

<h2>2. Find the messages you need</h2>
<ul>
<li>Use <a href='search.html'>Search</a>: pick a date range and a conversation, or type words. <b>Save all matches
as CSV</b> gives a spreadsheet; click a date to see the message in its conversation.</li>
<li>To make a readable copy of a conversation, open it and press <b>Ctrl+P</b> (<b>&#8984;P</b> on a Mac), then
choose <b>Save as PDF</b>.</li>
<li>Edited messages show their earlier versions; the <a href='edits.html'>Edited messages</a> page lists them all.</li>
</ul>

<h2>3. Keep the export from being cleaned up</h2>
<p>Export folders are deleted automatically after {keep_days if keep_days and keep_days > 0 else 'a while'} days.
To keep one for good, {new_file} The tool never deletes a folder with a KEEP file. The <b>Folder</b> column below
shows which exports are kept.</p>

<h2>4. Send the fingerprint to someone else, right away</h2>
<p>The fingerprint is a 64-character code calculated from the exact contents of the export. If anything in the
export changes later, even one character, checking it will show that. To also show <i>when</i> the export
existed, send its fingerprint to someone else soon after exporting: click <b>Email it</b> below and send it to
your attorney, or to yourself at a different email provider. Their copy, with its date, is independent proof.</p>

<h2>5. Check an export later</h2>
<ol>
<li>{open_cmd}</li>
<li>Click <b>Copy check command</b> for the export in the table, paste it into the window ({'right-click or '
'Ctrl+V' if win else '&#8984;V'}), and press Enter.</li>
<li>The last line says <b>RESULT: every file matches its recorded fingerprint</b>, or lists each file that is
<b>CHANGED</b> or <b>MISSING</b>.</li>
</ol>

<h2>6. What to give your attorney</h2>
<ul>
<li>The export's <code>Messages_&hellip;</code> folder. It holds <code>messages.csv</code> (every message, one
record each), <code>raw{sep}sms.db</code> (an untouched copy of the phone's message database, the strongest record),
<code>integrity.json</code> (the fingerprints, the phone's details and the backup date) and the summary.</li>
<li>To count the messages in <code>messages.csv</code>, open it in Excel or another spreadsheet, or use the
<b>On phone</b> number for that export on the <a href='history.html'>Export history</a> page. Don't count lines in
a text editor: a message with line breaks spans several lines there but is still one message.</li>
<li>Photos and files are stored once in the <code>Archive{sep}attachments</code> folder. Ask whether they want those,
or only the ones in the conversations that matter.</li>
<li>To send a folder as one file, right-click it and choose <b>{'Send to &rarr; Compressed (zipped) folder'
if win else 'Compress'}</b>.</li>
<li>The fingerprint you emailed them, and the date you sent it.</li>
</ul>
<p class='small'>The export contains private messages from everyone in your conversations. Share only what is needed.</p>

<h2>Your exports and their fingerprints</h2>
{table}

<h2>What an export can't show</h2>
<ul>
<li>Messages deleted from the phone before a backup was made were never exported.</li>
<li>An unsent message keeps no text, and edit history is only what the phone kept.</li>
<li>Photos stored only in iCloud aren't in the backup; they're listed by name only.</li>
<li>Fingerprints prove the files are unchanged since they were recorded, not who made them or when. That's why
step&nbsp;4 matters.</li>
</ul>"""
    js = r"""
document.querySelectorAll('button.cp').forEach(function(b){ b.addEventListener('click', function(){
  var t = b.dataset.t, done = function(){ var o = b.textContent; b.textContent = 'Copied'; setTimeout(function(){ b.textContent = o; }, 1500); };
  function fallback(){ var a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select();
    try { document.execCommand('copy'); done(); } catch (e) { window.prompt('Copy this:', t); } a.remove(); }
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(done, fallback); else fallback();
});});"""
    write_file(site / "evidence.html", report_page(
        "Using your exports as evidence",
        "A step-by-step guide: how to keep an export, prove it hasn't changed, and what to hand over.", body, js))


def build_history_page(site, archive, root):
    """Archive/history.html: every export run, newest first, with links to its folder and what's new."""
    E = html.escape
    rows = []
    for stamp, sm in archive.runs():
        folder = root / f"Messages_{stamp}"
        exists = folder.is_dir()
        wn = sm.get("whats_new") or {}
        when = f"{stamp[:10]} {stamp[11:13]}:{stamp[13:15]}:{stamp[15:17]}"
        status = ("incomplete" if sm.get("incomplete") else "ok") if exists else "folder cleaned up"
        warnings = sm.get("warnings") or []
        rows.append({
            "export": when, "folder": folder.name, "status": status,
            "backup_made": (sm.get("backup_date") or "")[:16].replace("T", " "),
            "messages_on_phone": sm.get("messages_exported", ""),
            "new_messages": wn.get("new_messages", "" if not wn else 0),
            "new_conversations": wn.get("new_conversations", ""),
            "number_changes": wn.get("number_changes", ""),
            "new_numbers": wn.get("new_numbers", ""),
            "no_longer_on_phone": wn.get("no_longer_on_phone", ""),
            "archive_total": sm.get("archive_messages", ""),
            "attachments_added": sm.get("attachments_copied", ""),
            "old_folders_deleted": len(sm.get("old_daily_folders_deleted") or []),
            "warnings": len(warnings), "integrity_sha256": sm.get("integrity_sha256") or "", "_warn_text": "\n".join(warnings), "_exists": exists,
            "_has_wn": exists and (folder / "whats_new.html").exists(),
            "_same_backup": False, "_fp": sm.get("integrity_sha256") or ""})
    # flag runs that re-read a backup already exported (the phone wasn't backed up in between)
    for newer, older in zip(rows, rows[1:]):
        if newer["backup_made"] and newer["backup_made"] == older["backup_made"]:
            newer["_same_backup"] = True

    def num(v):
        return f"{v:,}" if isinstance(v, int) else E(str(v))

    h = ["<div class='filterbar'><input id='flt' placeholder='Filter by date or status&hellip;'></div>",
         "<div class='wide'><table class='sortable'><thead><tr><th>Export</th><th>Backup made</th>"
         "<th class='n' title='Messages on the phone in that backup'>On phone</th><th class='n'>New</th>"
         "<th class='n' title='New conversations'>New convs</th><th class='n' title='Contacts who started using a "
         "different number'>Num. changes</th><th class='n' title='Messages that were no longer on the phone'>Gone</th>"
         "<th class='n' title='Messages in the archive after the run'>Archive</th>"
         "<th class='n' title='Photos and files added to the archive'>Files</th><th>Status &amp; links</th>"
         "</tr></thead><tbody>"]
    for r in rows:
        link = f"../{r['folder']}/"
        exp = (f"<a href='{E(link)}index.html'>{E(r['export'])}</a>" if r["_exists"] else E(r["export"]))
        new = num(r["new_messages"])
        if r["_has_wn"] and r["new_messages"] not in ("", None):
            new = f"<a href='{E(link)}whats_new.html'>{new}</a>"
        backup = E(r["backup_made"]) + (" <span class='small' title='Same backup as the previous run: the phone "
                                         "was not backed up in between'>(same)</span>" if r["_same_backup"] else "")
        status = {"ok": "ok", "incomplete": "<span class='gonetag'>incomplete</span>",
                  "folder cleaned up": "<span class='small'>folder cleaned up</span>"}[r["status"]]
        if r["warnings"]:
            status += f" <span class='small' title='{E(r['_warn_text'])}'>&middot; {r['warnings']} warning(s)</span>"
        links = (f"<a href='{E(link)}whats_new.html'>what&rsquo;s new</a> &middot; "
                 f"<a href='{E(link)}export_summary.txt'>summary</a> &middot; "
                 f"<a href='{E(link)}messages.csv'>CSV</a>"
                 + (f" &middot; <a href='{E(link)}{INTEGRITY_FILE}' title='SHA-256 of {INTEGRITY_FILE}: "
                    f"{E(r['_fp'])}'>fingerprints</a>" if r["_fp"] else "")) if r["_exists"] and r["status"] == "ok" else ""
        h.append(f"<tr><td class='dt'>{exp}</td><td class='dt'>{backup}</td><td class='n'>{num(r['messages_on_phone'])}</td>"
                 f"<td class='n'>{new}</td><td class='n'>{num(r['new_conversations'])}</td>"
                 f"<td class='n'>{num(r['number_changes'])}</td><td class='n'>{num(r['no_longer_on_phone'])}</td>"
                 f"<td class='n'>{num(r['archive_total'])}</td><td class='n'>{num(r['attachments_added'])}</td>"
                 f"<td>{status}{('<div class=small>' + links + '</div>') if links else ''}</td></tr>")
    h.append("</tbody></table></div>")
    n_same = sum(r["_same_backup"] for r in rows)
    write_file(site / "history.html", report_page(
        "Export history",
        f"Every export run, newest first ({len(rows):,}). Click a date to open that run's folder, or the New count "
        f"for its what&rsquo;s-new report. Runs whose folder was removed by the 30-day cleanup stay listed; their "
        f"messages are in the archive. Hover a warning count to read it."
        + (f" {n_same} run(s) re-read the same backup as the run before (marked <i>same</i>): back up the phone "
           f"to pick up new messages." if n_same else ""),
        "".join(h)))
    write_csv(site / "history.csv", rows)


def build_conversations(records, overrides):
    """Group records into conversations (merged by name). Sets record['category']. Returns (rows, convs)."""
    convs = defaultdict(list)
    for rec in records:
        convs[rec["conversation"]].append(rec)
    conv_rows, used_files = [], set()
    for name, msgs in convs.items():
        fname, n = safe_name(name), 2
        while fname.lower() in used_files:          # two long names can shorten to the same file name
            fname, n = f"{safe_name(name, 76)} ({n})", n + 1
        used_files.add(fname.lower())
        cids = sorted({str(m["chat_id"]) for m in msgs if m.get("chat_id")})
        member_nums = defaultdict(set)              # name -> numbers, from chat members and actual senders
        for m in msgs:
            for label, canon in m.get("_chat_members") or []:
                if label:
                    member_nums[label].add(canon)
            if m["direction"] == "received" and m.get("sender_handle"):
                member_nums[m["sender"]].add(m["sender_handle"])
        people = sorted({label for m in msgs for label, _ in (m.get("_chat_members") or []) if label})
        members = []                                # [(name, "number, number")]; nums blank when name is the number
        for label in sorted(member_nums):
            nums = ", ".join(pretty_number(x) for x in sorted(member_nums[label]) if x and x != label)
            members.append((label, nums))
        has_contact = any(nums for _, nums in members)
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
            "group_chat": "yes" if len(members) > 1 else "",
            "messages": len(msgs),
            "sent": sum(m["direction"] == "sent" for m in msgs),
            "received": sum(m["direction"] == "received" for m in msgs),
            "attachments": sum(len(m.get("_atts") or []) for m in msgs),
            "not_on_phone": sum(m.get("on_phone") == "no" for m in msgs),
            "first_message": msgs[0]["date_local"],
            "last_message": msgs[-1]["date_local"],
            "chat_ids": ";".join(cids),
            "file": f"conversations/{fname}.html",
        })
    conv_rows.sort(key=lambda c: c["last_message"], reverse=True)
    return conv_rows, convs


def write_csv(path, rows, path_prefix=""):
    """Write dict rows; columns starting with '_' are internal. path_prefix is put before attachment paths."""
    cols = []
    for r in rows[:1] + rows[-1:]:
        cols += [k for k in r if not k.startswith("_") and k not in cols]
    import io
    f = io.StringIO(newline="")
    if True:
        w = csv.DictWriter(f, fieldnames=cols or ["empty"], extrasaction="ignore")
        w.writeheader()
        for r in rows:
            if path_prefix and r.get("_atts") is not None:
                r = dict(r, attachments=" | ".join((path_prefix + a["path"]) if a["path"] else f"[not in backup] {a['name']}"
                                                   for a in r["_atts"]))
            w.writerow(r)
    write_file(path, f.getvalue(), encoding="utf-8-sig")


def anchor_of(m):
    return f"g{m['guid']}" if m.get("guid") else f"m{m.get('message_id')}"


SEARCH_HELP_EXAMPLES = [
    ('\\bcats?\\b', 'the word cat or cats, nothing longer', 'my cats'),
    ('\\b(cat|dog)s?\\b', 'cat, cats, dog or dogs', 'walked the dogs'),
    ('colou?r', 'color or colour (the u is optional)', 'favourite colour'),
    ('gr[ae]y', 'gray or grey', 'grey car'),
    ('\\d{3}-\\d{4}', 'phone-number endings like 555-0123', 'call 555-0123'),
    ('\\(?\\d{3}\\)?[ .-]?\\d{3}[ .-]?\\d{4}', 'phone numbers in most formats', '(832) 555-0123'),
    ('\\$\\d[\\d,]*(\\.\\d{2})?', 'dollar amounts', 'it was $1,622.67'),
    ('\\b\\d{1,2}/\\d{1,2}(/\\d{2,4})?\\b', 'dates like 11/6 or 11/06/2026', 'on 11/06/2026'),
    ('\\b\\d{1,2}(:\\d{2})? ?(am|pm)\\b', 'times like 3pm or 10:30 am', 'at 10:30 am'),
    ('[\\w.+-]+@[\\w-]+\\.[\\w.]+', 'email addresses', 'mail me at sam@example.com'),
    ('https?://\\S+', 'web links', 'see https://example.com/page'),
    ('\\b\\d{6}\\b', 'six-digit numbers, such as verification codes', 'your code is 654321'),
    ('^ok$', 'messages that are exactly “ok”', 'ok'),
    ('^(yes|yep|yeah)\\b', 'messages that start with yes, yep or yeah', 'yeah sounds good'),
    ('\\?$', 'messages that end with a question mark', 'are you coming?'),
    ('\\bmeet\\b.*\\btomorrow\\b', 'meet followed later by tomorrow', "let's meet for lunch tomorrow"),
    ('(?=.*\\bcat\\b)(?=.*\\bvet\\b)', 'messages with both cat and vet, in any order', 'the vet said the cat is fine'),
    ('\\b\\w+ing\\b', 'words ending in -ing', 'running late'),
    ('(.)\\1\\1', 'the same character three times in a row (soooo, !!!)', 'soooo good'),
    ('[\\u{1F600}-\\u{1F64F}]', 'smiley-face emoji', 'thanks 😊'),
]


# <help-search> (tests/make_site_pages.py copies this block into the website's Guide page)
HELP_SEARCH_JS = r"""
/* Help search, adapted from Hearthvault's: no AI, just the words typed matched to the Help sections (simple word
   stems, rarer words counting more, words in a heading a little more). It can't invent anything and works offline.
   The page needs #helpSearch (input), #helpResults (box) and #helpBody (the text: h2 topics, h3 parts). */
(function () {
  var STOP = new Set(('a about above after again all am an and any are as at be because been before being below between ' +
    'both but by can could did do does doing down during each few for from further had has have having he her here hers ' +
    'him his how i if in into is it its just me more most my no nor not now of off on once only or other our out over own ' +
    'same she should so some such than that the their them then there these they this those through to too under until up ' +
    'very was we were what when where which while who whom why will with would you your tell know please give show find ' +
    'get make need want like also us one two new app program use using used way').split(' '));
  function words(text) {
    var out = new Set(), m = (text.toLowerCase().match(/[a-z0-9]+/g) || []);
    m.forEach(function (w) {
      if (w.length < 3 || STOP.has(w)) return;
      var ends = ['ing', 'ies', 'es', 'ed', 's'];
      for (var i = 0; i < ends.length; i++) {
        var e = ends[i];
        if (w.length > e.length + 2 && w.slice(-e.length) === e) { w = w.slice(0, -e.length) + (e === 'ies' ? 'y' : ''); break; }
      }
      out.add(w);
    });
    return out;
  }
  var sections = null;
  function load() {
    if (sections) return sections;
    sections = [];
    var topic = '', cur = null;
    function start(title, at) { cur = { title: title, at: at, text: '', index: false }; sections.push(cur); }
    Array.prototype.forEach.call(document.getElementById('helpBody').children, function (node) {
      if (node.tagName === 'H2') { topic = node.textContent.trim(); start(topic, node); }
      else if (node.tagName === 'H3') start((topic ? topic + ' › ' : '') + node.textContent.trim(), node);
      else if (cur) {
        // innerText keeps the gaps between table cells and list items ("--verify FOLDER Check…", not "FOLDERCheck")
        cur.text += (node.innerText || node.textContent) + ' ';
        // a list whose every item starts with a link is an index of other sections (the Features list): skip it
        var items = node.tagName === 'UL' || node.tagName === 'OL' ? Array.prototype.slice.call(node.children) : [];
        if (items.length > 3 && items.every(function (li) { var f = li.firstChild; return f && f.nodeName === 'A'; }))
          cur.index = true;
      }
    });
    sections = sections.filter(function (p) {
      p.text = p.text.replace(/\s+/g, ' ').trim();
      p.words = words(p.title + ' ' + p.text);
      p.head = words(p.title);
      return p.text.length > 0 && !p.index;
    });
    return sections;
  }
  /* The words typed so far. The last one, while it's still being typed (no space after it), also matches any
     word that starts with it, so results show up and narrow as you type ("archi" finds archive). */
  function terms(query) {
    var raw = query.toLowerCase(), m = raw.match(/[a-z0-9]+/g) || [], partial = '', out = [];
    if (m.length && /[a-z0-9]$/.test(raw)) partial = m.pop();
    words(m.join(' ')).forEach(function (w) { out.push({ w: w }); });
    if (partial.length >= 2 && !STOP.has(partial)) {
      var whole = Array.from(words(partial))[0] || '';
      if (!out.some(function (t) { return t.w === whole; })) out.push({ w: whole, prefix: partial });
    }
    return out;
  }
  function has(set, t) {
    if (t.w && set.has(t.w)) return true;
    if (!t.prefix) return false;
    var found = false;
    set.forEach(function (x) { if (!found && x.indexOf(t.prefix) === 0) found = true; });
    return found;
  }
  function search(query, most) {
    var q = terms(query), all = load(), n = all.length, scored = [];
    if (!q.length) return [];
    all.forEach(function (s) {
      var score = 0;
      q.forEach(function (t) {
        if (!has(s.words, t)) return;
        var df = all.filter(function (x) { return has(x.words, t); }).length;
        score += Math.log((n + 1) / (df + 0.5));
        if (has(s.head, t)) score += 1;
      });
      if (score > 0) scored.push([score, s]);
    });
    return scored.sort(function (a, b) { return b[0] - a[0]; }).slice(0, most || 5).map(function (x) { return x[1]; });
  }
  function snippet(s, q) {
    var parts = s.text.match(/[^.!?]+[.!?]*/g) || [s.text], best = null, bestN = -1;
    parts.forEach(function (t) {
      var ws = words(t), n = 0; q.forEach(function (term) { if (has(ws, term)) n++; });
      if (n > bestN) { bestN = n; best = t; }
    });
    var t = (best || s.text).trim();
    return t.length > 220 ? t.slice(0, 217) + '…' : t;
  }
  function draw() {
    var box = document.getElementById('helpResults'), query = document.getElementById('helpSearch').value.trim();
    box.textContent = '';
    var q = terms(query);
    if (!q.length) { box.hidden = true; return; }      // nothing to look for yet (empty, one letter, or "the")
    box.hidden = false;
    var found = search(query);
    if (!found.length) {
      var p = document.createElement('p'); p.className = 'muted';
      p.textContent = 'Nothing in Help matches those words. Try other words, or browse the topics below.';
      box.appendChild(p); return;
    }
    found.forEach(function (s) {
      var b = document.createElement('button'), t = document.createElement('b'), sp = document.createElement('span');
      b.type = 'button'; b.className = 'helphit'; t.textContent = s.title; sp.textContent = snippet(s, q);
      b.appendChild(t); b.appendChild(sp);
      b.onclick = function () {
        s.at.scrollIntoView({ block: 'start' });
        s.at.classList.remove('flash'); void s.at.offsetWidth; s.at.classList.add('flash');
      };
      box.appendChild(b);
    });
  }
  var input = document.getElementById('helpSearch');
  input.addEventListener('input', draw);
  var start = new URLSearchParams(location.search).get('q');
  if (start) { input.value = start; draw(); }
})();
"""
HELP_SEARCH_CSS = """
#helpSearch{width:100%;max-width:40rem;font:inherit;font-size:16px;padding:10px 14px;border:1px solid #c9cfd8;
  border-radius:10px;background:#fff;margin:6px 0 10px;box-sizing:border-box}
.helpresults{display:flex;flex-direction:column;gap:8px;margin-bottom:18px;max-width:46rem}
.helphit{display:block;width:100%;box-sizing:border-box;text-align:left;padding:10px 14px;border-radius:10px;
  background:#fff;border:1px solid #d6dbe2;cursor:pointer;font:inherit;color:inherit;white-space:normal}
.helphit:hover,.helphit:focus-visible{border-color:#0a7cff}
.helphit b{display:block;margin-bottom:2px}
.helphit span{display:block;color:#556172;font-size:.92em;overflow-wrap:anywhere}
.flash{animation:helpflash 2s ease-out}
@keyframes helpflash{from{background:rgba(10,124,255,.15)}to{background:transparent}}
"""
# </help-search>

# <help-html> (written by tests/make_site_pages.py from README.md and CHANGELOG.md: don't edit by hand)
HELP_VERSION = "1.2.0"
KNOWN_CHANGES = ["Check for updates, only when you ask.", "Help, inside the archive.", "Messages imported from other sources.", "Green bubbles for sent MMS", "Website: readable Guide and What's new pages.", "Clearer wording on counting messages.", "Date stays at the top of conversations.", "Changelog.", "Date panel on long conversations.", "Exact conversation match in Search.", "Encrypted backups explained.", "Messages:", "Search:", "Reports:", "Exports and evidence:", "Install:"]
HELP_HTML = r"""
<p>A repeatable, free export of iPhone <b>Messages</b> (iMessage, SMS, RCS) on a Windows PC (Mac and Linux work too; see <a href="#mac-and-linux">Mac and Linux</a>).</p>
<p>It reads the local iPhone backup that Apple's <b>Apple Devices</b> app makes. Every message it has ever exported goes into one cumulative <b>archive</b>, with readable transcripts, offline search across all the years, and CSV files for Excel. Each run also leaves a small time-stamped folder with a "what's new since last time" report.</p>
<p>No third-party software, no cloud service, Python standard library only. (On Mac and Linux, one optional add-on makes thumbnails for iPhone HEIC photos; see <a href="#heic-photo-previews">HEIC photo previews</a>.)</p>
<h2 id="features">Features</h2>
<p><b>Browse and search</b></p>
<ul><li><a href="#all-conversations">All conversations</a>: one start page, people first, sortable and filterable</li><li><a href="#conversation-transcripts">Conversation transcripts</a> with photos, reactions, replies, effects and number changes; group members with their numbers; the date pinned at the top as you scroll</li><li><a href="#search-across-every-message">Search across every message</a>: whole words, wildcards or regular expressions (with a help page), dates, conversation; photo previews; save results as CSV</li><li><a href="#people-vs-automated">People vs. automated</a>: verification codes, alerts and businesses kept apart</li></ul>
<p><b>Keep everything</b></p>
<ul><li><a href="#exportsarchive-the-main-view">Cumulative archive</a>: every message ever exported, photos stored once</li><li><a href="#kept-after-deletion">Kept after deletion</a>: messages deleted from the phone stay, labelled</li><li><a href="#whats-new-since-the-last-export">What's new since the last export</a> and the <a href="#export-history">export history</a></li><li><a href="#each-runs-folder">Each run's folder</a>, with <a href="#automatic-cleanup-of-daily-folders">automatic cleanup</a> after 30 days</li></ul>
<p><b>Reports</b></p>
<ul><li><a href="#report-contact-number-history">Contact number history</a> and <a href="#report-contact-summary">contact summary</a></li><li><a href="#report-havent-talked-in-a-while">Haven't talked in a while</a> and <a href="#report-activity-over-time">activity over time</a></li><li><a href="#report-attachments">Attachments</a> with thumbnails, including <a href="#heic-photo-previews">HEIC photos</a></li><li><a href="#report-link-library">Link library</a>, <a href="#report-edited-messages">edited messages</a> with their earlier text, and <a href="#report-possible-spam">possible spam</a></li></ul>
<p><b>Evidence</b></p>
<ul><li><a href="#legal-use-guide">Legal use guide</a>: step-by-step page with your exports' fingerprints</li><li><a href="#using-exports-as-evidence">Using exports as evidence</a>: fingerprints, <code>--verify</code>, keeping a run's folder, and the limits</li></ul>
<p><b>Running it</b></p>
<ul><li><a href="#quick-install">Quick install</a> with one command, or <a href="#one-time-setup-windows">Windows setup</a> by hand, <a href="#mac-and-linux">Mac and Linux</a>, <a href="#options">options</a></li><li><a href="#running-on-a-schedule-task-scheduler">Running on a schedule</a> with Task Scheduler or cron</li><li><a href="https://exportiphonemessages.org/changes.html">What changed in each release</a></li><li><a href="#help-inside-the-archive">Help inside the archive</a>, searchable and offline</li><li><a href="#troubleshooting-the-pc-doesnt-see-the-iphone">Troubleshooting a phone the PC doesn't see</a>, <a href="#encrypted-backups">encrypted backups</a> and <a href="#getting-help-and-feedback">getting help</a></li></ul>
<h2 id="quick-install">Quick install</h2>
<p><b>Windows:</b> open <b>PowerShell</b> (Start menu, type <i>PowerShell</i>), paste this line and press Enter. No administrator rights are needed.</p>
<pre><code>irm https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.ps1 | iex</code></pre>
<p>It walks you through everything:</p>
<ol><li>Installs Python if needed (with winget, for your user only).</li><li>Offers to install Apple's <b>Apple Devices</b> app from the Microsoft Store.</li><li>Asks for a folder (default: <i>Documents\iPhone Messages Export</i>; a OneDrive folder works well) and downloads the script there.</li><li>Adds <b>Export iPhone Messages</b> and <b>iPhone Messages archive</b> shortcuts to the Start menu and desktop.</li><li>Offers to run the export every day (Task Scheduler).</li><li>If an iPhone backup is already on the PC, offers to run the first export and opens the archive.</li></ol>
<p>Run the same line again to <b>update</b> to the newest version; your exports are never touched. The <a href="https://exportiphonemessages.org/changes.html">changelog</a> lists what changed in each release. To <b>remove</b> it, run the line and answer <b>U</b>: the program files, shortcuts and schedule are removed and your exports are kept.</p>
<p><b>Mac or Linux:</b> paste this into Terminal (see <a href="#mac-and-linux">Mac and Linux</a> for the backup step):</p>
<pre><code>curl -fsSL https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.sh | sh</code></pre>
<p><i>Why not a downloadable .exe?</i> Windows 11's <b>Smart App Control</b> blocks programs that aren't digitally signed, and it can't be bypassed for one app, so an unsigned .exe would simply not run on many PCs. The installer only uses Python (which is signed) and the script itself, so it works with Smart App Control turned on. You can read the installers before running them: <a href="https://github.com/leducjjr/export-iphone-messages/blob/main/install.ps1">install.ps1</a>, <a href="https://github.com/leducjjr/export-iphone-messages/blob/main/install.sh">install.sh</a>.</p>
<hr>
<h2 id="feature-tour">Feature tour</h2>
<p><i>Every screenshot uses made-up demo data, never real messages.</i></p>
<h3 id="all-conversations">All conversations</h3>
<p>The start page: a search box, what's new since the last run, and every conversation, with people listed first. A panel on the left of every page links to all the pages, grouped as <b>Messages</b>, <b>People &amp; numbers</b>, <b>Activity &amp; content</b>, and <b>Exports &amp; evidence</b>. It moves to the top on narrow screens and is left out when you print. Columns sort when clicked, and the filter box matches names or numbers. Counts show new messages and messages no longer on the phone.</p>
<p></p>
<h3 id="people-vs-automated">People vs. automated</h3>
<p>Verification codes, alerts, toll-free numbers, sender IDs and system numbers are kept apart from people. Tick <b>Show automated</b> to see them. A conversation can be moved either way in <code>conversation_categories.csv</code>.</p>
<p></p>
<h3 id="conversation-transcripts">Conversation transcripts</h3>
<p>Laid out like the Messages app: photos inline, reactions, replies, edits and effects.</p>
<p>Each conversation opens with a <b>members table</b>: everyone in a group chat (or the contact, in a one-to-one chat) with their phone numbers or email addresses, written in a readable form such as <code>+1 (281) 555-0101</code>. Someone who isn't in your contacts shows as <i>(not in contacts)</i> next to their number. In group chats every message also shows who sent it and from which number.</p>
<p></p>
<p>A divider marks where a contact switched numbers. Each day starts with its date and weekday, and that date stays pinned at the top of the window while you scroll through the day, so you always know when the messages on screen were sent.</p>
<p>Long conversations get a <b>date panel</b> on the right: every year and month with its message count. Click a month to jump to it, use <b>Go to a day</b>, or the <b>Oldest</b> and <b>Newest</b> buttons. As you scroll, the panel highlights the month you're reading. It's hidden on narrow windows and when printing.</p>
<p></p>
<p></p>
<h3 id="search-across-every-message">Search across every message</h3>
<p>Offline search with filters for conversation, people or automated, sent or received, and dates. Click a date to jump to that message. Words match <b>whole words</b> by default, so "cat" finds "cat" and "cat's" but not "location". Use <code>*</code> for any letters (<code>cat*</code> finds cats and catering) and <code>?</code> for one letter. Switch to <b>Anywhere in a word</b> to match parts of words, or <b>Regular expression</b> for patterns such as <code>\bcats?\b</code> or <code>\d{3}-\d{4}</code>. The <b>Search help &amp; pattern examples</b> page, linked next to the search box, explains each mode and lists ready-made patterns (phone numbers, amounts, dates, emails, links) with a <b>Try it</b> link for each. You don't need a search word: pick just a date range (and, for example, <b>Received</b>) to list every message from those days. <b>Save all matches as CSV</b> downloads every match, not only the first 500 shown. Photos and link previews show as thumbnails (untick <b>Previews</b> to hide them). <b>Edited messages only</b> lists edited messages; their earlier versions are searchable, shown under each result, and included in the CSV.</p>
<p></p>
<p></p>
<h3 id="help-inside-the-archive">Help, inside the archive</h3>
<p><b>Help</b> in the sidebar has this guide, built in so it works offline. Type a few words in its search box, such as "deleted from my phone" or "encrypted backup", and it shows the matching parts as you type, even partway through a word, each with the sentence that matched. Click one to jump to it. It only matches words, with no AI involved, so it can't make anything up. The same search is on the <a href="https://exportiphonemessages.org/guide.html">website's Guide</a>.</p>
<p></p>
<h3 id="whats-new-since-the-last-export">What's new since the last export</h3>
<p>New messages, new conversations, number changes, numbers seen for the first time, and messages that disappeared from the phone since the previous run.</p>
<p></p>
<h3 id="kept-after-deletion">Kept after deletion</h3>
<p>A message deleted from the phone stays in the archive, labelled with the date it was last seen.</p>
<p></p>
<h3 id="report-contact-number-history">Report: contact number history</h3>
<p>Every number or email each contact has used with you, first and last use, which one is current, and numbers saved on more than one contact card.</p>
<p></p>
<h3 id="report-contact-summary">Report: contact summary</h3>
<p>Per contact: messages, first and last, busiest year, who usually starts conversations, typical reply times (yours and theirs), and messages they sent in group chats.</p>
<p></p>
<h3 id="report-havent-talked-in-a-while">Report: haven't talked in a while</h3>
<p>People you used to text, longest silence first, with filters for how long and how many messages.</p>
<p></p>
<h3 id="report-activity-over-time">Report: activity over time</h3>
<p>Messages per month (sent and received), a weekday-by-hour heatmap of when you text, and a yearly table. Hover for numbers, and pick one conversation to see just that person or group. Everything is clickable: a month opens a day-by-day chart for that month, a day or a heatmap square (say, Thursdays at 3 PM) opens those exact messages in Search, and <b>Go to a day</b> jumps straight to one date.</p>
<p></p>
<h3 id="report-attachments">Report: attachments</h3>
<p>Every photo, video, voice message, link preview and file, with a clickable preview, its type, date, conversation and sender. Filter by type, by saved vs. iCloud-only, or by name. Photos show a thumbnail and videos their first frame (loaded as you scroll). iPhone HEIC photos show a JPEG thumbnail (see <a href="#heic-photo-previews">HEIC photo previews</a>). Other formats the browser can't display, such as some iPhone videos, show a labelled tile that still opens the file. iCloud-only items keep their name and date so they can be matched to iCloud for Windows.</p>
<p></p>
<h3 id="report-link-library">Report: link library</h3>
<p>Every web link found in your messages, newest first, with the most-shared websites as one-click filters. Links open in a new tab; dates open the message.</p>
<p></p>
<h3 id="report-edited-messages">Report: edited messages</h3>
<p>Every message that was edited after sending (iOS 16 and later), with the original wording, any versions in between, and the text as it reads now. Filter by text, by people or automated, and by who edited it. In the conversation itself, an edited message has an <b>Edited N times: show earlier text</b> link that opens the history in place. Also saved as <code>edits.csv</code>, and every message in <code>messages.csv</code> has an <code>earlier_text</code> column.</p>
<p></p>
<h3 id="legal-use-guide">Legal use guide</h3>
<p>A step-by-step page in the archive for anyone who may need their messages as evidence: how to keep an export from being cleaned up, send its fingerprint to an attorney, check later that nothing changed, make PDF copies of conversations, and what to hand over. It lists every export with its fingerprint, a <b>Copy</b> button, an <b>Email it</b> link, and a <b>Copy check command</b> button with the exact command to paste. Details are in <a href="#using-exports-as-evidence">Using exports as evidence</a>.</p>
<p></p>
<h3 id="report-possible-spam">Report: possible spam</h3>
<p>One-on-one senders who aren't in your contacts and whom you never answered, scored by how junk-like they look (email or international sender, a link, one-off, deleted). Verification codes and named sender IDs are left out. Includes how to block or report on the iPhone.</p>
<p></p>
<h3 id="export-history">Export history</h3>
<p>Every run, newest first: when it ran, which backup it read, how many messages were new, number changes, messages gone from the phone, and links to that run's folder, what's-new report, summary and CSV. Runs whose folder was removed by the 30-day cleanup stay listed. A run that re-read the same backup as the one before is marked <i>same</i>, a reminder to back up the phone. Each run's <b>fingerprints</b> link opens its <code>integrity.json</code>, and <code>history.csv</code> lists every run's fingerprint.</p>
<p></p>
<h3 id="each-runs-folder">Each run's folder</h3>
<p>Every run also leaves a small dated folder with links to the archive, its what's-new report and the CSV files.</p>
<p></p>
<h2 id="what-you-get">What you get</h2>
<p>Open <b><code>exports/index.html</code></b>. It takes you to the archive.</p>
<pre><code>exports/
  index.html                  -&gt; opens Archive/index.html
  Archive/                    all messages ever exported (updated every run)
  Messages_YYYY-MM-DD_HHMMSS/ one small folder per run</code></pre>
<h3 id="exportsarchive-the-main-view"><code>exports/Archive/</code>: the main view</h3>
<p>Messages are added to the archive and never removed. If a message disappears from the phone (deleted, or removed by a setting such as "Keep Messages: 1 Year"), it stays in the archive with a <b>"no longer on phone"</b> label and the date it was last seen.</p>
<div class="tablewrap"><table><thead><tr><th>File / folder</th><th>What it is</th></tr></thead><tbody><tr><td><code>index.html</code></td><td>Start here. Search box, what's-new banner, and every conversation (sortable, filterable). People are listed first; automated senders (verification codes, alerts) are in their own section. Columns show new messages and messages no longer on the phone.</td></tr><tr><td><code>search.html</code></td><td>Offline search across every message in the archive. Filters for conversation, people or automated, sent or received, and date range. Click a result to jump to that message.</td></tr><tr><td><code>conversations/*.html</code></td><td>One transcript per conversation, laid out like the Messages app, with photos, video and voice messages inline, plus reactions, replies, edits and effects. Each message shows which phone number was used, and a divider marks where a contact switched numbers.</td></tr><tr><td><code>attachments/&lt;conversation&gt;/</code></td><td>Photos, videos and files, stored <b>once</b> and renamed <code>YYYY-MM-DD_HHMMSS_&lt;original name&gt;</code>. A file is kept even if the phone later offloads it to iCloud.</td></tr><tr><td><code>attachments.html</code> / <code>attachments.csv</code></td><td><b>Attachments</b>: every photo, video, voice message and file with date, conversation, sender, type, and whether the file is saved in the archive or only in iCloud.</td></tr><tr><td><code>links.html</code> / <code>links.csv</code></td><td><b>Link library</b>: every web link in your messages, with website, sender and the message it came in.</td></tr><tr><td><code>spam.html</code> / <code>spam.csv</code></td><td><b>Possible spam</b>: unknown one-on-one senders you never answered, with a score and the reasons.</td></tr><tr><td><code>history.html</code> / <code>history.csv</code></td><td><b>Export history</b>: every run with its backup date, new messages, number changes, messages gone from the phone, warnings, and links to its folder and what's-new report. The log is kept in <code>archive.db</code>, so runs stay listed after their folder is cleaned up.</td></tr><tr><td><code>numbers.html</code> / <code>numbers.csv</code></td><td><b>Number history</b>: every number or email each saved contact has used with you, first and last use, which one is current, and numbers saved on more than one contact card (<code>shared_numbers.csv</code>).</td></tr><tr><td><code>contacts.html</code> / <code>contacts.csv</code></td><td><b>Contact summary</b>: per contact you've texted one-on-one: messages sent and received, first and last, busiest year, share of conversations you started, typical reply time (yours and theirs), and messages they sent in group chats.</td></tr><tr><td><code>quiet.html</code></td><td><b>Haven't talked in a while</b>: contacts sorted by time since the last message, with filters for how long and how many messages you used to exchange.</td></tr><tr><td><code>activity.html</code> / <code>activity.csv</code></td><td><b>Activity over time</b>: messages per month (sent and received), a weekday-by-hour heatmap, and a yearly table, for everyone or one conversation. <code>activity.csv</code> has monthly totals.</td></tr><tr><td><code>messages.csv</code></td><td>Every message in the archive, plus <code>on_phone</code>, <code>first_seen_export</code>, <code>last_seen_export</code> and <code>removed_from_phone_by</code>.</td></tr><tr><td><code>conversations.csv</code></td><td>One row per conversation: category, participants and numbers, counts, first and last message.</td></tr><tr><td><code>archive.db</code></td><td>The archive itself (SQLite). The HTML and CSV are regenerated from it on every run.</td></tr></tbody></table></div>
<h3 id="exportsmessages_yyyy-mm-dd_hhmmss-one-per-run"><code>exports/Messages_YYYY-MM-DD_HHMMSS/</code>: one per run</h3>
<p>These are lightweight: no photos or transcripts, which live in the archive.</p>
<div class="tablewrap"><table><thead><tr><th>File</th><th>What it is</th></tr></thead><tbody><tr><td><code>index.html</code></td><td>Links to the archive, the what's-new report and the CSVs.</td></tr><tr><td><code>whats_new.html</code> / <code>whats_new.csv</code></td><td>Changes since the previous run: new messages, new conversations, contacts who started using a different number, numbers seen for the first time, and messages that are no longer on the phone.</td></tr><tr><td><code>messages.csv</code></td><td>Every message on the phone at the time of this backup, one record each. A message with line breaks spans several lines in a text editor but is still one record: count messages in Excel, or use the export's message count (<b>On phone</b> on the Export history page, or <code>messages_exported</code> in <code>export_summary.json</code>), not by counting lines. Attachment paths point into <code>../Archive/</code>.</td></tr><tr><td><code>conversations.csv</code>, <code>handles.csv</code></td><td>Conversations, and every phone number or email with its contact name, at the time of this backup.</td></tr><tr><td><code>raw/</code></td><td>Snapshot of the original <code>sms.db</code> and <code>AddressBook.sqlitedb</code> from that backup.</td></tr><tr><td><code>export_summary.txt</code> / <code>.json</code></td><td>Which backup was used, counts and warnings.</td></tr><tr><td><code>integrity.json</code></td><td>SHA-256 fingerprints of every file above, of the backup files that were read, and of the archive photos this run's messages refer to. See <a href="#using-exports-as-evidence">Using exports as evidence</a>.</td></tr></tbody></table></div>
<h2 id="one-time-setup-windows">One-time setup (Windows)</h2>
<p>The <a href="#quick-install">quick install</a> does all of this for you. These are the same steps by hand. On a Mac or Linux, see <a href="#mac-and-linux">Mac and Linux</a> instead.</p>
<h3 id="1-get-the-files">1. Get the files</h3>
<p>On the GitHub page, click <b>Code → Download ZIP</b>, unzip it, and put the folder wherever you want the exports to live. A OneDrive folder works well if you want to open them from several PCs. You only need two files: <code>export_iphone_messages.py</code> and <code>export_iphone_messages.bat</code> (<code>export_iphone_messages.sh</code> on Mac or Linux).</p>
<h3 id="2-make-sure-python-39-or-newer-is-installed">2. Make sure Python 3.9 or newer is installed</h3>
<p>Open <b>Command Prompt</b> (press the Windows key, type <code>cmd</code>, press Enter) or <b>PowerShell</b>, and run:</p>
<pre><code>py --version</code></pre>
<div class="tablewrap"><table><thead><tr><th>What you see</th><th>Meaning</th></tr></thead><tbody><tr><td><code>Python 3.12.4</code> (any 3.9 or higher)</td><td>You're set. Skip to step 3.</td></tr><tr><td><code>Python 3.8.x</code> or older</td><td>Too old. Install a newer version below.</td></tr><tr><td><code>'py' is not recognized…</code></td><td>Python isn't installed. Also try <code>python --version</code>. If that opens the Microsoft Store or prints nothing, it's only a Windows placeholder, so install Python below.</td></tr></tbody></table></div>
<p>Other useful checks:</p>
<pre><code>py -0p                  (lists every Python version installed, with its location)
where python            (shows which python.exe Windows finds first)</code></pre>
<p><b>Install Python with winget</b> (built into Windows 10 and 11):</p>
<pre><code>winget --version                                   (confirms winget is available)
winget search Python.Python                        (lists the Python versions you can install)
winget show --id Python.Python.3.13 --versions     (shows the exact releases of one version)
winget install --id Python.Python.3.13 -e          (installs it; use the newest 3.x from the search)</code></pre>
<p>Accept the source agreement if asked (type <code>Y</code>). Windows may show a permission prompt during the install. When it finishes, <b>close the window, open a new one</b>, and run <code>py --version</code> again.</p>
<p>To update later: <code>winget upgrade --id Python.Python.3.13 -e</code>.</p>
<p><b>No winget?</b> Download the installer from <a href="https://www.python.org/downloads/windows/">https://www.python.org/downloads/windows/</a>. On the first screen, tick <b>Add python.exe to PATH</b> and keep the <b>py launcher</b> option selected.</p>
<p>The script uses only Python's built-in libraries, so nothing else needs installing.</p>
<h3 id="3-install-apple-devices">3. Install Apple Devices</h3>
<p><b>Apple Devices</b> is Apple's free Windows app for backing up, updating and syncing an iPhone. It replaced iTunes for device management on Windows.</p>
<ol><li>Open the <b>Microsoft Store</b> app (Start menu → type <i>Microsoft Store</i>).</li><li>Search for <b>Apple Devices</b>. Check that the publisher is <b>Apple Inc.</b></li><li>Click <b>Get</b> (or <b>Install</b>) and wait for it to finish.</li></ol>
<p>Notes:</p>
<ul><li>It's only offered through the Microsoft Store and needs <b>Windows 10 or later</b>. Apple's own instructions: <a href="https://support.apple.com/guide/devices-windows/mchl5ded2763/windows">Install the Apple Devices app on Windows</a>.</li><li>If the installer stays on "Retrieving information from the Microsoft Store…", open the Store app itself and click <b>Get</b> there, rather than using the installer downloaded from the Store website.</li><li>If <b>iTunes</b> is also installed, use Apple Devices for backups. The script finds backups from either app (iTunes keeps them in <code>%APPDATA%\Apple Computer\MobileSync\Backup</code>).</li><li>If your PC can't run Apple Devices, iTunes for Windows also works: the script reads its backups too.</li></ul>
<h3 id="4-back-up-the-iphone-to-the-pc">4. Back up the iPhone to the PC</h3>
<ol><li><b>Connect the iPhone with a cable that carries data</b> (see <a href="#troubleshooting-the-pc-doesnt-see-the-iphone">Troubleshooting: the PC doesn't see the iPhone</a>).</li><li><b>Unlock the phone.</b> When it asks <b>Trust This Computer?</b>, tap <b>Trust</b> and enter your passcode.</li><li>Open Apple Devices and click your iPhone in the sidebar. On the <b>General</b> page:<ul><li>choose <b>Back up all of the data on your iPhone to this computer</b></li><li>leave <b>Encrypt local backup</b> <b>unchecked</b> (the script can't read encrypted backups; if Apple Devices asks <i>Do you want backups to be encrypted?</i>, choose <b>Don't Encrypt</b>. To keep an encrypted backup too, see <a href="#encrypted-backups">Encrypted backups</a>)</li><li>click <b>Back Up Now</b> and wait. The first backup can take a while.</li></ul></li><li>When it's done, <b>Last backup to this computer</b> shows today's date.</li><li>If you use <i>Messages in iCloud</i>, first scroll back in an old conversation on the phone so the full history has downloaded.</li></ol>
<p>The backup goes to <code>%USERPROFILE%\Apple\MobileSync\Backup\&lt;device-id&gt;\</code>. The script finds it by itself.</p>
<h2 id="mac-and-linux">Mac and Linux</h2>
<p>The script itself runs anywhere Python 3.9+ runs. Only the setup and the launcher differ: use <code>export_iphone_messages.sh</code> instead of the <code>.bat</code>.</p>
<pre><code>chmod +x export_iphone_messages.sh     # first time only
./export_iphone_messages.sh</code></pre>
<p>Check Python with <code>python3 --version</code>. If it's missing or older than 3.9, install it from <a href="https://www.python.org/downloads/">python.org</a> (Mac) or your package manager (Linux).</p>
<p><b>Mac.</b> Back up in <b>Finder</b>: connect the iPhone, select it in the sidebar, choose <i>Back up all of the data on your iPhone to this Mac</i>, leave <i>Encrypt local backup</i> off, and click <i>Back Up Now</i>. The script finds the backup in <code>~/Library/Application Support/MobileSync/Backup</code>. macOS hides that folder from Terminal until you allow it: <b>System Settings &gt; Privacy &amp; Security &gt; Full Disk Access</b>, turn on Terminal (or your terminal app), then reopen Terminal. The script tells you if this is the problem.</p>
<p><b>Linux.</b> There's no Apple app, so make the backup with the free <a href="https://libimobiledevice.org/">libimobiledevice</a> tools, for example on Ubuntu or Debian:</p>
<pre><code>sudo apt install libimobiledevice-utils usbmuxd
idevicepair pair                          # tap "Trust" on the phone
idevicebackup2 backup --full ~/iphone-backup
./export_iphone_messages.sh --backup ~/iphone-backup/&lt;device-id&gt;</code></pre>
<p>The first backup must be unencrypted; if the phone has backup encryption turned on, run <code>idevicebackup2 encryption off &lt;password&gt;</code> first. Support for brand-new iOS versions can lag behind Apple's own apps, so if pairing or backup fails, update libimobiledevice.</p>
<p><b>Scheduling.</b> Instead of Task Scheduler, use cron (<code>crontab -e</code>), for example every day at 7 PM: <code>0 19 * * * /path/to/export_iphone_messages.sh</code>. The Mac and Linux launcher never waits for a key press, so <code>--scheduled</code> isn't needed.</p>
<h2 id="running-it">Running it</h2>
<p>Double-click <b><code>export_iphone_messages.bat</code></b>. It finds the newest backup and writes to <code>.\exports\</code> next to the script. When it finishes, open <b><code>exports\index.html</code></b>.</p>
<p>When you double-click it, the window stays open for up to 2 minutes so you can read the summary (press any key to close it sooner). Typed in an open Command Prompt window, it returns straight away. Scheduled runs never wait (see <a href="#running-on-a-schedule-task-scheduler">Running on a schedule</a>).</p>
<p>Each run updates the archive and adds a new small folder. Apple Devices keeps only <b>one</b> backup per device and overwrites it each time, so the archive is the only place that keeps messages that have since been deleted from the phone. <b>Never delete the <code>Archive</code> folder.</b></p>
<h3 id="automatic-cleanup-of-daily-folders">Automatic cleanup of daily folders</h3>
<p>Daily <code>Messages_*</code> folders older than <b>30 days</b> are deleted at the end of each run. Their messages are already in the archive. As safeguards:</p>
<ul><li>the <b>newest 5</b> daily folders are always kept, however old they are</li><li>a folder is only deleted if <b>every message in it is already in the archive</b>; otherwise it's kept and listed in the summary</li><li>only folders named <code>Messages_YYYY-MM-DD_HHMMSS</code> are touched, and their age comes from the date in the name, not file times (which OneDrive changes)</li></ul>
<p>Change the period with <code>--keep-days 60</code>, or turn cleanup off with <code>--keep-days 0</code>.</p>
<p>If the <code>Archive</code> folder is ever lost, the next run rebuilds it from the remaining daily folders. Photos are stored only in the archive, so they can't be recovered this way.</p>
<h3 id="options">Options</h3>
<p>Add these after the file name in the <code>.bat</code> (or <code>.sh</code>), or run <code>py export_iphone_messages.py --help</code>.</p>
<div class="tablewrap"><table><thead><tr><th>Option</th><th>Effect</th></tr></thead><tbody><tr><td><code>--output-root PATH</code></td><td>Where the <code>Archive</code> and <code>Messages_*</code> folders go (the <code>.bat</code> uses <code>.\exports</code>).</td></tr><tr><td><code>--backup PATH</code></td><td>Use a specific backup folder instead of the newest one, for example <code>%USERPROFILE%\Apple\MobileSync\Backup\&lt;device-id&gt;</code>.</td></tr><tr><td><code>--since YYYY-MM-DD</code></td><td>Only read messages on or after this date. The archive keeps everything older, and nothing is marked "no longer on phone" on such a run.</td></tr><tr><td><code>--no-attachments</code></td><td>Don't copy photos, videos or files, which makes it much faster and smaller.</td></tr><tr><td><code>--no-thumbnails</code></td><td>Don't make JPEG thumbnails for HEIC photos.</td></tr><tr><td><code>--no-compare</code></td><td>Skip the what's-new comparison with the previous export.</td></tr><tr><td><code>--keep-days N</code></td><td>Delete daily folders older than N days (default 30; <code>0</code> = keep all).</td></tr><tr><td><code>--categories PATH</code></td><td>Category overrides file. Default: <code>conversation_categories.csv</code> next to the script.</td></tr><tr><td><code>--scheduled</code></td><td>Never wait at the end, even when the window is visible. Use this from Task Scheduler.</td></tr><tr><td><code>--list-backups</code></td><td>List the backups found and exit.</td></tr><tr><td><code>--verify FOLDER</code></td><td>Check a <code>Messages_*</code> folder against its fingerprints and exit (see <a href="#using-exports-as-evidence">Using exports as evidence</a>).</td></tr><tr><td><code>--check-update</code></td><td>Check GitHub for a newer version, list what's new, and ask before running the installer (see <a href="#checking-for-updates">Checking for updates</a>).</td></tr></tbody></table></div>
<h3 id="heic-photo-previews">HEIC photo previews</h3>
<p>iPhones save most photos as HEIC, which Chrome, Edge and Firefox can't show, so the script makes a small JPEG thumbnail of each saved HEIC photo in <code>Archive\thumbs\</code>. The first run can take a few minutes for thousands of photos. Later runs only convert new photos. The thumbnails appear on the attachments page and in the conversations, and clicking one opens the original photo.</p>
<ul><li><b>Windows:</b> nothing to install. The script uses Windows' own photo decoder, the same one the Photos app uses. It needs <b>HEIF Image Extensions</b> and <b>HEVC Video Extensions</b> from the Microsoft Store, which most PCs already have. If they're missing, the run says so.</li><li><b>Mac and Linux:</b> install two free packages once (Python 3.11 or newer): <code>python3 -m pip install pillow pillow-heif</code>.</li></ul>
<p>Without a decoder, the run prints a one-line tip and carries on, and HEIC photos show as a labelled tile. Use <code>--no-thumbnails</code> to skip this step.</p>
<p><b>Windows Smart App Control.</b> On PCs with Smart App Control turned on, Windows blocks the pillow-heif package ("Part of this app has been blocked") because its files aren't digitally signed. You don't need pillow-heif on Windows, so you can ignore that or uninstall it with <code>py -m pip uninstall pillow-heif</code>.</p>
<h3 id="checking-for-updates">Checking for updates</h3>
<p>The app never checks for updates by itself: it only contacts GitHub when you ask. Two ways:</p>
<ul><li>In the archive, <b>Help → Check for updates</b> has a <b>Check for updates</b> button. It downloads the latest script and changelog from GitHub, compares them with your copy, and lists what's new. If there's an update, it shows the install command with a <b>Copy</b> button: paste it into PowerShell (Windows) or Terminal (Mac and Linux) and answer <b>I</b> (install or update). Your exports, shortcuts and daily schedule are kept. A web page can't run programs, so the page shows the command rather than running it.</li><li>In a console window in the program's folder, run <code>export_iphone_messages.bat --check-update</code> (<code>./export_iphone_messages.sh --check-update</code> on Mac and Linux). It does the same check, then asks <b>Update now? [y/N]</b> and runs the installer only if you answer <b>y</b> (on Windows, in a new window).</li></ul>
<p>Nothing about your messages is sent: the check only downloads two files from GitHub.</p>
<h3 id="running-on-a-schedule-task-scheduler">Running on a schedule (Task Scheduler)</h3>
<p><b>With the Task Scheduler window:</b></p>
<ol><li>Open <b>Task Scheduler</b> → <b>Create Basic Task…</b>, give it a name such as <i>iPhone Messages export</i>, and choose <b>Daily</b> and a time.</li><li>Action: <b>Start a program</b>.<ul><li><i>Program/script</i>: the full path to <code>export_iphone_messages.bat</code></li><li><i>Add arguments</i>: <code>--scheduled</code></li><li><i>Start in</i>: the folder that contains the <code>.bat</code></li></ul></li><li>Finish. To test it, right-click the task and choose <b>Run</b>, then check that a new <code>exports\Messages_…</code> folder appeared.</li></ol>
<p><b>Or set it up with PowerShell.</b> Open PowerShell (no admin rights needed), change the first line to the folder that contains <code>export_iphone_messages.bat</code>, and paste the whole block. <code>$env:OneDrive</code> is your OneDrive folder; for a folder elsewhere, write the full path, such as <code>"C:\Tools\export_iphone_messages"</code>.</p>
<pre class="lang-powershell"><code>$folder   = "$env:OneDrive\export_iphone_messages"   # folder containing the .bat
if (-not (Test-Path "$folder\export_iphone_messages.bat")) { throw "export_iphone_messages.bat not found in $folder" }
$action   = New-ScheduledTaskAction -Execute "$folder\export_iphone_messages.bat" `
              -Argument "--scheduled" -WorkingDirectory $folder
$trigger  = New-ScheduledTaskTrigger -Daily -At "9:00 PM"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
              -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName "iPhone Messages export" -Action $action -Trigger $trigger `
              -Settings $settings -Description "Daily export of iPhone Messages from the local backup"</code></pre>
<ul><li><code>-At "9:00 PM"</code>: pick a time when the PC is usually on. <code>-StartWhenAvailable</code> runs a missed export as soon as the PC is next on.</li><li>The task runs as you, while you're signed in, so a console window briefly appears when it runs.</li></ul>
<p>Useful commands afterwards:</p>
<pre class="lang-powershell"><code>Start-ScheduledTask -TaskName "iPhone Messages export"                 # run it now, as a test
Get-ScheduledTaskInfo -TaskName "iPhone Messages export"               # last run time and result (0 = success)
Set-ScheduledTask -TaskName "iPhone Messages export" `
    -Trigger (New-ScheduledTaskTrigger -Daily -At "6:00 AM")           # change the time
Disable-ScheduledTask -TaskName "iPhone Messages export"               # pause it
Enable-ScheduledTask  -TaskName "iPhone Messages export"               # resume it
Unregister-ScheduledTask -TaskName "iPhone Messages export" -Confirm:$false   # remove it</code></pre>
<p>After a test run, check that a new <code>exports\Messages_…</code> folder appeared and that <code>Get-ScheduledTaskInfo</code> shows <code>LastTaskResult : 0</code>.</p>
<p>The script can't make the iPhone back up. Apple Devices has no command for that, so an export only contains what was in the <b>last backup</b>. Keep backups current by connecting the phone regularly, or turn on <b>Show this iPhone when on Wi-Fi</b> in Apple Devices so the phone can sync over Wi-Fi while the app is running. Each export's summary warns when the backup is more than a day old. If nothing changed, the run simply reports no new messages.</p>
<h2 id="encrypted-backups">Encrypted backups</h2>
<p>The script reads only <b>unencrypted</b> backups. An encrypted backup also saves your passwords, Health and HomeKit data, so you may want one for restoring the phone. Before deciding, know this:</p>
<p><b>Apple Devices (and Finder on a Mac) keeps one backup per phone, in one folder.</b> Turning on <i>Encrypt local backup</i> makes the next backup replace the unencrypted one. From then on the export stops with "This backup is encrypted" and nothing new reaches the archive. The archive itself is safe; it just stops growing.</p>
<p>You can have both. Pick one of these:</p>
<p><b>Option 1: iCloud Backup for restoring, a local unencrypted backup for the archive (simplest).</b> Turn on iCloud Backup on the phone (<i>Settings &gt; [your name] &gt; iCloud &gt; iCloud Backup</i>). iCloud backups are encrypted by Apple, and restoring a phone from one brings back what an unencrypted computer backup leaves out. Keep the backup on the computer unencrypted for this tool.</p>
<p><b>Option 2: an occasional encrypted copy, kept somewhere else.</b> For example once a month:</p>
<ol><li>In Apple Devices, tick <b>Encrypt local backup</b>, set a password <b>you won't lose</b> (without it the backup can't be restored), and click <b>Back Up Now</b>.</li><li>When it finishes, close Apple Devices. Copy the phone's whole backup folder, for example <code>%USERPROFILE%\Apple\MobileSync\Backup\00008150-...</code>, to somewhere <b>outside</b> the <code>Backup</code> folder, such as <code>Documents\iPhone encrypted backup 2026-12</code>. Copy, don't move.</li><li>Open Apple Devices again, untick <b>Encrypt local backup</b> (it asks for the password), and click <b>Back Up Now</b>. The regular folder now holds an unencrypted backup again, and the daily export carries on.</li></ol>
<p>To restore the phone from the encrypted copy later, put that folder back into the <code>Backup</code> folder first (rename or move the current one aside), then use <b>Restore Backup</b> in Apple Devices.</p>
<p>Keep encrypted copies out of the <code>Backup</code> folder: the script uses the newest backup it finds there, and stops if that one is encrypted. On a Mac the folder is <code>~/Library/Application Support/MobileSync/Backup</code>; on Linux, <code>idevicebackup2 encryption on|off</code> switches encryption.</p>
<h2 id="using-exports-as-evidence">Using exports as evidence</h2>
<p>Message exports can matter in legal matters such as custody, employment, harassment or contract disputes. The archive's <b>Legal use guide</b> page (<code>Archive\evidence.html</code>, linked from every page) walks through these steps with your own exports, fingerprints and ready-to-paste commands. This tool helps you <b>find and organise</b> messages, and it records fingerprints so you can show later that an export hasn't been changed. It is not legal advice, and it is not a forensic tool. Ask your attorney what they need before relying on it.</p>
<h3 id="what-each-run-records">What each run records</h3>
<p>Every run writes <b><code>integrity.json</code></b> into its <code>Messages_*</code> folder, with:</p>
<ul><li>the date and time of the export, the computer's name, the phone's name, model, iOS version and device ID, and when the backup was made</li><li>a <b>SHA-256 fingerprint</b> of every file in the run folder (<code>messages.csv</code>, the <code>raw/</code> database copies, the what's-new report, the summary)</li><li>fingerprints of the backup files that were read (<code>sms.db</code>, the address book, <code>Manifest.db</code>, <code>Info.plist</code>, <code>Manifest.plist</code>), and whether the <code>raw/</code> copies were identical to them</li><li>fingerprints of the archive photos and files this run's messages refer to (also kept in <code>Archive\attachment_hashes.csv</code>)</li><li>the fingerprint of the script itself, so you can show which version made the export</li></ul>
<p>A fingerprint is a 64-character code calculated from a file's exact contents. Changing even one character of the file gives a completely different code. At the end of each run the script prints the fingerprint of <code>integrity.json</code> itself, and the <a href="#export-history">export history</a> keeps it.</p>
<h3 id="checking-a-folder-later">Checking a folder later</h3>
<pre><code>py export_iphone_messages.py --verify "exports\Messages_2026-12-04_113743"</code></pre>
<p>It recalculates every fingerprint and lists any file that is <b>CHANGED</b> or <b>MISSING</b>:</p>
<pre><code>Checking exports\Messages_2026-12-04_113743
  Fingerprint of integrity.json: 6ff1c964d2313a92...
  At export time, raw/sms.db was identical to the backup file.
  15 file(s) unchanged, 0 changed, 0 missing.
  RESULT: every file matches its recorded fingerprint.</code></pre>
<p>Anyone can also check a single file without this script: in PowerShell, <code>Get-FileHash "raw\sms.db"</code> (SHA-256 is the default), or on a Mac, <code>shasum -a 256 raw/sms.db</code>. Compare the result with the value in <code>integrity.json</code>.</p>
<h3 id="keeping-a-runs-folder">Keeping a run's folder</h3>
<p>Daily folders are deleted after 30 days. To keep one for good, create an empty file named <b><code>KEEP</code></b> inside it: in File Explorer, right-click inside the folder, choose <b>New &gt; Text Document</b>, and name it <code>KEEP</code> (a hidden <code>.txt</code> ending is fine). The cleanup never deletes a folder that has one. You can also copy the whole folder somewhere safe, such as a USB drive. Fingerprints don't depend on where the files are.</p>
<h3 id="making-it-stronger">Making it stronger</h3>
<p>A fingerprint proves the files haven't changed <b>since it was recorded</b>. It doesn't prove when it was recorded, because whoever controls the computer could redo the export. To pin down the date, send the run's fingerprint (the last lines of the output, or the <code>integrity_sha256</code> column in <code>Archive\history.csv</code>) to someone else right away, for example by email to your attorney or to yourself at a different provider. Their copy is independent proof that those exact files existed by then.</p>
<h3 id="what-it-cant-show">What it can't show</h3>
<ul><li>Messages deleted from the phone before a backup was made were never exported. The archive only keeps what it has seen.</li><li>An unsent message keeps no text, and edit history is only what the phone kept.</li><li>Photos that live only in iCloud aren't in the backup. They're listed by name only.</li><li>The HTML pages and CSV files are readable copies made from the database. The strongest record is the <code>raw\sms.db</code> copy, together with its fingerprint and the fact that it matched the backup.</li><li>A court or the other side may still ask for a forensic extraction made directly from the phone.</li></ul>
<h2 id="people-vs-automated-1">People vs. automated</h2>
<p>Conversations are sorted automatically:</p>
<ul><li><b>Automated:</b> short codes (for example <code>55555</code>), sender IDs with letters, toll-free numbers (800, 833, 844, 855, 866, 877, 888), carrier or system numbers (including any number of 12 or more digits without a <code>+</code> country code, even if it's saved as a contact), and unknown email senders you never replied to.</li><li><b>People:</b> everything else, including all group chats.</li></ul>
<p>To move a conversation, copy <code>conversation_categories.example.csv</code> to <code>conversation_categories.csv</code> and add rows:</p>
<pre><code>match,category
Example Plumbing Co,automated
+18005551234,automated
55555,people</code></pre>
<p><code>match</code> can be the conversation name or any phone number or email in it, in any format. Your <code>conversation_categories.csv</code> is ignored by git because it contains real names and numbers.</p>
<h2 id="troubleshooting-the-pc-doesnt-see-the-iphone">Troubleshooting: the PC doesn't see the iPhone</h2>
<p>Symptom: you plug in the phone, it charges, but Apple Devices still shows <i>Connect a Device</i> and the phone never asks <i>Trust This Computer?</i></p>
<h3 id="1-the-cable-charging-only-vs-data-cables">1. The cable: charging-only vs. data cables</h3>
<p>Many USB cables, especially cheap ones and the ones bundled with chargers, power banks, earbuds and gadgets, only carry <b>power</b>. They have no data wires, so the phone charges but the PC never sees it. This is the most common cause.</p>
<ul><li><b>Apple's own cables carry data.</b> The USB-C cable that comes with USB-C iPhones (iPhone 15 and later) supports charging <b>and</b> data at USB 2 speed, which is plenty for backups (<a href="https://support.apple.com/105099">Apple: Charge and connect with the USB-C connector on your iPhone</a>). Apple's Lightning cables for older iPhones also carry data. An Apple cable that doesn't work is usually damaged; try another one.</li><li><b>Third-party cables vary.</b> Hints that a cable carries data:<ul><li>it's labelled with a data speed (<i>480 Mbps</i>, <i>5/10/20/40 Gbps</i>, <i>USB 3</i>, <i>SuperSpeed</i>) or a Thunderbolt logo; a wattage alone (<i>60W</i>, <i>100W</i>) says nothing about data</li><li>its USB-A end has a <b>blue</b> tongue or extra contacts (USB 3), which always carry data</li><li>it's thick and well made rather than very thin</li></ul></li><li><b>The quickest test:</b> unlock the phone and plug it in. If <i>Trust This Computer?</i> appears, the cable carries data.</li><li><b>A USB cable tester</b> (about $15, LED boards that show which wires are connected) can sort a drawer of cables: if the <b>D+ / D−</b> pins (A6/A7 on USB-C boards) light up, the cable carries data.</li></ul>
<h3 id="2-the-port">2. The port</h3>
<ul><li>Plug <b>directly into the PC</b>. Avoid hubs, docks, monitor ports, keyboard ports and front-panel ports. A port on the back of a desktop is most reliable.</li><li>Try a different port. USB 3 ports (often blue, or marked <i>SS</i>) work fine; USB 2 ports do too.</li></ul>
<h3 id="3-the-phone">3. The phone</h3>
<ul><li><b>Unlock it</b> before plugging in, and keep it unlocked until <i>Trust This Computer?</i> appears. A locked iPhone may refuse data connections.</li><li>If you tapped <b>Don't Trust</b> by mistake: on the iPhone, <b>Settings → General → Transfer or Reset iPhone → Reset → Reset Location &amp; Privacy</b>, then plug in again.</li></ul>
<h3 id="4-windows-and-the-apple-devices-app">4. Windows and the Apple Devices app</h3>
<ul><li><b>Restart the PC</b> after installing Apple Devices. Its background service and USB driver sometimes don't start until a reboot.</li><li>Open <b>Device Manager</b> (right-click Start) with the phone plugged in:<ul><li><i>Apple iPhone</i> under <b>Portable Devices</b>, or <i>Apple Mobile Device USB Driver</i> under <b>Universal Serial Bus devices</b>: Windows sees the phone. Restart Apple Devices.</li><li>The same with a <b>yellow warning icon</b>: the driver didn't install. Uninstall and reinstall Apple Devices from the Microsoft Store, then restart.</li><li><b>Nothing appears at all</b>, even under <i>Other devices</i>: almost always the cable or the port.</li></ul></li><li>Update Windows (<b>Settings → Windows Update</b>) and Apple Devices (<b>Microsoft Store → Library → Get updates</b>).</li></ul>
<h3 id="backing-up-over-wi-fi">Backing up over Wi-Fi</h3>
<p>After one successful cable connection, you can tick <b>Show this iPhone when on Wi-Fi</b> in Apple Devices. The phone can then sync when it's on the same network as the PC and Apple Devices is open. This is handy for scheduled exports.</p>
<h2 id="good-to-know">Good to know</h2>
<ul><li><b>Encrypted backups aren't supported.</b> Turn encryption off in Apple Devices and back up again. To keep an encrypted backup as well, see <a href="#encrypted-backups">Encrypted backups</a>.</li><li><b>"Not in backup" attachments:</b> with Messages in iCloud, older photos may live only in iCloud. The transcript lists them by name. iCloud for Windows can download the photo library separately.</li><li><b>Empty placeholder rows:</b> some databases contain blocks of rows with no date, text or attachment, usually left over from moving between phones. They're skipped and counted in the summary.</li><li><b>Phone number spellings:</b> <code>8325550123</code>, <code>18325550123</code> and <code>+18325550123</code> are treated as the same number, so their threads merge into one conversation, as on the phone.</li><li><b>Disk space:</b> photos are stored once in the archive. Each daily folder holds a copy of the messages database (<code>raw/</code>), so old daily folders are cleaned up after 30 days (see above).</li><li><b>Privacy:</b> the app reads your backup and writes the archive on your own computer, and sends nothing anywhere. The only time it goes online is when you ask it to <a href="#checking-for-updates">check for updates</a>. Exports contain your private messages: keep them out of this repository (<code>exports/</code> is git-ignored) and be careful where they sync.</li></ul>
<h2 id="getting-help-and-feedback">Getting help and feedback</h2>
<ul><li><b>Questions or setup help:</b> ask in <a href="https://github.com/leducjjr/export-iphone-messages/discussions">Discussions</a>.</li><li><b>Something broken:</b> open a <a href="https://github.com/leducjjr/export-iphone-messages/issues/new/choose">bug report</a>.</li><li><b>Ideas:</b> open a <a href="https://github.com/leducjjr/export-iphone-messages/issues/new/choose">feature idea</a>.</li><li><b>Security problems:</b> report them <a href="https://github.com/leducjjr/export-iphone-messages/security/advisories/new">privately</a> (see SECURITY.md).</li></ul>
<p><b>Everything posted on GitHub is public.</b> Your exports hold your private messages and other people's names and phone numbers, so never post screenshots of your own archive or attach exported files. The text from the export window, with names and numbers replaced by <code>XXX</code>, is usually all that's needed. More in CONTRIBUTING.md.</p>
<h2 id="license">License</h2>
<p><a href="https://github.com/leducjjr/export-iphone-messages/blob/main/LICENSE">MIT</a>: free to use, copy, change and share, including commercially, as long as the copyright and license notice stay with it. The software comes <b>without any warranty</b>: check important exports yourself, and see <a href="#using-exports-as-evidence">Using exports as evidence</a> for what it can and can't show.</p>
<h2 id="acknowledgements">Acknowledgements</h2>
<ul><li><a href="https://github.com/chcbz">chcbz</a> pointed out that "one row per message" can mislead anyone who counts lines in <code>messages.csv</code>, since a message with line breaks spans several lines (<a href="https://github.com/leducjjr/export-iphone-messages/discussions/1">discussion</a>).</li><li><a href="https://github.com/ReagentX/imessage-exporter">imessage-exporter</a> by ReagentX documents how iOS stores edit history in <code>message_summary_info</code>. This project's edited-messages feature is based on that format description (no code was copied).</li></ul>
"""
# </help-html>


# ---- Updates: only when the user asks (Check for updates in the archive, or --check-update). Never automatic.
UPDATE_RAW = os.environ.get("EXPORT_IPHONE_UPDATE_RAW", "https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main")
UPDATE_SITE = "https://exportiphonemessages.org/"
INSTALL_WINDOWS = "irm https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.ps1 | iex"
INSTALL_UNIX = "curl -fsSL https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.sh | sh"


def changelog_items(text):
    """The bold titles of the changelog's items ("Help, inside the archive."), newest first."""
    return list(dict.fromkeys(re.findall(r"^- \*\*(.+?)\*\*", text, re.M)))


def same_program_file(a, b):
    """Whether two copies of a file are the same, whichever line endings they were saved with."""
    return a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def program_fingerprint():
    """SHA-256 of this script with Windows line endings evened out (the archive's Check for updates compares it)."""
    try:
        return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return ""


def check_for_update():
    """Compare this copy with the latest on GitHub. Raises OSError (or ValueError) if GitHub can't be reached."""
    remote = {}
    for f in ("export_iphone_messages.py", "CHANGELOG.md"):
        with urllib.request.urlopen(f"{UPDATE_RAW}/{f}", timeout=30) as r:
            remote[f] = r.read(16 * 1024 * 1024)
    m = re.search(rb'^HELP_VERSION = "([^"]*)"', remote["export_iphone_messages.py"], re.M)
    latest = m.group(1).decode("ascii", "replace") if m else ""
    changed = not same_program_file(Path(__file__).read_bytes(), remote["export_iphone_messages.py"])
    news = [i for i in changelog_items(remote["CHANGELOG.md"].decode("utf-8", "replace")) if i not in KNOWN_CHANGES]
    return {"this_version": HELP_VERSION, "latest_version": latest, "update": changed, "news": news}


def update_command():
    """The installer, as the user would run it (tests replace it with EXPORT_IPHONE_UPDATE_COMMAND)."""
    test = os.environ.get("EXPORT_IPHONE_UPDATE_COMMAND")
    if test:
        return test
    if sys.platform == "win32":
        return ["powershell", "-NoExit", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", INSTALL_WINDOWS]
    return ["sh", "-c", INSTALL_UNIX]


def check_update_cli():
    """--check-update: say whether a newer version is on GitHub, list what's new, and offer to run the installer."""
    print("Checking GitHub for a newer version (only because you asked)...")
    try:
        u = check_for_update()
    except (OSError, ValueError) as e:
        print(f"Couldn't check for updates: {e}")
        return 1
    if not u["update"]:
        print(f"You have the latest version{' (' + u['this_version'] + ')' if u['this_version'] else ''}.")
        return 0
    newer = u["latest_version"] and u["latest_version"] != u["this_version"]
    print(f"An update is available: {'version ' + u['latest_version'] if newer else 'newer changes'}"
          f"{' (you have ' + u['this_version'] + ')' if u['this_version'] else ''}.")
    if u["news"]:
        print("What's new:")
        for item in u["news"][:15]:
            print("  - " + item.rstrip("."))
    print(f"All changes: {UPDATE_SITE}changes.html")
    if not sys.stdin or not sys.stdin.isatty():
        print("To update, run the install command again:\n  "
              + (INSTALL_WINDOWS if sys.platform == "win32" else INSTALL_UNIX))
        return 0
    if input("Update now? Your exports are kept. [y/N] ").strip().lower().startswith("y"):
        cmd = update_command()
        if sys.platform == "win32" and isinstance(cmd, list):
            subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
            print("The installer opened in a new window. Answer its questions there (I updates).")
        else:
            return subprocess.call(cmd, shell=isinstance(cmd, str))
    return 0


UPDATES_JS = r"""
(function () {
  var RAW = document.body.dataset.raw, MINE = document.body.dataset.fp, THIS = document.body.dataset.version;
  var KNOWN = JSON.parse(document.getElementById('known').textContent);
  function items(text) { var out = [], re = /^- \*\*(.+?)\*\*/gm, m; while ((m = re.exec(text))) if (out.indexOf(m[1]) < 0) out.push(m[1]); return out; }
  function sha(text) {
    if (!(window.crypto && crypto.subtle && window.TextEncoder)) return Promise.resolve('');
    return crypto.subtle.digest('SHA-256', new TextEncoder().encode(text.replace(/\r\n/g, '\n'))).then(function (b) {
      return Array.prototype.map.call(new Uint8Array(b), function (x) { return ('0' + x.toString(16)).slice(-2); }).join('');
    }, function () { return ''; });
  }
  var btn = document.getElementById('updCheck'), out = document.getElementById('updResult'), status = document.getElementById('updStatus');
  btn.addEventListener('click', function () {
    btn.disabled = true; status.textContent = 'Checking GitHub…'; out.hidden = true;
    Promise.all([RAW + '/export_iphone_messages.py', RAW + '/CHANGELOG.md'].map(function (u) {
      return fetch(u, { cache: 'no-store' }).then(function (r) { if (!r.ok) throw new Error('GitHub answered ' + r.status); return r.text(); });
    })).then(function (t) {
      var latest = (t[0].match(/^HELP_VERSION = "([^"]*)"/m) || [])[1] || '';
      var news = items(t[1]).filter(function (i) { return KNOWN.indexOf(i) < 0; });
      return sha(t[0]).then(function (theirs) {
        var update = theirs ? theirs !== MINE : (latest !== THIS || news.length > 0);
        status.textContent = '';
        document.getElementById('updLatest').hidden = update;
        document.getElementById('updNew').hidden = !update;
        if (update) {
          document.getElementById('updWhat').textContent = latest && latest !== THIS ? 'Version ' + latest + ' is available' : 'Newer changes are available';
          var ul = document.getElementById('updNews'); ul.textContent = '';
          news.slice(0, 15).forEach(function (i) { var li = document.createElement('li'); li.textContent = i.replace(/\.$/, ''); ul.appendChild(li); });
          ul.hidden = !news.length;
        }
        out.hidden = false;
      });
    }).catch(function (e) {
      status.textContent = "Couldn't check for updates (" + ((e && e.message) || 'no connection') + '). Check the internet connection and try again.';
    }).then(function () { btn.disabled = false; });
  });
  document.querySelectorAll('.copycmd').forEach(function (b) {
    b.addEventListener('click', function () {
      var code = document.getElementById(b.dataset.copy), text = code.textContent;
      var done = function (msg) { b.textContent = msg; setTimeout(function () { b.textContent = 'Copy'; }, 2500); };
      var selectIt = function () { var r = document.createRange(); r.selectNodeContents(code); var s = getSelection(); s.removeAllRanges(); s.addRange(r); };
      var old = function () { selectIt(); var ok = false; try { ok = document.execCommand('copy'); } catch (e) {} done(ok ? 'Copied' : 'Press Ctrl+C'); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(function () { done('Copied'); }, old); else old();
    });
  });
})();
"""


def updates_page():
    """updates.html: Check for updates, only when clicked (fetches the latest script and changelog from GitHub)."""
    E = html.escape
    ver = HELP_VERSION or "unknown"
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>Check for updates</title><style>{CSS}
code.cmd{{display:block;background:#fff;border:1px solid #d6dbe2;border-radius:8px;padding:8px 10px;font-size:13px;
  overflow-wrap:anywhere;margin:4px 0 2px}}
.copycmd{{font-size:13px;padding:2px 10px;border-radius:999px;border:1px solid #c9cfd8;background:#f5f7fa;cursor:pointer}}
.box{{background:#fff;border:1px solid #d6dbe2;border-radius:10px;padding:12px 16px;max-width:46rem;margin:12px 0}}
#updCheck{{font-size:15px;padding:8px 16px;border-radius:999px;border:0;background:#0a7cff;color:#fff;cursor:pointer}}
#updCheck:disabled{{opacity:.6}}</style></head>
<body class='side' data-raw='{E(UPDATE_RAW)}' data-fp='{program_fingerprint()}' data-version='{E(HELP_VERSION)}'>{sidebar()}
<h1>Check for updates</h1>
<p>This archive was made by version <b>{E(ver)}</b> of the export script. The app never checks for updates by itself:
it only contacts GitHub when you click the button below, and then it downloads the latest script and changelog to
compare them with your copy. Nothing about your messages is sent.</p>
<p><button type='button' id='updCheck'>Check for updates</button> <span id='updStatus' class='small'></span></p>
<div id='updResult' hidden>
  <div id='updLatest' class='box'><b>You have the latest version.</b></div>
  <div id='updNew' class='box' hidden>
    <b id='updWhat'></b>
    <ul id='updNews'></ul>
    <p><a href='{UPDATE_SITE}changes.html'>See every change</a></p>
    <p><b>To update</b>, run the install command again. It updates the script and keeps your exports, shortcuts
    and daily schedule. Its first question is "Install or update (I), or uninstall (U)?": press Enter for I.</p>
    <p><b>Windows</b>: open PowerShell (Start menu, type PowerShell), paste this and press Enter.
    <button type='button' class='copycmd' data-copy='cmdWin'>Copy</button></p>
    <code class='cmd' id='cmdWin'>{E(INSTALL_WINDOWS)}</code>
    <p><b>Mac or Linux</b>: open Terminal, paste this and press Enter.
    <button type='button' class='copycmd' data-copy='cmdUnix'>Copy</button></p>
    <code class='cmd' id='cmdUnix'>{E(INSTALL_UNIX)}</code>
    <p class='small'>Or, in a console window in the program's folder, run <code>export_iphone_messages.bat --check-update</code>
    (<code>./export_iphone_messages.sh --check-update</code> on Mac and Linux): it checks, then asks before running the installer.</p>
  </div>
</div>
<p class='small'>The comparison uses the copy of the script that made this archive, at its last export. If you've
updated since, run an export to refresh this page.</p>
<script type='application/json' id='known'>{json.dumps(KNOWN_CHANGES).replace("</", "<\\/")}</script>
<script>{UPDATES_JS}</script>
</body></html>"""


def help_page():
    """help.html: the README's user-facing text with a search box (works offline). Text and version are kept in
    step with README.md by tests/make_site_pages.py."""
    toc = "".join(f"<a href='#{a}'>{t}</a> " for a, t in re.findall(r'<h2 id="([^"]+)">(.*?)</h2>', HELP_HTML))
    ver = f", version {HELP_VERSION}" if HELP_VERSION else ""
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>Help</title><style>{CSS}
{HELP_SEARCH_CSS}
#helpBody{{max-width:52rem}} #helpBody h2{{margin-top:34px;padding-top:10px;border-top:1px solid #e3e6ea}}
#helpBody h3{{margin-top:22px}} #helpBody li{{margin:4px 0}}
#helpBody code{{background:#eef;padding:1px 4px;border-radius:4px;font-size:13px}}
#helpBody pre{{background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:10px 12px;overflow-x:auto}}
#helpBody pre code{{background:none;padding:0}}
#helpBody .tablewrap{{overflow-x:auto}} #helpBody table{{max-width:100%}}
.helptoc{{display:flex;flex-wrap:wrap;gap:4px 16px;margin:6px 0 10px;max-width:52rem}}
.note{{color:#666;font-size:13px}}</style></head>
<body class='side'>{sidebar()}
<h1>Help</h1>
<p class='note'>How this archive works, in short: the same text as the Guide on
<a href='https://exportiphonemessages.org/guide.html'>exportiphonemessages.org</a>{ver}. For the patterns you can
type on the Search page, see <a href='search_help.html'>Search help</a>.</p>
<input id='helpSearch' type='search' autocomplete='off' spellcheck='false'
  placeholder='Search Help, for example: messages deleted from my phone' aria-label='Search Help'>
<div id='helpResults' class='helpresults' hidden aria-live='polite'></div>
<nav class='helptoc' aria-label='Help topics'>{toc}</nav>
<div id='helpBody'>
{HELP_HTML}
</div>
<script>{HELP_SEARCH_JS}</script>
</body></html>"""


def search_help_page():
    """search_help.html: how matching works, wildcards, and regular expressions with Try it links."""
    E = html.escape

    def tryit(q, mode="re"):
        return f"search.html?mode={mode}&amp;cat=&amp;q={E(urllib.parse.quote(q))}"
    words = [("cat", "the word cat, but not location or cater"), ("cat*", "cat, cats, catering, catch"),
             ("gr?y", "gray or grey (? is exactly one letter)"), ('"pick up"', "the exact phrase pick up"),
             ("cat vet", "messages with both words, anywhere in the message")]
    w_rows = "".join(f"<tr><td><code>{E(q)}</code></td><td>{E(d)}</td><td><a href='{tryit(q, 'word')}'>Try it</a></td></tr>"
                     for q, d in words)
    blocks = [(".", "any one character"), (r"\d", "a digit 0–9"), (r"\w", "a letter, digit or _"),
              (r"\s", "a space, tab or line break"), (r"\b", "the edge of a word"),
              ("[abc]", "one of a, b or c"), ("[^abc]", "any character except a, b or c"), ("[0-9]", "a range of characters"),
              ("*", "the thing before it, any number of times (even none)"), ("+", "the thing before it, once or more"),
              ("?", "the thing before it is optional"), ("{3}", "exactly 3 times"), ("{2,4}", "2 to 4 times"),
              ("^", "the start of the message"), ("$", "the end of the message"), ("a|b", "a or b"),
              ("( )", "groups things, e.g. (cat|dog)s"),
              ("\\", "makes a special character ordinary: \\. \\? \\$ \\( \\) \\[ \\+ \\*")]
    b_rows = "".join(f"<tr><td><code>{E(k)}</code></td><td>{E(v)}</td></tr>" for k, v in blocks)
    x_rows = "".join(f"<tr><td><code>{E(r)}</code></td><td>{E(d)}</td><td class='small'>{E(e)}</td>"
                     f"<td><a href='{tryit(r)}'>Try it</a></td></tr>" for r, d, e in SEARCH_HELP_EXAMPLES)
    return f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>Search help</title><style>{CSS}
code{{background:#eef;padding:1px 4px;border-radius:4px;font-size:13px}}h2{{margin-top:26px}}</style></head>
<body class='side'>{sidebar()}
<h1>Search help &amp; pattern examples</h1>
<p>The <a href='search.html'>Search</a> page has three ways to match what you type. Pick one in the box under the
search field. Searches are never case-sensitive, and the earlier text of edited messages is searched too.
<b>Try it</b> runs the example on your own messages.</p>

<h2>Whole words (the usual choice)</h2>
<p>Each word must appear as a whole word somewhere in the message, in any order. Two wildcards help:
<code>*</code> stands for any number of letters and <code>?</code> for exactly one. Put words in
&ldquo;quotes&rdquo; to find them next to each other.</p>
<table class='sortable'><thead><tr><th>Type</th><th>Finds</th><th></th></tr></thead><tbody>{w_rows}</tbody></table>

<h2>Anywhere in a word</h2>
<p>Like whole words, but also matches inside longer words: <code>cat</code> finds location, cater and
communication. Handy for word stems and partial numbers, e.g. <code>0123</code> finds any number ending in 0123.</p>

<h2>Regular expressions (patterns)</h2>
<p>A regular expression is a small pattern language for text: phone numbers, amounts, dates, &ldquo;this or
that&rdquo;, &ldquo;starts with&rdquo;. The whole search box is one pattern, and spaces count as spaces. If the
pattern has a mistake, the page says so instead of showing results.</p>

<h2>Building blocks</h2>
<table class='sortable'><thead><tr><th>Write</th><th>Means</th></tr></thead><tbody>{b_rows}</tbody></table>

<h2>Examples</h2>
<div class='filterbar'><input id='flt' placeholder='Filter examples, e.g. phone, date, email&hellip;'></div>
<table class='sortable'><thead><tr><th>Pattern</th><th>Finds</th><th>For example</th><th></th></tr></thead>
<tbody>{x_rows}</tbody></table>

<h2>Tips</h2>
<ul>
<li>Start simple and add one piece at a time; the match count updates as you type.</li>
<li>To find a character that has a special meaning, such as <code>.</code> <code>?</code> <code>$</code>
<code>(</code>, put a backslash before it: <code>\\$5</code> finds &ldquo;$5&rdquo;.</li>
<li><code>.</code> also matches line breaks, so <code>meet.*tomorrow</code> works across lines of the same message.</li>
<li><code>^</code> and <code>$</code> mean the start and end of the whole message.</li>
<li>Combine a pattern with the other filters (conversation, dates, sent or received) to narrow it down.</li>
<li>Search uses JavaScript regular expressions. The full reference is on
<a href='https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide/Regular_expressions/Cheatsheet'
target='_blank' rel='noopener noreferrer'>MDN&rsquo;s regular expression cheat sheet</a>.</li>
</ul>
<script>{SORT_FILTER_JS}</script></body></html>"""


TIMELINE_MIN = 150          # conversations with fewer messages (or a single month) get no timeline panel
TIMELINE_JS = r"""
(function(){
  var days = [].slice.call(document.querySelectorAll('.day[id^="d"]')), links = {}, cur = null;
  document.querySelectorAll('aside.tl a[data-m]').forEach(function(a){ links[a.dataset.m] = a; });
  function mark(m){
    var a = links[m]; if (!a || a === cur) return;
    if (cur) cur.classList.remove('cur');
    cur = a; a.classList.add('cur');
    var d = a.closest('details'); if (d && !d.open) d.open = true;
    a.scrollIntoView({block: 'nearest'});
  }
  function update(){                                 // the month of the last day heading above the middle of the screen
    var y = innerHeight * 0.35, lo = 0, hi = days.length - 1, best = 0;
    while (lo <= hi) { var mid = (lo + hi) >> 1;
      if (days[mid].getBoundingClientRect().top <= y) { best = mid; lo = mid + 1; } else hi = mid - 1; }
    if (innerHeight + scrollY >= document.documentElement.scrollHeight - 4) best = days.length - 1;   // at the bottom
    if (days.length) mark(days[best].id.substr(1, 7));
  }
  var t = null; addEventListener('scroll', function(){ if (!t) t = setTimeout(function(){ t = null; update(); }, 80); });
  document.getElementById('tljump').addEventListener('change', function(){
    var v = this.value, ids = days.map(function(d){ return d.id.substr(1); });
    if (!v) return;
    var hit = ids.filter(function(x){ return x >= v; })[0] || ids[ids.length - 1];
    var el = document.getElementById('d' + hit); if (el) el.scrollIntoView();
    document.getElementById('tlnote').textContent = hit === v ? '' : 'No messages that day; showing ' + hit + '.';
  });
  update();
})();"""


def day_label(day):
    """'2024-02-10' -> 'Sat 2024-02-10' (English weekday, so pages read the same on every PC)."""
    try:
        return "%s %s" % (("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[dt.date.fromisoformat(day).weekday()], day)
    except (ValueError, TypeError):
        return day


def timeline_panel(msgs):
    """Right-hand date panel for a long conversation: years and months (with counts) to jump to."""
    E = html.escape
    months, first_day = {}, {}
    for m in msgs:
        day = (m.get("date_local") or "")[:10]
        if len(day) < 10:
            continue
        ym = day[:7]
        months[ym] = months.get(ym, 0) + 1
        first_day.setdefault(ym, day)
    if len(msgs) < TIMELINE_MIN or len(months) < 2:
        return ""
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    years = {}
    for ym in sorted(months):
        years.setdefault(ym[:4], []).append(ym)
    last_year = max(years)
    out = ["<aside class='tl' aria-label='Jump to a date'><div class='tlh'><a href='#' class='tlb'>&uarr; Oldest</a>"
           "<a href='#end' class='tlb'>Newest &darr;</a></div>",
           f"<label class='small'>Go to a day<input type='date' id='tljump' min='{min(first_day.values())}' "
           f"max='{(msgs[-1].get('date_local') or '')[:10]}'></label><div id='tlnote' class='small'></div>"]
    for y, yms in years.items():
        total = sum(months[ym] for ym in yms)
        out.append(f"<details{' open' if y == last_year else ''}><summary>{y} <span>{total:,}</span></summary>")
        out.extend(f"<a href='#d{E(first_day[ym])}' data-m='{ym}'>{names[int(ym[5:7]) - 1]} "
                   f"<span>{months[ym]:,}</span></a>" for ym in yms)
        out.append("</details>")
    out.append(f"</aside><script>{TIMELINE_JS}</script>")
    return "".join(out)


def render_site(site, recs, conv_rows, convs, new_guids, banner, b, stamp):
    """Write index.html, search.html, search_data.js and conversations/*.html into `site`."""
    E = html.escape
    conv_dir = site / "conversations"
    conv_dir.mkdir(parents=True, exist_ok=True)     # pages are overwritten in place; the folder is never removed
    old_pages = {p.name.lower(): p for p in conv_dir.glob("*.html")}
    written, problems = set(), []

    nav_conv = sidebar("../")
    for c in conv_rows:
        msgs = convs[c["conversation"]]
        gone_n = c["not_on_phone"]
        parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{E(c['conversation'])}</title>"
                 f"<style>{CSS}</style></head><body class='side'>{nav_conv}"
                 f"<h1>{E(pretty_number(c['conversation']))}</h1><p class='meta'>{c['messages']:,} messages, "
                 f"{E(c['first_message'])} to {E(c['last_message'])}"
                 f"{f' &middot; {gone_n:,} no longer on the phone' if gone_n else ''}"
                 f"{' &middot; automated (' + E(c['category_reason']) + ')' if c['category'] == 'automated' else ''}</p>"]
        if c["_members"]:
            rows = "".join(f"<tr><td>{E(n) if nums else '(not in contacts)'}</td>"
                           f"<td>{E(nums or pretty_number(n))}</td></tr>" for n, nums in c["_members"])
            parts.append(f"<table class='mem'><tr><th>{'Members' if len(c['_members']) > 1 else 'Contact'}</th>"
                         f"<th>Number / email</th></tr>{rows}</table>")
        multi_num = len(c["_members"]) == 1 and "," in c["_members"][0][1]
        last_peer = last_day = None
        for m in msgs:
            anchor = anchor_of(m)
            new_tag = " &middot; <span class='newtag'>NEW</span>" if m.get("guid") in new_guids else ""
            gone = m.get("on_phone") == "no"
            gone_tag = (f" &middot; <span class='gonetag'>no longer on phone (last seen "
                        f"{E((m.get('last_seen_export') or '')[:10])})</span>") if gone else ""
            day = (m["date_local"] or "")[:10]
            if day != last_day:
                parts.append(f"<div class='day' id='d{E(day)}'></div>"      # jump target; the label below sticks
                             f"<div class='dh'>{E(day_label(day))}</div>")
                last_day = day
            if m.get("event"):
                parts.append(f"<div class='ev' id='{anchor}'>{E(m['event'])} &middot; "
                             f"{E(m['date_local'][11:16])}{new_tag}{gone_tag}</div>")
                continue
            body = E(m["text"] or "")
            for a in m.get("_atts") or []:
                if a.get("path"):
                    href = "../" + a["path"]
                    ext = os.path.splitext(a["path"])[1].lower()
                    if a.get("thumb"):
                        body += (f"<a href='{E(href)}' title='Open the original photo'>"
                                 f"<img src='{E('../' + a['thumb'])}' loading='lazy'></a>")
                    elif ext in INLINE_IMAGE_EXT:
                        body += f"<a href='{E(href)}'><img src='{E(href)}' loading='lazy'></a>"
                    elif ext in INLINE_VIDEO_EXT:
                        body += f"<video controls preload='none' src='{E(href)}'></video>"
                    elif ext in INLINE_AUDIO_EXT:
                        body += f"<audio controls preload='none' src='{E(href)}'></audio>"
                    else:
                        body += f"<div>\U0001F4CE <a href='{E(href)}'>{E(a['name'])}</a></div>"
                else:
                    body += f"<div>\U0001F4CE {E(a['name'])} (not in backup)</div>"
            flags = [x for x in ("edited" if m.get("edited") else "", "unsent" if m.get("unsent") else "",
                                 "recently deleted" if m.get("recently_deleted") else "", m.get("effect")) if x]
            peer = m.get("contact_number") or ""
            peer_txt = pretty_number(peer)
            if multi_num and peer and peer != last_peer:
                if last_peer is not None:
                    parts.append(f"<div class='switch'><span>Number changed: {E(pretty_number(last_peer))} "
                                 f"&rarr; <b>{E(peer_txt)}</b></span></div>")
                last_peer = peer
            if m["direction"] == "sent":
                who = f"to {E(peer_txt)} &middot; " if multi_num and peer_txt else ""
            elif multi_num and peer_txt:
                who = f"{E(m['sender'])} &middot; {E(peer_txt)} &middot; "
            else:
                sh = m.get("sender_handle") or ""
                num = pretty_number(sh) if sh != m["sender"] else ""
                if num and len(c["_members"]) > 1:
                    who = f"{E(m['sender'])} ({E(num)}) &middot; "
                else:
                    who = f"<span title='{E(num)}'>{E(pretty_number(m['sender']))}</span> &middot; "
            reply = f"<div class='rp'>↩ {E(m['reply_to'])}</div>" if m.get("reply_to") else ""
            rx = f"<div class='rx'>{E(m['reactions'])}</div>" if m.get("reactions") else ""
            if m.get("_edits"):
                n_ed = len(m["_edits"]) - 1
                rx = (f"<details class='eh'><summary>Edited {n_ed} time{'s' if n_ed != 1 else ''}: show earlier "
                      f"text</summary><ol>" + "".join(
                          f"<li><span class='dt'>{E(d)}</span> {E(x) or '<i>(empty)</i>'}"
                          f"{' <b>(original)</b>' if i == 0 else ''}</li>" for i, (d, x) in enumerate(m["_edits"][:-1]))
                      + "</ol></details>") + rx
            parts.append(f"<div class='m {m['direction']} {E(m.get('service') or '')}{' gone' if gone else ''}' "
                         f"id='{anchor}'>{reply}<div class='b'>{body}</div>{rx}"
                         f"<div class='meta'>{who}{E(m['date_local'][11:16])} &middot; {E(m.get('service') or '')}"
                         f"{' &middot; ' + E(', '.join(flags)) if flags else ''}{new_tag}{gone_tag}</div></div>")
        tl = timeline_panel(msgs)
        if tl:
            parts[0] = parts[0].replace("<body class='side'>", "<body class='side tlon'>", 1)
            parts.append(tl)
        parts.append("<div id='end'></div></body></html>")
        page = site / c["file"]
        try:
            write_file(page, "".join(parts))
        except OSError as e:
            problems.append(f"Could not update {c['file']}: {e}")
        written.add(page.name.lower())

    for name, pth in old_pages.items():             # conversations that no longer exist (e.g. renamed)
        if name not in written and not remove_file(pth):
            problems.append(f"Could not remove old page {pth.name} (will retry next run)")

    # search data + page
    conv_index = {c["conversation"]: i for i, c in enumerate(conv_rows)}
    search_convs = [[pretty_number(c["conversation"]), c["file"], c["category"]] for c in conv_rows]
    search_msgs = []
    for r in recs:
        text = r["text"] or ""
        att_names = " ".join(a["name"] for a in r.get("_atts") or [])
        if att_names:
            text = (text + " \U0001F4CE " + att_names).strip()
        if not text:
            continue
        previews = []                    # [href, image or "", kind: i=image v=video f=file c=only in iCloud, name]
        for a in r.get("_atts") or []:
            if not a.get("path"):
                previews.append(["", "", "c", a.get("name") or ""])
                continue
            ext = os.path.splitext(a["path"])[1].lower()
            if a.get("thumb"):
                previews.append([a["path"], a["thumb"], "i"])
            elif ext in INLINE_IMAGE_EXT or ext == ".pluginpayloadattachment":
                previews.append([a["path"], a["path"], "i"])
            else:
                previews.append([a["path"], "", "v" if ext in INLINE_VIDEO_EXT else "f"])
        earlier = [list(e) for e in (r.get("_edits") or [])[:-1]]
        search_msgs.append([conv_index[r["conversation"]], (r["date_local"] or "")[:16], 1 if r["direction"] == "sent" else 0,
                            "Me" if r["direction"] == "sent" else pretty_number(r["sender"]), text, anchor_of(r),
                            1 if r.get("on_phone") == "no" else 0, previews or 0, earlier or 0])
    write_file(site / "search_data.js",
               "window.CONVS=" + json.dumps(search_convs, ensure_ascii=False, separators=(",", ":")) +
               ";\nwindow.MSGS=" + json.dumps(search_msgs, ensure_ascii=False, separators=(",", ":")) + ";\n")
    write_file(site / "search.html", SEARCH_HTML.replace("/*CSS*/", CSS).replace("/*NAV*/", sidebar()))
    write_file(site / "search_help.html", search_help_page())
    write_file(site / "help.html", help_page())
    write_file(site / "updates.html", updates_page())

    # index
    new_by_conv = defaultdict(int)
    for r in recs:
        if r.get("guid") in new_guids:
            new_by_conv[r["conversation"]] += 1

    def conv_table(rows, title, table_id):
        t = [f"<h2>{title} <span class='count'>({len(rows):,})</span></h2>"
             f"<table class='sortable' id='{table_id}'><thead><tr><th>Conversation</th><th>Number</th>"
             f"<th class='n'>Messages</th><th class='n'>New</th><th class='n'>Not on phone</th>"
             f"<th>First</th><th>Last</th></tr></thead><tbody>"]
        for c in rows:
            mem = c["_members"]
            numcell = mem[0][1] if len(mem) == 1 else (f"{len(mem)} members" if mem else "")
            n_new = new_by_conv.get(c["conversation"], 0)
            t.append(f"<tr><td><a href='{E(c['file'])}'>{E(pretty_number(c['conversation']))}</a></td>"
                     f"<td class='num'>{E(numcell)}</td><td class='n'>{c['messages']:,}</td>"
                     f"<td class='n'>{('<span class=newtag>' + str(n_new) + '</span>') if n_new else ''}</td>"
                     f"<td class='n'>{c['not_on_phone'] or ''}</td>"
                     f"<td class='dt'>{c['first_message'][:10]}</td><td class='dt'>{c['last_message'][:10]}</td></tr>")
        t.append("</tbody></table>")
        return "".join(t)

    people_rows = [c for c in conv_rows if c["category"] == "people"]
    auto_rows = [c for c in conv_rows if c["category"] == "automated"]
    n_gone = sum(r.get("on_phone") == "no" for r in recs)
    first = next((r["date_local"] for r in recs if r["date_local"]), "")
    last = recs[-1]["date_local"] if recs else ""
    idx = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>All messages</title><style>{CSS}</style></head><body class='side'>{sidebar()}"
           f"<h1>All messages &ndash; {E(b['device_name'])}</h1>"
           f"<p class='meta'>{len(recs):,} messages from {E(first[:10])} to {E(last[:10])}"
           f"{f' &middot; {n_gone:,} no longer on the phone (kept here)' if n_gone else ''}"
           f" &middot; latest backup {b['last_backup'].astimezone():%Y-%m-%d %H:%M} &middot; updated {E(stamp)}</p>"
           f"<form class='searchbar' action='search.html' method='get'><input name='q' placeholder='Search all messages&hellip;' "
           f"autofocus><button>Search</button></form>"
           f"<div class='banner'>{banner}</div>"
           f"<div class='filterbar'><input id='flt' placeholder='Filter conversations by name or number&hellip;'>"
           f" <label><input type='checkbox' id='showauto'> Show automated</label></div>"
           + conv_table(people_rows, "People", "tp")
           + f"<div id='autosec' style='display:none'>{conv_table(auto_rows, 'Automated &amp; businesses', 'ta')}"
           f"<p class='meta'>Automated = short codes, sender IDs, toll-free and carrier numbers, and unknown email senders "
           f"you never replied to. To move a conversation, add it to conversation_categories.csv next to the script.</p></div>"
           f"<p class='meta'>{len(auto_rows):,} automated conversation(s) hidden &ndash; tick &ldquo;Show automated&rdquo; "
           f"to see them.</p><script>{SORT_FILTER_JS}</script></body></html>"]
    write_file(site / "index.html", "".join(idx))
    return problems


# --------------------------------------------------------------------------- reports
# Left-side panel on every page, grouped by what you're doing. "@latest" = the newest run's what's-new page.
NAV = [
    ("Messages", [("index.html", "All conversations"), ("search.html", "Search"),
                  ("search_help.html", "Search help")]),
    ("People &amp; numbers", [("contacts.html", "Contact summary"), ("numbers.html", "Number history"),
                              ("quiet.html", "Haven&rsquo;t talked in a while"), ("spam.html", "Possible spam")]),
    ("Activity &amp; content", [("activity.html", "Activity over time"), ("attachments.html", "Attachments"),
                                ("links.html", "Links"), ("edits.html", "Edited messages")]),
    ("Exports &amp; evidence", [("@latest", "What&rsquo;s new"), ("history.html", "Export history"),
                                ("evidence.html", "Legal use guide")]),
    ("Help", [("help.html", "Help"), ("updates.html", "Check for updates")]),
]
SITE = {"latest": "", "device": ""}            # set by run_export: newest run folder name, phone name


def sidebar(prefix=""):
    """The left-side panel. prefix = path from the page to the Archive folder ('', '../' or '../Archive/')."""
    out = [f"<nav class='side'><a class='brand' href='{prefix}index.html'>{LOGO_SVG.replace('<svg ', '<svg class=logo ', 1)}"
           "Messages archive"
           + (f"<span>{html.escape(SITE['device'])}</span>" if SITE["device"] else "") + "</a>"]
    for group, items in NAV:
        out.append(f"<h4>{group}</h4>")
        for href, label in items:
            if href == "@latest":
                if not SITE["latest"]:
                    continue
                out.append(f"<a href='{prefix}../{SITE['latest']}/whats_new.html' data-wn='1'>{label}</a>")
                out.append(f"<a href='{prefix}../{SITE['latest']}/index.html' data-run='1'>Latest export folder</a>")
            else:
                out.append(f"<a href='{prefix}{href}'>{label}</a>")
    # highlight the open page: same file name, and the same kind of folder (archive, conversation, run folder)
    out.append("</nav><script>(function(){var p=location.pathname.replace(/\\\\/g,'/').split('/'),"
               "f=p.pop()||'index.html',d=p.pop()||'',run=/^Messages_/.test(d);"
               "document.querySelectorAll('nav.side a:not(.brand)').forEach(function(a){"
               "var hf=a.getAttribute('href').split('/').pop(),own=!!(a.dataset.wn||a.dataset.run);"
               "if(d==='conversations'?hf==='index.html'&&!own:hf===f&&own===run)a.classList.add('cur');});})();</script>")
    return "".join(out)


REPORTS = [("history.html", "Export history"), ("numbers.html", "Number history"), ("contacts.html", "Contact summary"),
           ("quiet.html", "Haven&rsquo;t talked in a while"), ("activity.html", "Activity over time"),
           ("attachments.html", "Attachments"), ("links.html", "Links"), ("edits.html", "Edited messages"),
           ("evidence.html", "Legal use guide"),
           ("spam.html", "Possible spam")]

# Client-side table for large lists: filters, click-to-sort headers, first LIMIT matches shown.
DATATABLE_JS = r"""
window.makeTable=function(o){
  var LIMIT=o.limit||500, sortI=o.sortI, asc=!!o.asc, tb=o.table.tBodies[0];
  o.table.querySelectorAll('thead th').forEach(function(th,k){
    th.addEventListener('click',function(){var i=o.cols[k].i; if(i===sortI)asc=!asc; else {sortI=i;asc=!o.cols[k].desc;}
      o.table.querySelectorAll('thead th').forEach(function(x){x.classList.remove('asc','desc');});
      th.classList.add(asc?'asc':'desc'); run();});});
  function run(){
    var hits=o.rows.filter(o.keep);
    hits.sort(function(a,b){var x=a[sortI],y=b[sortI]; if(typeof x==='string'){x=x.toLowerCase();y=(y||'').toLowerCase();}
      return (x<y?-1:x>y?1:0)*(asc?1:-1);});
    tb.innerHTML=hits.slice(0,LIMIT).map(o.render).join('');
    o.status.textContent=hits.length.toLocaleString()+' match'+(hits.length===1?'':'es')+
      (hits.length>LIMIT?' \u2013 showing the first '+LIMIT+' (narrow the filters to see more)':'')+'.';
    if(o.after)o.after(hits);
  }
  var t=null; (o.inputs||[]).forEach(function(el){el.addEventListener(el.tagName==='SELECT'||el.type==='checkbox'?'change':'input',
    function(){clearTimeout(t);t=setTimeout(run,150);});});
  run(); return run;
};
window.esc=function(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});};
"""

URL_RE = re.compile(r"""(?:https?://|www\.)[^\s<>"']+""", re.I)
ATT_KINDS = {"Photo": {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".dng"},
             "Video": {".mov", ".mp4", ".m4v", ".avi", ".3gp"},
             "Voice/Audio": {".m4a", ".caf", ".amr", ".mp3", ".wav", ".aac", ".opus"},
             "Document": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".pages",
                          ".numbers", ".key", ".rtf", ".zip"},
             "Contact card": {".vcf"}, "Location": {".loc.vcf"}}


THUMB_EXT = {".heic", ".heif", ".tif", ".tiff"}      # formats browsers can't show; get a JPEG thumbnail


def thumb_rel(path):
    """attachments/<conv>/<name>.HEIC -> thumbs/<conv>/<name>.HEIC.jpg (inside the archive)."""
    return "thumbs/" + path.split("/", 1)[-1] + ".jpg"


def _wic_converter():
    """
    Windows only: decode with Windows' own image codecs (WIC, windowscodecs.dll) through ctypes and
    save a JPEG. Nothing to install and nothing unsigned to load, so Smart App Control allows it.
    HEIC needs the "HEIF Image Extensions" (and "HEVC Video Extensions") from the Microsoft Store,
    which most PCs already have. Raises OSError if WIC itself is unavailable.
    """
    import ctypes
    import uuid
    from ctypes import POINTER, WINFUNCTYPE, byref, c_double, c_int, c_ubyte, c_uint, c_ulong, c_ushort, c_void_p
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("d1", c_ulong), ("d2", c_ushort), ("d3", c_ushort), ("d4", c_ubyte * 8)]

    def guid(text):
        g = GUID()
        ctypes.memmove(byref(g), uuid.UUID(text).bytes_le, 16)
        return g

    HR = ctypes.HRESULT                               # raises OSError on a failed HRESULT
    PP = POINTER(c_void_p)

    def com(obj, index, argtypes, *args, restype=HR):
        vtable = ctypes.cast(obj, POINTER(PP))[0]
        return WINFUNCTYPE(restype, c_void_p, *argtypes)(vtable[index])(obj, *args)

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.restype = ctypes.c_long     # S_FALSE / 'changed mode' are fine
    ole32.CoInitializeEx(None, 0)
    ole32.CoCreateInstance.argtypes = [POINTER(GUID), c_void_p, wintypes.DWORD, POINTER(GUID), PP]
    ole32.CoCreateInstance.restype = HR
    factory = c_void_p()
    ole32.CoCreateInstance(byref(guid("cacaf262-9370-4615-a13b-9f5539da4c0a")), None, 1,   # CLSID_WICImagingFactory
                           byref(guid("ec5ec8a9-c395-4314-9c77-54d7a935ff70")), byref(factory))
    JPEG = guid("19e4a5aa-5662-4fc5-a0c0-1758028e1057")       # GUID_ContainerFormatJpeg
    BGR24 = "6fddc324-4e03-4bfe-b185-3d77768dc90c"             # GUID_WICPixelFormat24bppBGR
    # EXIF orientation -> WICBitmapTransformOptions (rotations are clockwise; 8 = flip horizontal)
    TRANSFORM = {2: 8, 3: 2, 4: 16, 5: 3 | 8, 6: 1, 7: 1 | 8, 8: 3}

    def convert(src, dest):
        objs = []

        def new():
            p = c_void_p()
            objs.append(p)
            return p

        def size(obj):
            w, h = c_uint(), c_uint()
            com(obj, 3, [POINTER(c_uint), POINTER(c_uint)], byref(w), byref(h))   # GetSize
            return w.value, h.value

        def orientation(frame):
            reader = new()
            try:
                com(frame, 8, [PP], byref(reader))                                # GetMetadataQueryReader
                pv = (c_ubyte * 24)()                                             # PROPVARIANT
                com(reader, 5, [wintypes.LPCWSTR, c_void_p], "System.Photo.Orientation", ctypes.addressof(pv))
            except OSError:
                return 1
            vt = pv[0] | pv[1] << 8
            return pv[8] | pv[9] << 8 if vt == 18 else 1                          # VT_UI2

        tmp = dest.with_name(dest.name + ".part")
        ok = False
        try:
            dec = new()
            com(factory, 3, [wintypes.LPCWSTR, c_void_p, wintypes.DWORD, c_int, PP],   # CreateDecoderFromFilename
                str(src), None, 0x80000000, 0, byref(dec))
            frame = new()
            com(dec, 13, [c_uint, PP], 0, byref(frame))                           # GetFrame(0)
            source = frame
            w, h = size(frame)
            scale = min(1.0, 480 / max(w, h, 1))
            if scale < 1:
                scaler = new()
                com(factory, 11, [PP], byref(scaler))                             # CreateBitmapScaler
                com(scaler, 8, [c_void_p, c_uint, c_uint, c_int], source,
                    max(1, round(w * scale)), max(1, round(h * scale)), 3)        # Fant
                source = scaler
            transform = TRANSFORM.get(orientation(frame), 0)
            if transform:
                rot = new()
                com(factory, 13, [PP], byref(rot))                                # CreateBitmapFlipRotator
                com(rot, 8, [c_void_p, c_int], source, transform)
                source = rot
            conv = new()
            com(factory, 10, [PP], byref(conv))                                   # CreateFormatConverter
            fmt = guid(BGR24)
            com(conv, 8, [c_void_p, POINTER(GUID), c_int, c_void_p, c_double, c_int], source, byref(fmt), 0, None, 0.0, 0)
            dest.parent.mkdir(parents=True, exist_ok=True)
            stream = new()
            com(factory, 14, [PP], byref(stream))                                 # CreateStream
            com(stream, 15, [wintypes.LPCWSTR, wintypes.DWORD], str(tmp), 0x40000000)   # InitializeFromFilename
            enc = new()
            com(factory, 8, [POINTER(GUID), c_void_p, PP], byref(JPEG), None, byref(enc))   # CreateEncoder
            com(enc, 3, [c_void_p, c_int], stream, 2)                             # Initialize, no cache
            fenc, bag = new(), new()
            com(enc, 10, [PP, PP], byref(fenc), byref(bag))                       # CreateNewFrame
            com(fenc, 3, [c_void_p], bag)                                         # Initialize (default quality)
            com(fenc, 4, [c_uint, c_uint], *size(conv))                           # SetSize
            fmt2 = guid(BGR24)
            com(fenc, 6, [POINTER(GUID)], byref(fmt2))                            # SetPixelFormat
            com(fenc, 11, [c_void_p, c_void_p], conv, None)                       # WriteSource
            com(fenc, 12, [])                                                     # Commit frame
            com(enc, 11, [])                                                      # Commit file
            ok = True
        finally:
            for p in reversed(objs):                                              # releases the file too
                if p.value:
                    com(p, 2, [], restype=c_ulong)
            if ok:
                os.replace(tmp, dest)
            elif tmp.exists():
                tmp.unlink()

    return convert


def _thumb_converters():
    """Available ways to make a thumbnail, best first, plus why any expected one couldn't load."""
    import importlib.util
    convs, errors = [], []
    if sys.platform == "win32":
        try:
            convs.append(("Windows", _wic_converter()))
        except Exception as e:
            errors.append(f"Windows image decoder: {type(e).__name__}: {e}")
    try:
        from PIL import Image, ImageOps
        import pillow_heif
        pillow_heif.register_heif_opener()

        def pil(src, dest):
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                im.thumbnail((480, 480))
                dest.parent.mkdir(parents=True, exist_ok=True)
                im.convert("RGB").save(dest, "JPEG", quality=80)
        convs.append(("pillow-heif", pil))
    except Exception as e:                            # not installed, or installed but blocked from loading
        if importlib.util.find_spec("pillow_heif"):   # installed but couldn't load (not just absent)
            errors.append(f"pillow-heif: {type(e).__name__}: {e}")
    return convs, errors


def make_thumbnails(site, recs, enabled=True, converters=None):
    """
    Make a small JPEG for each saved HEIC/TIFF photo, once (kept in Archive/thumbs), so browsers can
    show it. Windows uses its own image codecs; elsewhere (or as a fallback) the optional
    pillow + pillow-heif packages. Sets a['thumb'] on attachments that have one. Never required.
    """
    todo = [a for m in recs for a in (m.get("_atts") or [])
            if a.get("path") and os.path.splitext(a["path"])[1].lower() in THUMB_EXT]
    stats = {"heic_photos": len(todo), "thumbnails_made": 0, "thumbnail_failures": 0, "available": False,
             "load_error": "", "made_by": {}, "last_error": ""}
    for a in todo:                                   # thumbnails made by earlier runs
        if (site / thumb_rel(a["path"])).exists():
            a["thumb"] = thumb_rel(a["path"])
    missing = [a for a in todo if not a.get("thumb")]
    if not enabled or not missing:
        stats["available"] = bool(todo) and not missing
        return stats
    convs, errors = converters if converters is not None else _thumb_converters()
    stats["load_error"] = "; ".join(errors)
    if not convs:
        return stats
    stats["available"] = True
    log(f"  Making {len(missing):,} photo thumbnail(s) for HEIC/TIFF photos (first run only)...")
    for i, a in enumerate(missing, 1):
        for name, convert in convs:
            try:
                convert(site / a["path"], site / thumb_rel(a["path"]))
                a["thumb"] = thumb_rel(a["path"])
                stats["thumbnails_made"] += 1
                stats["made_by"][name] = stats["made_by"].get(name, 0) + 1
                break
            except Exception as e:                   # a damaged or unsupported file: try the next way
                stats["last_error"] = f"{name}: {type(e).__name__}: {e}"
        else:
            stats["thumbnail_failures"] += 1
        if i % 250 == 0:
            log(f"    {i:,} / {len(missing):,}")
    if stats["made_by"]:
        log("    made with " + ", ".join(f"{k} ({v:,})" for k, v in stats["made_by"].items()))
    return stats


def attachment_kind(name):
    n = (name or "").lower()
    if n.endswith(".loc.vcf"):
        return "Location"
    if n.endswith(".pluginpayloadattachment"):
        return "Link preview"           # image/data iOS saves for a shared link's preview card
    if n.endswith(".heics"):
        return "Sticker"
    ext = os.path.splitext(n)[1]
    for kind, exts in ATT_KINDS.items():
        if ext in exts:
            return kind
    return "Other"


def clean_url(u):
    u = u.rstrip(".,;:!?)]}'\"")
    return u if u.lower().startswith("http") else "https://" + u

ACTIVITY_JS = r"""
(function(){
var A=window.ACT, $=function(i){return document.getElementById(i);};
var SENT='#257de0', RECV='#f47230', RAMP=['#cce3fd','#9dc8f7','#6aabf1','#338ced','#2370cd','#1757ac','#0e3d7e'];
var DAYS=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
var dl=$('actlist'); A.convs.forEach(function(c){var o=document.createElement('option');o.value=c[0];dl.appendChild(o);});
var tip=$('tip');
function showTip(e,html){tip.innerHTML=html;tip.style.display='block';
  var x=e.clientX+14,y=e.clientY+14;if(x+tip.offsetWidth>innerWidth-8)x=e.clientX-tip.offsetWidth-14;
  tip.style.left=x+'px';tip.style.top=y+'px';}
function hideTip(){tip.style.display='none';}
function fmt(n){return n.toLocaleString();}
function hourName(h){return (h%12||12)+(h<12?' AM':' PM');}
function pad(n){return (n<10?'0':'')+n;}
function searchURL(extra){                         // the same messages on the Search page
  var p=new URLSearchParams(), who=$('actwho').value.trim(), sc=$('actscope').value;
  if(who){ p.set('conv',who); p.set('cat',''); } else p.set('cat', sc==='all'?'':sc);
  for(var k in extra) p.set(k, extra[k]);
  return 'search.html?'+p.toString();
}
var D0=new Date(A.months.length?A.months[0]+'-01T00:00:00':0), openMonth=-1;
function dayISO(off){var d=new Date(D0.getFullYear(),D0.getMonth(),D0.getDate()+off);
  return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate());}
function lastDay(ym){var y=+ym.slice(0,4),m=+ym.slice(5,7);return ym+'-'+pad(new Date(y,m,0).getDate());}
function selected(){
  var who=$('actwho').value.trim().toLowerCase(), scope=$('actscope').value, keep={};
  A.convs.forEach(function(c,i){
    if(who){ if(c[0].toLowerCase()===who) keep[i]=1; return; }
    if(scope==='all'||c[1]===scope) keep[i]=1; });
  return keep;
}
function render(){
  var keep=selected(), nm=A.months.length, sent=new Array(nm).fill(0), recv=new Array(nm).fill(0),
      heat=new Array(168).fill(0), years={};
  A.m.forEach(function(r){ if(!keep[r[0]])return; sent[r[1]]+=r[2]; recv[r[1]]+=r[3];
    var y=A.months[r[1]].slice(0,4), Y=years[y]||(years[y]={s:0,r:0,months:{},convs:{}});
    Y.s+=r[2];Y.r+=r[3];Y.months[A.months[r[1]]]=(Y.months[A.months[r[1]]]||0)+r[2]+r[3];Y.convs[r[0]]=1;});
  A.h.forEach(function(r){ if(keep[r[0]]) heat[r[1]]+=r[2]; });
  var first=-1,last=-1; for(var i=0;i<nm;i++){ if(sent[i]+recv[i]){ if(first<0)first=i; last=i; } }
  var total=0; for(i=0;i<nm;i++) total+=sent[i]+recv[i];
  if(first<0){ $('monthly').innerHTML='<p class=small>No messages for this selection.</p>'; $('heat').innerHTML='';
    $('actsum').textContent='0 messages'; $('years').tBodies[0].innerHTML=''; return; }
  // ---- summary
  var bm=first; for(i=first;i<=last;i++) if(sent[i]+recv[i]>sent[bm]+recv[bm]) bm=i;
  var bh=0; for(i=1;i<168;i++) if(heat[i]>heat[bh]) bh=i;
  $('actsum').innerHTML='<b>'+fmt(total)+'</b> messages from '+A.months[first]+' to '+A.months[last]+
    ' &middot; busiest month <b>'+A.months[bm]+'</b> ('+fmt(sent[bm]+recv[bm])+') &middot; busiest hour <b>'+
    DAYS[Math.floor(bh/24)]+' '+hourName(bh%24)+'</b>';
  // ---- monthly stacked bars
  var W=940,H=260,L=48,R=8,T=12,B=28,n=last-first+1,slot=(W-L-R)/n,bw=Math.max(2,Math.min(24,slot*0.72)),
      max=0; for(i=first;i<=last;i++) max=Math.max(max,sent[i]+recv[i]);
  var step=Math.pow(10,Math.floor(Math.log10(max||1))), nice=Math.ceil(max/step)*step; if(nice/step>6) step*=2;
  var y=function(v){return T+(H-T-B)*(1-v/nice);}, svg=['<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Messages per month">'];
  for(var g=0;g<=nice;g+=step){ svg.push('<line x1="'+L+'" x2="'+(W-R)+'" y1="'+y(g)+'" y2="'+y(g)+'" stroke="#e4e4e4" stroke-width="1"/>'+
    '<text x="'+(L-6)+'" y="'+(y(g)+4)+'" text-anchor="end" class="ax">'+fmt(g)+'</text>'); }
  var rr=Math.min(4,bw/2);
  function top(x,yTop,yBot){ var h=yBot-yTop; if(h<=0)return ''; var r=Math.min(rr,h);
    return '<path d="M'+x+','+yBot+'V'+(yTop+r)+'Q'+x+','+yTop+' '+(x+r)+','+yTop+'H'+(x+bw-r)+'Q'+(x+bw)+','+yTop+' '+(x+bw)+','+(yTop+r)+'V'+yBot+'Z"'; }
  for(i=first;i<=last;i++){
    var x=L+(i-first)*slot+(slot-bw)/2, s=sent[i], r=recv[i], y0=y(0), ys=y(s), yt=y(s+r), gap=(s&&r)?2:0;
    if(s) svg.push(r? '<rect x="'+x+'" y="'+ys+'" width="'+bw+'" height="'+(y0-ys)+'" fill="'+SENT+'"/>' : top(x,ys,y0)+' fill="'+SENT+'"/>');
    if(r) svg.push(top(x,yt,ys-gap)+' fill="'+RECV+'"/>');
    svg.push('<rect class="hit" x="'+(L+(i-first)*slot)+'" y="'+T+'" width="'+slot+'" height="'+(H-T-B)+'" data-i="'+i+'" fill="transparent"/>');
    var mo=A.months[i]; if(mo.slice(5)==='01'||i===first) svg.push('<text x="'+(x+bw/2)+'" y="'+(H-8)+'" text-anchor="middle" class="ax">'+mo.slice(0,4)+'</text>');
  }
  svg.push('<line x1="'+L+'" x2="'+(W-R)+'" y1="'+y(0)+'" y2="'+y(0)+'" stroke="#bdbdbd"/></svg>');
  $('monthly').innerHTML=svg.join('');
  $('monthly').querySelectorAll('.hit').forEach(function(el){var i=+el.dataset.i;
    el.addEventListener('mousemove',function(e){showTip(e,'<b>'+A.months[i]+'</b><br>'+fmt(sent[i]+recv[i])+' messages<br>'+
      '<span class=sw style="background:'+SENT+'"></span>'+fmt(sent[i])+' sent &nbsp; <span class=sw style="background:'+RECV+'"></span>'+fmt(recv[i])+' received'+
      '<br><span class=small>Click to see the days</span>');});
    el.addEventListener('mouseleave',hideTip);
    el.addEventListener('click',function(){ openMonth=i; renderDays(keep); $('daysec').scrollIntoView({behavior:'smooth',block:'nearest'}); });});
  renderDays(keep);
  // ---- heatmap hour x weekday
  var hmax=Math.max.apply(null,heat)||1, cw=34, ch=24, hx=44, hy=18, hs=['<svg viewBox="0 0 '+(hx+24*cw)+' '+(hy+7*ch+4)+'" role="img" aria-label="Messages by weekday and hour">'];
  for(var hh=0;hh<24;hh+=3) hs.push('<text x="'+(hx+hh*cw+cw/2)+'" y="12" text-anchor="middle" class="ax">'+hourName(hh).replace(' ','')+'</text>');
  for(var d=0;d<7;d++){ hs.push('<text x="'+(hx-6)+'" y="'+(hy+d*ch+ch/2+4)+'" text-anchor="end" class="ax">'+DAYS[d]+'</text>');
    for(hh=0;hh<24;hh++){ var v=heat[d*24+hh], c=v?RAMP[Math.min(6,Math.floor(Math.sqrt(v/hmax)*7))]:'#eef0f3';
      hs.push('<rect class="cell" data-c="'+(d*24+hh)+'" x="'+(hx+hh*cw+1)+'" y="'+(hy+d*ch+1)+'" width="'+(cw-2)+'" height="'+(ch-2)+'" rx="3" fill="'+c+'"/>'); } }
  hs.push('</svg>'); $('heat').innerHTML=hs.join('');
  $('heat').querySelectorAll('.cell').forEach(function(el){var c=+el.dataset.c;
    el.addEventListener('mousemove',function(e){showTip(e,'<b>'+DAYS[Math.floor(c/24)]+' '+hourName(c%24)+'</b><br>'+fmt(heat[c])+
      ' messages<br><span class=small>Click to read them</span>');});
    el.addEventListener('mouseleave',hideTip);
    el.addEventListener('click',function(){ if(heat[c]) location.href=searchURL({wd:Math.floor(c/24),hr:c%24}); });});
  // ---- yearly table
  var rows=Object.keys(years).sort().reverse().map(function(yk){var Y=years[yk],bmk='',bmv=-1;
    for(var k in Y.months) if(Y.months[k]>bmv){bmv=Y.months[k];bmk=k;}
    return '<tr><td>'+yk+'</td><td class=n>'+fmt(Y.s+Y.r)+'</td><td class=n>'+fmt(Y.s)+'</td><td class=n>'+fmt(Y.r)+
      '</td><td class=dt>'+bmk+' ('+fmt(bmv)+')</td><td class=n>'+fmt(Object.keys(Y.convs).length)+'</td>'+
      '<td><a href="'+searchURL({from:yk+'-01-01',to:yk+'-12-31'})+'">messages</a></td></tr>';});
  $('years').tBodies[0].innerHTML=rows.join('');
}
// ---- days of the month that was clicked
function renderDays(keep){
  if(openMonth<0||!A.d){ $('daysec').style.display='none'; return; }
  var ym=A.months[openMonth], y=+ym.slice(0,4), mo=+ym.slice(5,7), nd=new Date(y,mo,0).getDate(),
      start=Math.round((new Date(y,mo-1,1)-D0)/864e5), s=new Array(nd).fill(0), r=new Array(nd).fill(0);
  A.d.forEach(function(x){ if(!keep[x[0]])return; var k=x[1]-start; if(k>=0&&k<nd){ s[k]+=x[2]; r[k]+=x[3]; } });
  var tot=0,max=0; for(var k=0;k<nd;k++){ tot+=s[k]+r[k]; max=Math.max(max,s[k]+r[k]); }
  $('daysec').style.display='';
  $('dayhead').innerHTML='Days in '+ym+' <span class="small">&middot; '+fmt(tot)+' messages &middot; <a href="'+
    searchURL({from:ym+'-01',to:lastDay(ym)})+'">read them all</a> &middot; <a href="#" id="dayclose">close</a></span>';
  $('dayclose').addEventListener('click',function(e){e.preventDefault();openMonth=-1;renderDays(keep);});
  var W=940,H=200,L=48,R=8,T=10,B=26,slot=(W-L-R)/nd,bw=Math.max(3,slot*0.72),
      step=Math.pow(10,Math.floor(Math.log10(max||1))),nice=Math.ceil((max||1)/step)*step; if(nice/step>6)step*=2;
  var yy=function(v){return T+(H-T-B)*(1-v/nice);}, o=['<svg viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Messages per day">'];
  for(var g=0;g<=nice;g+=step) o.push('<line x1="'+L+'" x2="'+(W-R)+'" y1="'+yy(g)+'" y2="'+yy(g)+'" stroke="#e4e4e4"/>'+
    '<text x="'+(L-6)+'" y="'+(yy(g)+4)+'" text-anchor="end" class="ax">'+fmt(g)+'</text>');
  for(k=0;k<nd;k++){ var x=L+k*slot+(slot-bw)/2, y0=yy(0), ys=yy(s[k]), yt=yy(s[k]+r[k]), gap=(s[k]&&r[k])?2:0;
    if(s[k]) o.push('<rect x="'+x+'" y="'+ys+'" width="'+bw+'" height="'+(y0-ys)+'" fill="'+SENT+'"/>');
    if(r[k]) o.push('<rect x="'+x+'" y="'+yt+'" width="'+bw+'" height="'+Math.max(0,ys-gap-yt)+'" rx="2" fill="'+RECV+'"/>');
    o.push('<rect class="hit" x="'+(L+k*slot)+'" y="'+T+'" width="'+slot+'" height="'+(H-T-B)+'" data-k="'+k+'" fill="transparent"/>');
    if(k===0||(k+1)%5===0) o.push('<text x="'+(x+bw/2)+'" y="'+(H-8)+'" text-anchor="middle" class="ax">'+(k+1)+'</text>'); }
  o.push('<line x1="'+L+'" x2="'+(W-R)+'" y1="'+yy(0)+'" y2="'+yy(0)+'" stroke="#bdbdbd"/></svg>');
  $('days').innerHTML=o.join('');
  var wk=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
  $('days').querySelectorAll('.hit').forEach(function(el){var k=+el.dataset.k, iso=ym+'-'+pad(k+1);
    el.addEventListener('mousemove',function(e){showTip(e,'<b>'+wk[new Date(y,mo-1,k+1).getDay()]+' '+iso+'</b><br>'+
      fmt(s[k]+r[k])+' messages<br><span class=sw style="background:'+SENT+'"></span>'+fmt(s[k])+' sent &nbsp; '+
      '<span class=sw style="background:'+RECV+'"></span>'+fmt(r[k])+' received<br><span class=small>Click to read them</span>');});
    el.addEventListener('mouseleave',hideTip);
    el.addEventListener('click',function(){ if(s[k]+r[k]) location.href=searchURL({from:iso,to:iso}); });});
}
$('actday').addEventListener('change',function(){ if(this.value) location.href=searchURL({from:this.value,to:this.value}); });
$('actwho').addEventListener('input',function(){ if(!this.value||A.convs.some(function(c){return c[0].toLowerCase()===$('actwho').value.trim().toLowerCase();})) render(); });
$('actscope').addEventListener('change',render);
var p=new URLSearchParams(location.search); if(p.get('who')) $('actwho').value=p.get('who');
render();
})();"""


def _ts(m):
    try:
        return dt.datetime.strptime(m["date_local"][:19], "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, KeyError):
        return None


def _dur(seconds):
    if seconds is None:
        return ""
    if seconds < 90:
        return f"{seconds:.0f} sec"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} days"


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def report_page(title, intro, body, extra_js=""):
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title><style>{CSS}</style></head>"
            f"<body class='side'>{sidebar()}<h1>{title}</h1><p class='small'>{intro}</p>{body}"
            f"<script>{SORT_FILTER_JS}{extra_js}</script></body></html>")


START_GAP = 8 * 3600        # a message after this much silence starts a new conversation
REPLY_WINDOW = 24 * 3600    # replies slower than this aren't counted as replies


def build_reports(site, recs, conv_rows, convs, contacts, b):
    """Number history, contact summary and haven't-talked-in-a-while pages (+ CSVs) in the archive."""
    E = html.escape
    conv_by_name = {c["conversation"]: c for c in conv_rows}
    asof = b["last_backup"].astimezone().replace(tzinfo=None)

    # ---------------- 3. number history: (contact, number) -> usage
    use = {}
    for m in recs:
        t = _ts(m)
        if not t:
            continue
        if m["direction"] == "received" and m.get("sender_handle"):
            who, num = m["sender"], m["sender_handle"]
        elif m["direction"] == "sent" and m.get("contact_number"):
            who, num = m["conversation"], m["contact_number"]
        else:
            continue
        if not who or who == num or (conv_by_name.get(m["conversation"], {}).get("category") == "automated"):
            continue                                   # unsaved numbers and automated senders are left out
        u = use.setdefault((who, num), {"sent": 0, "received": 0, "first": t, "last": t, "convs": set(),
                                        "first_g": m.get("guid"), "last_g": m.get("guid"), "first_conv": m["conversation"],
                                        "last_conv": m["conversation"]})
        u["sent" if m["direction"] == "sent" else "received"] += 1
        u["convs"].add(m["conversation"])
        if t < u["first"]:
            u["first"], u["first_g"], u["first_conv"] = t, m.get("guid"), m["conversation"]
        if t >= u["last"]:
            u["last"], u["last_g"], u["last_conv"] = t, m.get("guid"), m["conversation"]
    by_contact = defaultdict(list)
    for (who, num), u in use.items():
        by_contact[who].append((num, u))
    num_rows = []
    for who in sorted(by_contact, key=str.lower):
        items = sorted(by_contact[who], key=lambda x: x[1]["last"], reverse=True)
        for i, (num, u) in enumerate(items):
            num_rows.append({"contact": who, "number": pretty_number(num), "status": "current" if i == 0 else "earlier",
                             "numbers_for_contact": len(items), "first_used": u["first"].strftime("%Y-%m-%d"),
                             "last_used": u["last"].strftime("%Y-%m-%d"), "sent": u["sent"], "received": u["received"],
                             "conversations": "; ".join(sorted(u["convs"])), "_u": u})
    shared = []
    for key, names in getattr(contacts, "all", {}).items():
        if len(names) > 1:
            shared.append({"number": pretty_number(canonical_handle(key) if "@" not in key else key),
                           "saved_on": "; ".join(sorted(names)), "cards": len(names)})
    shared.sort(key=lambda r: r["number"])

    def link(conv, guid, label):
        c = conv_by_name.get(conv)
        if not c:
            return E(label)
        return f"<a href='{E(c['file'])}{('#g' + E(guid)) if guid else ''}'>{E(label)}</a>"

    h = ["<div class='filterbar'><input id='flt' placeholder='Filter by name or number&hellip;'> "
         "<label><input type='checkbox' id='multi' checked> Only contacts with more than one number</label></div>",
         "<table class='sortable' id='nums'><thead><tr><th>Contact</th><th>Number / email</th><th>Status</th>"
         "<th>First used</th><th>Last used</th><th class='n'>Sent</th><th class='n'>Received</th></tr></thead><tbody>"]
    for r in num_rows:
        u = r["_u"]
        h.append(f"<tr data-multi='{1 if r['numbers_for_contact'] > 1 else 0}'><td>{E(r['contact'])}</td>"
                 f"<td>{E(r['number'])}</td><td>{'<b>current</b>' if r['status'] == 'current' else 'earlier'}</td>"
                 f"<td class='dt'>{link(u['first_conv'], u['first_g'], r['first_used'])}</td>"
                 f"<td class='dt'>{link(u['last_conv'], u['last_g'], r['last_used'])}</td>"
                 f"<td class='n'>{r['sent']:,}</td><td class='n'>{r['received']:,}</td></tr>")
    h.append("</tbody></table>")
    h.append(f"<h2>Numbers saved on more than one contact card <span class='count'>({len(shared)})</span></h2>")
    if shared:
        h.append("<table class='sortable'><thead><tr><th>Number / email</th><th>Saved on</th></tr></thead><tbody>"
                 + "".join(f"<tr><td>{E(r['number'])}</td><td>{E(r['saved_on'])}</td></tr>" for r in shared)
                 + "</tbody></table><p class='small'>Messages from these numbers are shown under the first name found "
                   "in your contacts. A shared family line or an old number reused by someone else are common causes.</p>")
    else:
        h.append("<p class='small'>None.</p>")
    multi_js = """
(function(){var cb=document.getElementById('multi'),f=document.getElementById('flt');
 function go(){var on=cb.checked;document.querySelectorAll('#nums tbody tr').forEach(function(r){
   if(on&&r.dataset.multi==='0'){r.style.display='none';}});}
 cb.addEventListener('change',function(){f.dispatchEvent(new Event('input'));go();});
 f.addEventListener('input',go);go();})();"""
    n_multi = sum(1 for w in by_contact if len(by_contact[w]) > 1)
    write_file(site / "numbers.html", report_page(
        "Contact number history",
        f"Every number or email each saved contact has used with you, first and last use, and which one is current. "
        f"{n_multi:,} of {len(by_contact):,} contacts have used more than one. Click a date to open that message.",
        "".join(h), multi_js))
    write_csv(site / "numbers.csv", num_rows)
    write_csv(site / "shared_numbers.csv", shared)

    # ---------------- 4. contact summary and 5. haven't talked in a while (1:1 conversations with saved contacts)
    group_from = defaultdict(int)
    for m in recs:
        c = conv_by_name.get(m["conversation"])
        if c and len(c["_members"]) > 1 and m["direction"] == "received":
            group_from[m["sender"]] += 1
    people = []
    for c in conv_rows:
        mem = c["_members"]
        if c["category"] != "people" or len(mem) != 1 or not mem[0][1]:
            continue
        msgs = [m for m in convs[c["conversation"]] if _ts(m) and not m.get("event")]
        if not msgs:
            continue
        times = [_ts(m) for m in msgs]
        sent = sum(m["direction"] == "sent" for m in msgs)
        years = defaultdict(int)
        months = set()
        for t in times:
            years[t.year] += 1
            months.add((t.year, t.month))
        busiest = max(years.items(), key=lambda kv: kv[1])
        starts_me = starts_them = 0
        my_reply, their_reply = [], []
        prev_t, prev_dir = None, None
        for m, t in zip(msgs, times):
            gap = (t - prev_t).total_seconds() if prev_t else None
            if gap is None or gap >= START_GAP:
                if m["direction"] == "sent":
                    starts_me += 1
                else:
                    starts_them += 1
            elif m["direction"] != prev_dir and gap <= REPLY_WINDOW:
                (my_reply if m["direction"] == "sent" else their_reply).append(gap)
            prev_t, prev_dir = t, m["direction"]
        first, last = min(times), max(times)
        days_quiet = max(0, (asof - last).days)
        active_months = len(months)
        people.append({
            "contact": c["conversation"], "numbers": mem[0][1], "messages": len(msgs), "sent": sent,
            "received": len(msgs) - sent, "group_messages_from_them": group_from.get(c["conversation"], 0),
            "first_message": first.strftime("%Y-%m-%d"), "last_message": last.strftime("%Y-%m-%d"),
            "busiest_year": f"{busiest[0]} ({busiest[1]:,})", "active_months": active_months,
            "you_start_pct": round(100 * starts_me / (starts_me + starts_them)) if (starts_me + starts_them) else "",
            "your_typical_reply": _dur(_median(my_reply)), "their_typical_reply": _dur(_median(their_reply)),
            "days_since_last": days_quiet,
            "per_active_month": round(len(msgs) / active_months, 1) if active_months else 0,
            "_file": c["file"], "_last_guid": msgs[-1].get("guid"), "_last_text": (msgs[-1]["text"] or "")[:120],
            "_last_dir": msgs[-1]["direction"]})
    people.sort(key=lambda p: -p["messages"])

    h = ["<div class='filterbar'><input id='flt' placeholder='Filter by name or number&hellip;'></div>",
         "<table class='sortable'><thead><tr><th>Contact</th><th class='n'>Messages</th><th class='n'>Sent</th>"
         "<th class='n'>Received</th><th>First</th><th>Last</th><th>Busiest year</th><th class='n'>You start</th>"
         "<th class='n'>Your reply</th><th class='n'>Their reply</th><th class='n'>In groups</th></tr></thead><tbody>"]
    for p in people:
        h.append(f"<tr><td><a href='{E(p['_file'])}'>{E(p['contact'])}</a><div class='small'>{E(p['numbers'])}</div></td>"
                 f"<td class='n'>{p['messages']:,}</td><td class='n'>{p['sent']:,}</td><td class='n'>{p['received']:,}</td>"
                 f"<td class='dt'>{p['first_message']}</td><td class='dt'>{p['last_message']}</td>"
                 f"<td class='dt'>{E(p['busiest_year'])}</td>"
                 f"<td class='n'>{(str(p['you_start_pct']) + '%') if p['you_start_pct'] != '' else ''}</td>"
                 f"<td class='n' data-s='{_median_secs(p['your_typical_reply'])}'>{E(p['your_typical_reply'])}</td>"
                 f"<td class='n' data-s='{_median_secs(p['their_typical_reply'])}'>{E(p['their_typical_reply'])}</td>"
                 f"<td class='n'>{p['group_messages_from_them'] or ''}</td></tr>")
    h.append("</tbody></table>")
    write_file(site / "contacts.html", report_page(
        "Contact summary",
        f"One row per saved contact you've texted one-on-one ({len(people):,}). <b>You start</b>: share of conversations "
        f"you began (a message after {START_GAP // 3600}+ hours of silence starts a conversation). <b>Reply</b> times are "
        f"medians, counting only replies within 24 hours. <b>In groups</b>: messages they sent in group chats.",
        "".join(h)))
    write_csv(site / "contacts.csv", people)

    quiet_js = """
(function(){var d=document.getElementById('qd'),n=document.getElementById('qm'),f=document.getElementById('flt'),
 c=document.getElementById('qc');
 function go(){var days=+d.value,min=+n.value||0,shown=0;document.querySelectorAll('#quiet tbody tr').forEach(function(r){
   if(r.style.display==='none')return;
   var ok=(+r.dataset.days>=days)&&(+r.dataset.msgs>=min);if(!ok)r.style.display='none';else shown++;});
   c.textContent=shown;}
 function all(){f.dispatchEvent(new Event('input'));go();}
 d.addEventListener('change',all);n.addEventListener('input',all);f.addEventListener('input',go);go();})();"""
    h = ["<div class='filterbar'><input id='flt' placeholder='Filter by name or number&hellip;'> "
         "<label>Quiet for at least <select id='qd'><option value='30'>1 month</option><option value='90' selected>3 months"
         "</option><option value='180'>6 months</option><option value='365'>1 year</option><option value='730'>2 years"
         "</option></select></label> <label>and at least <input id='qm' type='number' value='20' min='0' "
         "style='width:60px'> messages</label></div><p class='small'><span id='qc'></span> people shown.</p>",
         "<table class='sortable' id='quiet'><thead><tr><th>Contact</th><th class='n'>Days since last</th><th>Last message</th>"
         "<th class='n'>Messages</th><th class='n'>Per active month</th><th>Active</th><th>Last message said</th></tr></thead><tbody>"]
    for p in sorted(people, key=lambda p: -p["days_since_last"]):
        who = "You" if p["_last_dir"] == "sent" else p["contact"].split(" ")[0]
        h.append(f"<tr data-days='{p['days_since_last']}' data-msgs='{p['messages']}'>"
                 f"<td><a href='{E(p['_file'])}'>{E(p['contact'])}</a><div class='small'>{E(p['numbers'])}</div></td>"
                 f"<td class='n'>{p['days_since_last']:,}</td>"
                 f"<td class='dt'><a href='{E(p['_file'])}#g{E(p['_last_guid'] or '')}'>{p['last_message']}</a></td>"
                 f"<td class='n'>{p['messages']:,}</td><td class='n'>{p['per_active_month']}</td>"
                 f"<td class='dt'>{p['first_message'][:7]} &ndash; {p['last_message'][:7]}</td>"
                 f"<td class='small'>{E(who)}: {E(p['_last_text'])}</td></tr>")
    h.append("</tbody></table>")
    write_file(site / "quiet.html", report_page(
        "Haven&rsquo;t talked in a while",
        f"Saved contacts you've texted one-on-one, longest silence first, measured to the latest backup "
        f"({asof:%Y-%m-%d}). Adjust the filters to widen or narrow the list.",
        "".join(h), quiet_js))
    # ---------------- 6. activity over time
    conv_i = {c["conversation"]: i for i, c in enumerate(conv_rows)}
    months_set, mcount, hcount = set(), defaultdict(lambda: [0, 0]), defaultdict(int)
    dcount = defaultdict(lambda: [0, 0])
    for m in recs:
        t = _ts(m)
        if not t or m.get("event") or m["conversation"] not in conv_i:
            continue
        ci, ym = conv_i[m["conversation"]], t.strftime("%Y-%m")
        months_set.add(ym)
        mcount[(ci, ym)][0 if m["direction"] == "sent" else 1] += 1
        hcount[(ci, t.weekday() * 24 + t.hour)] += 1
        dcount[(ci, t.date())][0 if m["direction"] == "sent" else 1] += 1
    months = []
    if months_set:
        y0, m0 = map(int, min(months_set).split("-"))
        y1, m1 = map(int, max(months_set).split("-"))
        while (y0, m0) <= (y1, m1):
            months.append(f"{y0:04d}-{m0:02d}")
            y0, m0 = (y0 + 1, 1) if m0 == 12 else (y0, m0 + 1)
    mi = {ym: i for i, ym in enumerate(months)}
    act = {"convs": [[pretty_number(c["conversation"]), c["category"], c["file"]] for c in conv_rows],
           "months": months,
           "m": [[ci, mi[ym], v[0], v[1]] for (ci, ym), v in mcount.items()],
           "h": [[ci, cell, n] for (ci, cell), n in hcount.items()]}
    if months:                                     # per-day counts, as days since the first month began
        d0 = dt.date.fromisoformat(months[0] + "-01")
        act["d"] = [[ci, (d - d0).days, v[0], v[1]] for (ci, d), v in dcount.items()]
    body = ("<div class='filterbar'><label>Show</label> <select id='actscope'><option value='people' selected>People"
            "</option><option value='automated'>Automated</option><option value='all'>Everything</option></select>"
            " <label>or one conversation</label> <input id='actwho' list='actlist' placeholder='type a name or number&hellip;'>"
            "<datalist id='actlist'></datalist></div><p id='actsum'></p>"
            "<h2>Messages per month</h2><p class='legend'><span class='sw' style='background:#257de0'></span>Sent by me "
            "<span class='sw' style='background:#f47230'></span>Received &nbsp;<span class='small'>Click a month to see "
            "its days.</span></p><div id='monthly' class='chart'></div>"
            "<div id='daysec' style='display:none'><h2 id='dayhead'></h2><div id='days' class='chart'></div></div>"
            "<p class='small'><label>Go to a day: <input type='date' id='actday'></label> opens every message from that "
            "day in Search.</p>"
            "<h2>When you text: weekday by hour</h2><p class='small'>Darker = more messages. Your local time. "
            "Click a square to read those messages.</p>"
            "<div id='heat' class='chart'></div>"
            "<h2>By year</h2><table class='sortable' id='years'><thead><tr><th>Year</th><th class='n'>Messages</th>"
            "<th class='n'>Sent</th><th class='n'>Received</th><th>Busiest month</th><th class='n'>Conversations</th>"
            "<th></th></tr></thead><tbody></tbody></table><div id='tip' class='tip'></div>"
            f"<script>window.ACT={json.dumps(act, ensure_ascii=False, separators=(',', ':'))};</script>")
    write_file(site / "activity.html", report_page(
        "Activity over time",
        "Messages per month, per day and by weekday and hour. Hover a bar or square for the numbers; click it to read "
        "those messages. Pick one conversation to see just that person or group. Monthly totals are also in activity.csv.",
        body, ACTIVITY_JS))
    monthly = defaultdict(lambda: {"people_sent": 0, "people_received": 0, "automated": 0})
    for (ci, ym), v in mcount.items():
        row = monthly[ym]
        if conv_rows[ci]["category"] == "people":
            row["people_sent"] += v[0]
            row["people_received"] += v[1]
        else:
            row["automated"] += v[0] + v[1]
    write_csv(site / "activity.csv", [dict(month=ym, **monthly[ym]) for ym in months])

    # ---------------- 8. attachment index
    att_rows = []
    for m in recs:
        for a in m.get("_atts") or []:
            c = conv_by_name.get(m["conversation"], {})
            att_rows.append([(m["date_local"] or "")[:16], pretty_number(m["conversation"]),
                             "Me" if m["direction"] == "sent" else pretty_number(m["sender"]), a.get("name") or "",
                             attachment_kind(a.get("name")), "archive" if a.get("path") else "icloud",
                             a.get("path") or "", c.get("file", ""), anchor_of(m), c.get("category", "people"),
                             1 if m.get("on_phone") == "no" else 0, a.get("thumb") or ""])
    kinds = defaultdict(lambda: [0, 0])
    for r in att_rows:
        kinds[r[4]][0 if r[5] == "archive" else 1] += 1
    kind_opts = "".join(f"<option value='{k}'>{k} ({v[0] + v[1]:,})</option>" for k, v in sorted(kinds.items()))
    n_saved = sum(1 for r in att_rows if r[5] == "archive")
    body = (f"<p>{len(att_rows):,} attachments: <b>{n_saved:,}</b> saved in the archive, "
            f"<b>{len(att_rows) - n_saved:,}</b> only in iCloud (name and date kept, file not in any backup).</p>"
            "<div class='filterbar'><input id='af' placeholder='Filter by file name, conversation or sender&hellip;'>"
            f"<select id='ak'><option value=''>All types</option>{kind_opts}</select>"
            "<select id='as'><option value=''>Saved &amp; iCloud-only</option><option value='archive'>Saved in archive"
            "</option><option value='icloud'>Only in iCloud</option></select>"
            "<select id='ac'><option value='people' selected>People</option><option value='automated'>Automated"
            "</option><option value=''>Everything</option></select>"
            "<label><input type='checkbox' id='at' checked> Previews</label></div><p id='ast' class='small'></p>"
            "<table id='atab' class='sortable atts'><thead><tr><th>Preview</th><th>Date</th><th>Type</th><th>Conversation</th>"
            "<th>From</th><th>File</th><th>Status</th></tr></thead><tbody></tbody></table>"
            f"<script>window.ATT={json.dumps(att_rows, ensure_ascii=False, separators=(',', ':'))};</script>")
    att_js = DATATABLE_JS + r"""
(function(){var $=function(i){return document.getElementById(i);},
 IMG=/\.(jpe?g|png|gif|webp|bmp|avif)$/i, VID=/\.(mp4|m4v|mov|webm)$/i;
 function href(r){return esc(encodeURI(r[6]));}
 function tile(r,label){var inner='<span class="tile">'+esc(label)+'</span>';
   return r[6]?'<a href="'+href(r)+'" title="Open '+esc(r[3])+'">'+inner+'</a>':inner;}
 function preview(r){
   if(!$('at').checked) return '';
   if(!r[6]) return tile(r,'iCloud');
   if(r[11]) return '<a href="'+href(r)+'" title="Open the original '+esc(r[3])+'"><img src="'+esc(encodeURI(r[11]))+
     '" loading="lazy" class="thumb"></a>';
   if(IMG.test(r[6])||r[4]==='Link preview') return '<a href="'+href(r)+'" title="Open '+esc(r[3])+'"><img src="'+href(r)+'" loading="lazy" class="thumb" '+
     'onerror="this.replaceWith(Object.assign(document.createElement(\'span\'),{className:\'tile\',textContent:\'Image\'}))"></a>';
   if(VID.test(r[6])) return '<a href="'+href(r)+'" class="vid" title="Play '+esc(r[3])+'"><video data-src="'+href(r)+'#t=0.5" '+
     'muted playsinline preload="none" class="thumb"></video><span class="play">&#9654;</span></a>';
   var ext=(r[3].split('.').pop()||'file').toUpperCase(); return tile(r, ext.length>6?r[4]:ext);
 }
 var io=('IntersectionObserver' in window)?new IntersectionObserver(function(es){es.forEach(function(e){
   if(e.isIntersecting){var v=e.target;io.unobserve(v);v.preload='metadata';v.src=v.dataset.src;
     v.onerror=function(){var t=document.createElement('span');t.className='tile';t.textContent='\u25B6 Video';
       var pl=v.parentNode&&v.parentNode.querySelector('.play'); if(pl)pl.remove(); v.replaceWith(t);};}});},
   {rootMargin:'300px'}):null;
 function shortName(n){return n.length>42?n.slice(0,20)+'…'+n.slice(-18):n;}
 makeTable({rows:ATT, table:$('atab'), status:$('ast'), sortI:0, asc:false,
  cols:[{i:0,desc:true},{i:0,desc:true},{i:4},{i:1},{i:2},{i:3},{i:5}],
  inputs:[$('af'),$('ak'),$('as'),$('ac'),$('at')],
  keep:function(r){var q=$('af').value.toLowerCase();
    return (!$('ak').value||r[4]===$('ak').value)&&(!$('as').value||r[5]===$('as').value)&&(!$('ac').value||r[9]===$('ac').value)&&
      (!q||(r[3]+' '+r[1]+' '+r[2]).toLowerCase().indexOf(q)>=0);},
  render:function(r){var name='<span title="'+esc(r[3])+'">'+esc(shortName(r[3]))+'</span>';
    var file=r[6]?'<a href="'+href(r)+'">'+name+'</a>':name;
    return '<tr><td class="pv">'+preview(r)+'</td><td class="dt"><a href="'+esc(encodeURI(r[7]))+'#'+esc(r[8])+'">'+esc(r[0])+
      '</a></td><td><span class="kind k-'+esc(r[4].split('/')[0].replace(/ /g,''))+'">'+esc(r[4])+'</span></td><td>'+esc(r[1])+
      '</td><td>'+esc(r[2])+'</td><td>'+file+'</td><td>'+
      (r[5]==='archive'?'saved':'<span class="small">only in iCloud</span>')+(r[10]?' <span class="gonetag">gone from phone</span>':'')+'</td></tr>';},
  after:function(){ if(io) document.querySelectorAll('#atab video[data-src]').forEach(function(v){io.observe(v);}); }});
})();"""
    write_file(site / "attachments.html", report_page(
        "Attachments",
        "Every photo, video, voice message and file sent or received. Click a file name to open it, or the date to "
        "see it in its conversation. iCloud-only items can be matched to iCloud for Windows by date and name.",
        body, att_js))
    write_csv(site / "attachments.csv", [
        {"date_local": r[0], "conversation": r[1], "from": r[2], "file_name": r[3], "type": r[4],
         "status": "saved in archive" if r[5] == "archive" else "only in iCloud", "archive_path": r[6],
         "category": r[9], "gone_from_phone": "yes" if r[10] else ""} for r in att_rows])

    # ---------------- 7. link library
    link_rows = []
    for m in recs:
        for u in URL_RE.findall(m.get("text") or ""):
            url = clean_url(u)
            dom = re.sub(r"^www\.", "", url.split("/")[2].split(":")[0].lower()) if url.count("/") >= 2 else ""
            c = conv_by_name.get(m["conversation"], {})
            link_rows.append([(m["date_local"] or "")[:16], pretty_number(m["conversation"]),
                              "Me" if m["direction"] == "sent" else pretty_number(m["sender"]), dom, url,
                              (m["text"] or "")[:160], c.get("file", ""), anchor_of(m), c.get("category", "people")])
    doms = defaultdict(lambda: [0, ""])
    for r in link_rows:
        if r[8] == "people":
            doms[r[3]][0] += 1
            doms[r[3]][1] = max(doms[r[3]][1], r[0])
    top = sorted(doms.items(), key=lambda kv: -kv[1][0])[:30]
    body = (f"<p>{len(link_rows):,} links shared. Click a website below to see its links.</p>"
            "<p class='chips'>" + " ".join(f"<a href='#' class='chip' data-d='{E(d)}'>{E(d)} <b>{v[0]:,}</b></a>"
                                           for d, v in top) + "</p>"
            "<div class='filterbar'><input id='lf' placeholder='Filter by website, address, text or conversation&hellip;'>"
            "<select id='lc'><option value='people' selected>People</option><option value='automated'>Automated</option>"
            "<option value=''>Everything</option></select><select id='lw'><option value=''>Sent &amp; received</option>"
            "<option value='Me'>Sent by me</option><option value='them'>Received</option></select></div>"
            "<p id='lst' class='small'></p><table id='ltab' class='sortable'><thead><tr><th>Date</th><th>Conversation</th>"
            "<th>From</th><th>Website</th><th>Link and message</th></tr></thead><tbody></tbody></table>"
            f"<script>window.LINKS={json.dumps(link_rows, ensure_ascii=False, separators=(',', ':'))};</script>")
    link_js = DATATABLE_JS + r"""
(function(){var $=function(i){return document.getElementById(i);};
 var run=makeTable({rows:LINKS, table:$('ltab'), status:$('lst'), sortI:0, asc:false,
  cols:[{i:0,desc:true},{i:1},{i:2},{i:3},{i:4}], inputs:[$('lf'),$('lc'),$('lw')],
  keep:function(r){var q=$('lf').value.toLowerCase(), w=$('lw').value;
    return (!$('lc').value||r[8]===$('lc').value)&&(!w||(w==='Me'?r[2]==='Me':r[2]!=='Me'))&&
      (!q||(r[3]+' '+r[4]+' '+r[5]+' '+r[1]).toLowerCase().indexOf(q)>=0);},
  render:function(r){return '<tr><td class="dt"><a href="'+esc(encodeURI(r[6]))+'#'+esc(r[7])+'">'+esc(r[0])+'</a></td><td>'+
    esc(r[1])+'</td><td>'+esc(r[2])+'</td><td>'+esc(r[3])+'</td><td><a href="'+esc(r[4])+'" target="_blank" rel="noopener noreferrer">'+
    esc(r[4].length>70?r[4].slice(0,70)+'…':r[4])+'</a><div class="small">'+esc(r[5])+'</div></td></tr>';}});
 document.querySelectorAll('.chip').forEach(function(a){a.addEventListener('click',function(e){e.preventDefault();
   $('lf').value=a.dataset.d; run();});});
})();"""
    write_file(site / "links.html", report_page(
        "Link library",
        "Every web link found in your messages, newest first. Links open in a new tab; dates open the message. "
        "Be careful with links from senders you don't know.",
        body, link_js))
    write_csv(site / "links.csv", [{"date_local": r[0], "conversation": r[1], "from": r[2], "website": r[3], "url": r[4],
                                    "message": r[5], "category": r[8]} for r in link_rows])

    # ---------------- edited messages: original and current text side by side
    edit_rows = []
    for m in recs:
        ed = m.get("_edits") or []
        if len(ed) < 2:
            continue
        c = conv_by_name.get(m["conversation"], {})
        edit_rows.append([(m["date_local"] or "")[:16], pretty_number(m["conversation"]),
                          "Me" if m["direction"] == "sent" else pretty_number(m["sender"]), len(ed) - 1,
                          ed[0][1], m.get("text") or ed[-1][1], [list(e) for e in ed[1:-1]],
                          c.get("file", ""), anchor_of(m), c.get("category", "people"), ed[-1][0]])
    n_flag = sum(1 for m in recs if m.get("edited") == "yes")
    body = (f"<p>{len(edit_rows):,} edited message{'s' if len(edit_rows) != 1 else ''} with earlier text"
            + (f" ({n_flag - len(edit_rows):,} more are marked edited, but the phone kept no earlier text for them)"
               if n_flag > len(edit_rows) else "") + ".</p>"
            "<div class='filterbar'><input id='ef' placeholder='Filter by text or conversation&hellip;'>"
            "<select id='ec'><option value='people' selected>People</option><option value='automated'>Automated</option>"
            "<option value=''>Everything</option></select><select id='ew'><option value=''>Sent &amp; received</option>"
            "<option value='Me'>Edited by me</option><option value='them'>Edited by others</option></select></div>"
            "<p id='est' class='small'></p><table id='etab' class='sortable'><thead><tr><th>Sent</th><th>Conversation</th>"
            "<th>From</th><th class='n'>Edits</th><th>Original text</th><th>Text now</th></tr></thead><tbody></tbody></table>"
            f"<script>window.EDITS={json.dumps(edit_rows, ensure_ascii=False, separators=(',', ':'))};</script>")
    edit_js = DATATABLE_JS + r"""
(function(){var $=function(i){return document.getElementById(i);};
 makeTable({rows:EDITS, table:$('etab'), status:$('est'), sortI:0, asc:false,
  cols:[{i:0,desc:true},{i:1},{i:2},{i:3,desc:true},{i:4},{i:5}], inputs:[$('ef'),$('ec'),$('ew')],
  keep:function(r){var q=$('ef').value.toLowerCase(), w=$('ew').value;
    return (!$('ec').value||r[9]===$('ec').value)&&(!w||(w==='Me'?r[2]==='Me':r[2]!=='Me'))&&
      (!q||(r[1]+' '+r[4]+' '+r[5]+' '+r[6].map(function(e){return e[1];}).join(' ')).toLowerCase().indexOf(q)>=0);},
  render:function(r){var mid=r[6].length?'<div class="small">'+r[6].map(function(e){return 'then '+esc(e[0].slice(11))+': '+esc(e[1]);})
      .join('<br>')+'</div>':'';
    return '<tr><td class="dt"><a href="'+esc(encodeURI(r[7]))+'#'+esc(r[8])+'">'+esc(r[0])+'</a></td><td>'+esc(r[1])+
    '</td><td>'+esc(r[2])+'</td><td class="n">'+r[3]+'</td><td>'+esc(r[4])+mid+'</td><td>'+esc(r[5])+
    '<div class="small">last edited '+esc(r[10])+'</div></td></tr>';}});
})();"""
    write_file(site / "edits.html", report_page(
        "Edited messages",
        "Messages that were edited after sending (iOS 16 and later), with the original wording, any versions in between, "
        "and the text as it reads now. Click the date to see the message in its conversation.",
        body, edit_js))
    write_csv(site / "edits.csv", [{"sent_local": r[0], "conversation": r[1], "from": r[2], "edits": r[3],
                                    "original_text": r[4], "versions_between": " | ".join(f"{d}: {x}" for d, x in r[6]),
                                    "text_now": r[5], "last_edited_local": r[10], "category": r[9]} for r in edit_rows])

    # ---------------- 10. possible spam: unknown 1:1 senders you never answered
    spam = []
    for c in conv_rows:
        mem = c["_members"]
        if len(mem) > 1 or (mem and mem[0][1]):         # group chats and saved contacts are not candidates
            continue
        msgs = convs[c["conversation"]]
        if any(m["direction"] == "sent" for m in msgs):
            continue                                      # you replied at least once
        handle = (mem[0][0] if mem else c["conversation"])
        kind = handle_kind(canonical_handle(handle))
        if kind in ("shortcode", "alpha"):
            continue                                      # businesses' short codes/sender IDs: automated, not spam
        reasons, score = ["never replied"], 0
        if kind == "email":
            reasons.append("email sender"); score += 2
        elif kind == "phone" and not canonical_handle(handle).startswith("+1"):
            reasons.append("international number"); score += 2
        elif kind == "tollfree":
            reasons.append("toll-free number")
        elif kind == "carrier":
            reasons.append("system number")
        has_link = any(URL_RE.search(m.get("text") or "") for m in msgs)
        if has_link:
            reasons.append("contains a link"); score += 1
        if len(msgs) <= 2:
            reasons.append("one-off"); score += 1
        if any(m.get("on_phone") == "no" for m in msgs):
            reasons.append("you deleted it"); score += 1
        last = msgs[-1]
        spam.append({"sender": pretty_number(handle), "score": score, "why": ", ".join(reasons),
                     "messages": len(msgs), "first": msgs[0]["date_local"][:10], "last": last["date_local"][:10],
                     "sample": (next((m["text"] for m in msgs if m.get("text")), "") or "")[:160],
                     "category": c["category"], "_file": c["file"], "_guid": anchor_of(last)})
    spam.sort(key=lambda r: r["last"], reverse=True)       # newest first within each score
    spam.sort(key=lambda r: -r["score"])
    h = ["<div class='filterbar'><input id='flt' placeholder='Filter by number, email or text&hellip;'> <label>Show "
         "<select id='sm'><option value='0'>all unknown senders</option><option value='1'>score 1+</option>"
         "<option value='2' selected>score 2+</option><option value='3'>score 3+</option></select></label></div>"
         "<p class='small'><span id='sc'></span> shown.</p>",
         "<table class='sortable' id='spam'><thead><tr><th>Sender</th><th class='n'>Score</th><th>Why</th>"
         "<th class='n'>Messages</th><th>Last</th><th>What they sent</th></tr></thead><tbody>"]
    for r in spam:
        h.append(f"<tr data-score='{r['score']}'><td><a href='{E(r['_file'])}#{E(r['_guid'])}'>{E(r['sender'])}</a></td>"
                 f"<td class='n'>{r['score']}</td><td class='small why'>{E(r['why'])}</td><td class='n'>{r['messages']}</td>"
                 f"<td class='dt'>{r['last']}</td><td class='small'>{E(r['sample'])}</td></tr>")
    h.append("</tbody></table><p class='small'>To stop a sender on the iPhone: open the conversation, tap the name or "
             "number at the top, then <b>Block Caller</b>, or use <b>Report Junk</b> below an unknown sender&rsquo;s message. "
             "Settings &rarr; Apps &rarr; Messages &rarr; <b>Filter Unknown Senders</b> moves them to a separate list.</p>")
    spam_js = """
(function(){var s=document.getElementById('sm'),f=document.getElementById('flt'),c=document.getElementById('sc');
 function go(){var min=+s.value,n=0;document.querySelectorAll('#spam tbody tr').forEach(function(r){
   if(r.style.display==='none')return; if(+r.dataset.score<min)r.style.display='none'; else n++;});c.textContent=n;}
 s.addEventListener('change',function(){f.dispatchEvent(new Event('input'));go();});f.addEventListener('input',go);go();})();"""
    write_file(site / "spam.html", report_page(
        "Possible spam",
        "One-on-one senders who aren't in your contacts and whom you never answered. Short codes and named sender IDs "
        "(verification codes, alerts) are left out. <b>Score</b>: +2 email or international sender, +1 contains a link, "
        "+1 sent only once or twice, +1 you deleted it. Higher is more likely junk; check before acting.",
        "".join(h), spam_js))
    write_csv(site / "spam.csv", spam)

    return {"number_history_contacts": len(by_contact), "contacts_with_several_numbers": n_multi,
            "attachments": len(att_rows), "links": len(link_rows), "edited_messages": len(edit_rows), "possible_spam": sum(r["score"] >= 2 for r in spam),
            "shared_numbers": len(shared), "contact_summary_rows": len(people)}


def _median_secs(text):
    """Sort key for a formatted duration (keeps the reply-time columns sortable)."""
    if not text:
        return ""
    v, unit = text.split(" ", 1)
    return int(float(v) * {"sec": 1, "min": 60, "h": 3600, "days": 86400}[unit])


# --------------------------------------------------------------------------- export
MESSAGE_FIELDS = [
    "ROWID", "guid", "text", "attributedBody", "date", "date_read", "date_delivered",
    "date_edited", "date_retracted", "is_from_me", "handle_id", "service", "subject",
    "item_type", "group_title", "group_action_type", "other_handle",
    "associated_message_guid", "associated_message_type", "associated_message_emoji",
    "thread_originator_guid", "expressive_send_style_id", "balloon_bundle_id",
    "is_audio_message", "cache_has_attachments", "message_summary_info",
]


def run_export(args):
    started = time_module.time()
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
        sys.exit("This backup is encrypted, and the script can only read unencrypted backups.\n"
                 "  Your archive is safe; nothing new was added. To continue: in Apple Devices (Finder on a Mac),\n"
                 "  untick 'Encrypt local backup' and click Back Up Now, then run the export again.\n"
                 "  To keep an encrypted backup as well, see 'Encrypted backups' in the README:\n"
                 "  https://github.com/leducjjr/export-iphone-messages#encrypted-backups")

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
    archive_dir = out.parent / "Archive"
    archive_dir.mkdir(exist_ok=True)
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
                    dest = archive_dir / "attachments" / folder / name
                    if not dest.exists():           # stored once in the archive, kept across runs
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dest)
                        copied_atts += 1
                    rec["path"] = f"attachments/{folder}/{name}"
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
        chat_members = [list(handle_label(h)) for h in participants.get(cid, [])] if cid else []
        edits = decode_edit_history(r["message_summary_info"]) if r["date_edited"] else []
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
            "earlier_text": " | ".join(f"{fmt_local(t)[:16]}: {x}" for t, x in edits[:-1]),
            "_edits": [[fmt_local(t)[:16], x] for t, x in edits],
            "unsent": "yes" if r["date_retracted"] else "",
            "recently_deleted": "yes" if r["ROWID"] in recently_deleted else "",
            "read_at_local": fmt_local(apple_time(r["date_read"])),
            "delivered_at_local": fmt_local(apple_time(r["date_delivered"])),
            "effect": EFFECTS.get(r["expressive_send_style_id"] or "", r["expressive_send_style_id"] or ""),
            "app_or_link_type": (r["balloon_bundle_id"] or "").split(":")[-1],
            "audio_message": "yes" if r["is_audio_message"] else "",
            "guid": r["guid"],
            "_chat_members": chat_members,
        })

    for rec in records:
        if rec["_reply_guid"]:
            excerpt = by_guid_text.get(rec["_reply_guid"], "")
            rec["reply_to"] = (excerpt[:80] + "\u2026") if len(excerpt) > 80 else (excerpt or "(earlier message)")

    # ---- handles.csv (this export)
    with open(out / "handles.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["handle", "service", "contact_name"])
        merged = defaultdict(set)
        for h in handles.values():
            merged[canonical_handle(h["id"])].add(h["service"] or "")
        for canon in sorted(merged):
            w.writerow([canon, ", ".join(sorted(x for x in merged[canon] if x)), contacts.get(norm_handle(canon), "")])

    overrides = load_overrides(args.categories)
    if overrides:
        log(f"  Category overrides loaded: {len(overrides)}")

    # ---- cumulative archive: seed from earlier export folders the first time, then merge this run
    archive = Archive(archive_dir)
    if archive.is_new:
        seeded = seed_archive(archive, out.parent, out, archive_dir)
        if seeded:
            log(f"  Archive created from {seeded} earlier export folder(s)")
    merge_stats = archive.merge(records, out.name.replace("Messages_", ""), mark_removed=not args.since)
    all_records = archive.all_records()
    relabel_imported(all_records, contacts)
    log(f"  Archive: {len(all_records):,} messages ({merge_stats['added']:,} added this run, "
        f"{archive.count_removed():,} no longer on the phone)")
    for r in records:                       # paths may have been filled in from the archive
        r["attachments"] = " | ".join(a["path"] or f"[not in backup] {a['name']}" for a in r["_atts"])

    # ---- conversations for this export (CSV) and for the archive (site)
    conv_rows, convs = build_conversations(records, overrides)
    arch_rows, arch_convs = build_conversations(all_records, overrides)

    write_csv(out / "conversations.csv", conv_rows)
    write_csv(out / "messages.csv", records, path_prefix="../Archive/")

    # ---- compare with the previous export (what's new)
    SITE["latest"], SITE["device"] = out.name, b["device_name"]
    prev_dir = None if args.no_compare else find_previous_export(out)
    prev = load_previous_export(prev_dir) if prev_dir else None
    new_guids = set()
    if prev:
        new_guids = {r["guid"] for r in records if r["guid"] and r["guid"] not in prev["guids"]}
    wn = build_whats_new(prev, records, arch_rows, convs, new_guids, handles, contacts, out, stamp, b,
                         since_used=bool(args.since), link_prefix="../Archive/")
    write_file(out / "whats_new.html", wn["html"].replace("/*CSS*/", CSS).replace("/*JS*/", SORT_FILTER_JS),
                                        encoding="utf-8")

    # ---- the archive site (index, transcripts, search) and the archive CSVs
    banner = wn["banner"].replace("href='whats_new.html'", f"href='../{out.name}/whats_new.html'")
    thumb_stats = make_thumbnails(archive_dir, all_records, enabled=not args.no_thumbnails)
    if not args.no_thumbnails and thumb_stats["heic_photos"]:
        if thumb_stats["load_error"] and not thumb_stats["thumbnails_made"]:   # only matters if nothing worked
            log(f"  Note: {thumb_stats['load_error'][:200]}" + (
                " (on Windows this is usually Smart App Control blocking pillow-heif; not needed there)."
                if "pillow-heif" in thumb_stats["load_error"] and sys.platform == "win32" else ""))
        if not thumb_stats["available"]:
            log(f"  Tip: {thumb_stats['heic_photos']:,} HEIC photos can't be previewed in a browser. "
                + ("Install 'HEIF Image Extensions' from the Microsoft Store to add thumbnails."
                   if sys.platform == "win32" else
                   "Run  python3 -m pip install pillow pillow-heif  once to add thumbnails."))
    if thumb_stats["thumbnail_failures"]:
        if not thumb_stats["thumbnails_made"] and sys.platform == "win32":
            warnings.append(f"No HEIC thumbnails could be made ({thumb_stats['last_error'][:160]}). Windows needs "
                            f"'HEIF Image Extensions' and 'HEVC Video Extensions' from the Microsoft Store to read HEIC.")
        else:
            warnings.append(f"{thumb_stats['thumbnail_failures']} photo(s) could not be turned into a thumbnail "
                            f"({thumb_stats['last_error'][:160]}).")
    warnings.extend(render_site(archive_dir, all_records, arch_rows, arch_convs, new_guids, banner, b, stamp))
    report_stats = build_reports(archive_dir, all_records, arch_rows, arch_convs, contacts, b)
    report_stats["thumbnails"] = thumb_stats
    write_csv(archive_dir / "conversations.csv", arch_rows)
    write_csv(archive_dir / "messages.csv", all_records)

    # ---- small index for this export folder, and exports/index.html -> archive
    write_file(out / "index.html",
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Export {stamp}</title><style>{CSS}</style></head>"
        f"<body class='side'>{sidebar('../Archive/')}"
        f"<h1>Export {html.escape(stamp)}</h1><p class='meta'>Backup made {b['last_backup'].astimezone():%Y-%m-%d %H:%M} "
        f"&middot; {len(records):,} messages on the phone</p><ul>"
        f"<li><a href='../Archive/index.html'><b>Open all messages (archive)</b></a></li>"
        f"<li><a href='whats_new.html'>What&rsquo;s new since the previous export</a></li>"
        f"<li><a href='messages.csv'>messages.csv</a>, <a href='conversations.csv'>conversations.csv</a>, "
        f"<a href='handles.csv'>handles.csv</a>, <a href='whats_new.csv'>whats_new.csv</a></li>"
        f"<li><a href='export_summary.txt'>export_summary.txt</a></li></ul></body></html>", encoding="utf-8")
    write_file(out.parent / "index.html", 
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Messages</title>"
        "<meta http-equiv='refresh' content='0; url=Archive/index.html'></head>"
        "<body><a href='Archive/index.html'>Open all messages</a></body></html>", encoding="utf-8")

    # ---- log earlier runs not yet in the export history, before any folder is cleaned up
    backfill_runs(archive, out.parent)

    # ---- tidy up old daily folders (the archive keeps their messages)
    deleted, kept_back = cleanup_daily_folders(out.parent, out, archive, args.keep_days)
    if deleted:
        log(f"  Deleted {len(deleted)} daily folder(s) older than {args.keep_days} days: {', '.join(deleted)}")
    for k in kept_back:
        warnings.append(f"Old daily folder kept: {k}")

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
        "archive_messages": len(all_records),
        "reports": report_stats,
        "archive_added_this_run": merge_stats["added"],
        "archive_no_longer_on_phone": archive.count_removed(),
        "people_conversations": sum(c["category"] == "people" for c in conv_rows),
        "automated_conversations": sum(c["category"] == "automated" for c in conv_rows),
        "whats_new": wn["summary"],
        "reactions_applied": sum(len(v) for v in reactions.values()),
        "attachments_copied": copied_atts,
        "attachments_missing": missing_atts,
        "first_message": records[0]["date_local"] if records else "",
        "last_message": records[-1]["date_local"] if records else "",
        "old_daily_folders_deleted": deleted,
        "warnings": warnings,
    }
    summary["run_seconds"] = round(time_module.time() - started, 1)
    write_file(out / "export_summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
    lines = [f"{k.replace('_', ' ').capitalize()}: {v}" for k, v in summary.items() if k != "warnings"]
    lines += ["", "Warnings:"] + [f"  - {w}" for w in warnings] if warnings else []
    (out / "export_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---- fingerprints of everything this run produced and read (the run folder is never edited later)
    fingerprint = ""
    try:
        sources = [("sms.db", sms_src), ("AddressBook.sqlitedb", ab_src),
                   ("Manifest.db", Path(b["path"]) / "Manifest.db"), ("Info.plist", Path(b["path"]) / "Info.plist"),
                   ("Manifest.plist", Path(b["path"]) / "Manifest.plist")]
        att_paths = [a["path"] for r in records for a in r["_atts"] if a.get("path")]
        fingerprint, hashed = write_integrity(out, archive_dir, b, sources, att_paths)
        if hashed:
            log(f"  Fingerprinted {hashed:,} new attachment(s).")
    except OSError as e:
        warnings.append(f"Could not write {INTEGRITY_FILE}: {e}")
    summary["integrity_sha256"] = fingerprint
    archive.record_run(out.name.replace("Messages_", ""), summary)
    try:
        build_history_page(archive_dir, archive, out.parent)
        build_evidence_page(archive_dir, archive, out.parent, args.keep_days)
    except OSError as e:
        log(f"  ! Could not update the export history page: {e}")

    log(f"Done: {len(records)} messages in {len(conv_rows)} conversations, {copied_atts} attachments copied.")
    for w in warnings:
        log(f"  ! {w}")
    if fingerprint:
        log(f"Fingerprint of this run ({out / INTEGRITY_FILE}): {fingerprint}")
    log(f"Open: {archive_dir / 'index.html'}")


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
    p.add_argument("--no-thumbnails", action="store_true",
                   help="Don't make JPEG thumbnails for HEIC photos (only used if pillow-heif is installed)")
    p.add_argument("--list-backups", action="store_true", help="List backups found and exit")
    p.add_argument("--verify", metavar="FOLDER",
                   help="Check a Messages_* folder against its integrity.json fingerprints, then exit")
    p.add_argument("--categories", default=str(Path(__file__).resolve().parent / "conversation_categories.csv"),
                   help="CSV of category overrides (columns: match, category). Default: next to this script")
    p.add_argument("--no-compare", action="store_true", help="Don't compare with the previous export")
    p.add_argument("--keep-days", type=int, default=30,
                   help="Delete daily Messages_* folders older than this many days (default 30; 0 = keep all). "
                        "The newest 5 are always kept, and the archive keeps every message.")
    p.add_argument("--check-update", action="store_true",
                   help="Check GitHub for a newer version, list what's new, and offer to run the installer. "
                        "The app never checks by itself.")
    p.add_argument("--scheduled", action="store_true",
                   help="Used by the .bat when run from Task Scheduler (no pause at the end)")
    args = p.parse_args()
    if args.check_update:
        sys.exit(check_update_cli())
    if args.verify:
        sys.exit(0 if verify_folder(args.verify) else 1)
    run_export(args)


if __name__ == "__main__":
    main()
