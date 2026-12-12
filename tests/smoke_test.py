#!/usr/bin/env python3
"""
End-to-end check of export_iphone_messages.py against a fake backup (no real data needed).

    python tests/smoke_test.py

Runs two exports (before / after) into tests/_work and checks the outputs.
Exit code 0 = all checks passed.
"""
import csv
import os
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WORK = HERE / "_work"
sys.path.insert(0, str(HERE))
import make_mock_backup  # noqa: E402

failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def run(backup, out_root, *extra):
    cmd = [sys.executable, str(REPO / "export_iphone_messages.py"), "--backup", str(backup),
           "--output-root", str(out_root), "--categories", str(WORK / "categories.csv"), *extra]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    print(res.stdout)
    if res.returncode != 0:
        print(res.stderr)
        sys.exit("export failed")
    return sorted(out_root.glob("Messages_*"))[-1]


def read_csv(p):
    with open(p, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    (WORK / "categories.csv").write_text("match,category\n+18885550123,people\n", encoding="utf-8")
    backups, exports = WORK / "backup", WORK / "exports"

    print("== run 1 (before)")
    backup = make_mock_backup.build(backups, "before")
    first = run(backup, exports)
    archive = exports / "Archive"
    msgs = read_csv(first / "messages.csv")
    convs = {c["conversation"]: c for c in read_csv(archive / "conversations.csv")}
    by_guid = {m["guid"]: m for m in msgs}

    check(by_guid["g2"]["text"] == "Text kept only in attributedBody", "text decoded from attributedBody")
    check(by_guid["g1"]["sender"] == "Alex Rivera", "contact name resolved")
    check("Loved" in by_guid["g1"]["reactions"], "tapback applied to its target")
    check(by_guid["g7"]["reply_to"].startswith("New phone"), "reply linked to original")
    check(by_guid["g5"]["edited"] == "yes", "edited flag")
    check(re.fullmatch(r"\S+ \S+: Edited mesage \| \S+ \S+: Edited message, take 2", by_guid["g5"]["earlier_text"]),
          "earlier text of an edited message decoded from message_summary_info")
    edits = read_csv(archive / "edits.csv")
    check(len(edits) == 1 and edits[0]["original_text"] == "Edited mesage" and edits[0]["edits"] == "2"
          and edits[0]["text_now"] == "Edited message" and "take 2" in edits[0]["versions_between"],
          "edited-messages report lists original, in-between and current text")
    alex_page = (archive / convs["Alex Rivera"]["file"]).read_text(encoding="utf-8")
    check("Edited 2 times" in alex_page and "Edited mesage" in alex_page, "transcript shows earlier text of an edit")
    check("edits.html" in (archive / "index.html").read_text(encoding="utf-8"), "edited-messages report linked from the index")
    sd = (archive / "search_data.js").read_text(encoding="utf-8")
    smsgs = json.loads(sd.split("window.MSGS=", 1)[1].rstrip().rstrip(";"))
    g5 = next(m for m in smsgs if m[5] == "gg5")
    check(g5[8] and g5[8][0][1] == "Edited mesage", "search data carries earlier versions of edited messages")
    sp = (archive / "search.html").read_text(encoding="utf-8")
    check("<option value='word' selected>Whole words</option>" in sp and "value='re'" in sp,
          "search offers whole words (default), anywhere in a word, and regular expressions")
    for page in [archive / "index.html", archive / "search.html", archive / "search_help.html", archive / "contacts.html",
                 archive / "evidence.html", archive / convs["Alex Rivera"]["file"], first / "whats_new.html", first / "index.html"]:
        t = page.read_text(encoding="utf-8")
        check("<nav class='side'>" in t and "Reports: " not in t, f"left-side panel replaces the old header on {page.name}")
        check("rel='icon'" in t and "data:image/svg+xml" in t and "class=logo" in t, f"logo and tab icon on {page.name}")
    ap = (archive / "activity.html").read_text(encoding="utf-8")
    act = json.loads(ap.split("window.ACT=", 1)[1].split(";</script>", 1)[0])
    check(sum(x[2] + x[3] for x in act["d"]) == sum(x[2] + x[3] for x in act["m"]),
          "activity per-day counts add up to the monthly counts")
    check("searchURL({wd:" in ap and "searchURL({from:iso,to:iso})" in ap, "heatmap squares and days link to Search")
    check("['conv', 'from', 'to'].forEach" in sp and "WD !== null && wdOf(m) !== WD" in sp,
          "search accepts conversation, dates, weekday and hour from the link")
    sys.path.insert(0, str(REPO))
    import export_iphone_messages as xe
    long_conv = [{"date_local": f"20{20 + i // 120}-{1 + (i // 10) % 12:02d}-{1 + i % 28:02d} 10:00:00"} for i in range(300)]
    tl = xe.timeline_panel(long_conv)
    check("<aside class='tl'" in tl and "data-m='2020-01'" in tl and "href='#d2020-01-01'" in tl and "id='tljump'" in tl,
          "long conversations get a date panel with months that link to their first day")
    check(xe.timeline_panel(long_conv[:20]) == "", "short conversations get no date panel")
    check("id='d2024-01-05'" in (archive / convs["Alex Rivera"]["file"]).read_text(encoding="utf-8"),
          "day headings in transcripts have ids the date panel can jump to")
    alex = (archive / convs["Alex Rivera"]["file"]).read_text(encoding="utf-8")
    check("<div class='day' id='d2024-01-05'></div><div class='dh'>Fri 2024-01-05</div>" in alex
          and ".dh{position:sticky" in alex and ".day{" in alex and "position:sticky" not in alex.split(".day{")[1].split("}")[0],
          "the date label (with weekday) sticks at the top; the jump target is a separate, non-sticky element")
    check(xe.day_label("2024-02-10") == "Sat 2024-02-10" and xe.day_label("") == "", "day labels add the weekday")
    check("EXACT[cv] ? c[0].toLowerCase() !== cv" in sp, "a full conversation name in Search matches only that conversation")
    hp = (archive / "search_help.html").read_text(encoding="utf-8")
    check("search_help.html" in sp and "Try it" in hp and "mode=re" in hp, "search help page with Try it examples, linked from search")
    g10 = next(m for m in smsgs if m[5] == "gg10")                # its photo is only in iCloud
    check(g10[7] and g10[7][0][2] == "c" and g10[7][0][3] == "IMG_0002.HEIC",
          "search shows an iCloud tile for an attachment that isn't in the backup")
    g3 = next(m for m in smsgs if m[5] == "gg3")
    check(g3[7] and g3[7][0][1].startswith("attachments/") and (archive / g3[7][0][1]).exists(),
          "search data carries a working image preview for saved photos")
    sys.path.insert(0, str(REPO))
    import export_iphone_messages as xe
    check(xe.decode_edit_history(b"not a plist") == [] and xe.decode_edit_history(None) == [],
          "an unreadable edit history is ignored, not a crash")
    check(by_guid["g8"]["effect"] == "Confetti", "message effect")
    check(by_guid["g11"]["date_local"].startswith("2024-06-02"), "placeholder date recovered from join date")
    check("g22" not in by_guid, "empty stub row skipped")
    check(by_guid["g14"]["text"] == "[Google Maps message]", "app message labelled")
    check(by_guid["g3"]["attachments"].startswith("../Archive/attachments/"), "attachment path points into the archive")
    check((first / by_guid["g3"]["attachments"]).exists(), "attachment file stored in the archive")
    check(not (first / "attachments").exists() and not (first / "conversations").exists(),
          "daily export folder is lightweight (no attachments/transcripts)")
    check("not in backup" in by_guid["g10"]["attachments"], "missing attachment reported")
    check(by_guid["g12"]["conversation"] == by_guid["g13"]["conversation"] == "Jordan Park",
          "two spellings of one number merged into one conversation")
    check(by_guid["g6"]["conversation"] == by_guid["g1"]["conversation"] == "Alex Rivera",
          "same contact's two numbers merged")
    check(by_guid["g6"]["contact_number"] == "+12815550102", "contact_number per message")
    files = [c["file"] for c in convs.values()]
    check(len(files) == len(set(f.lower() for f in files)), "conversation file names are unique")
    cat = {k: v["category"] for k, v in convs.items()}
    check(cat.get("55555") == "automated", "short code -> automated")
    check(cat.get("ACME-ALERT") == "automated", "sender ID -> automated")
    check(cat.get("+18885550123") == "people", "override file moves toll-free number to people")
    check(cat.get("900080001234") == "automated", "carrier number -> automated")
    check(cat.get("Home Alarm") == "automated", "12-digit system number saved as a contact -> automated")
    check(cat.get("prize@spam.example") == "automated", "unknown email never replied -> automated")
    check(cat.get("Alex Rivera") == "people" and cat.get("Family") == "people", "people stay people")
    page = (archive / convs["Alex Rivera"]["file"]).read_text(encoding="utf-8")
    check("Number changed" in page, "number-change divider shown")
    check("id='gg1'" in page, "message anchors (by guid) present for search links")
    for name in ("index.html", "search.html", "search_data.js", "archive.db", "messages.csv"):
        check((archive / name).exists(), f"Archive/{name} written")
    for name in ("index.html", "whats_new.html", "messages.csv", "export_summary.json", "raw/sms.db"):
        check((first / name).exists(), f"daily {name} written")
    check((exports / "index.html").exists(), "exports/index.html opens the archive")
    check("First export" in (archive / "index.html").read_text(encoding="utf-8"), "first run says nothing to compare")

    print("== run 2 (after)")
    conv_dir = archive / "conversations"
    conv_inode = conv_dir.stat().st_ino
    (conv_dir / "Old renamed conversation.html").write_text("stale", encoding="utf-8")
    time.sleep(1.1)   # export folders are stamped to the second
    backup = make_mock_backup.build(backups, "after")
    second = run(backup, exports)
    check(conv_dir.stat().st_ino == conv_inode, "Archive/conversations folder is reused, never deleted (Windows locks)")
    check(not (conv_dir / "Old renamed conversation.html").exists(), "pages for conversations that no longer exist are removed")
    summary = json.loads((second / "export_summary.json").read_text(encoding="utf-8"))["whats_new"]
    print("  whats_new:", summary)
    check(summary.get("compared_with") == first.name, "compared with the previous export")
    check(summary.get("new_messages") == 4, "4 new messages")
    check(summary.get("new_conversations") == 1, "1 new conversation")
    check(summary.get("number_changes") == 1, "1 number change")
    check(summary.get("new_numbers") == 2, "2 new numbers")
    check(summary.get("no_longer_on_phone") == 1, "1 message no longer on the phone")
    changes = read_csv(second / "whats_new.csv")
    check(any(r["change"] == "number change" and r["contact_number"] == "+12815550103" for r in changes),
          "number change listed in whats_new.csv")
    alex = next(c for c in read_csv(archive / "conversations.csv") if c["conversation"] == "Alex Rivera")
    alex_page = (archive / alex["file"]).read_text(encoding="utf-8")
    check("class='newtag'>NEW" in alex_page, "new messages tagged in transcript")

    arch = {m["guid"]: m for m in read_csv(archive / "messages.csv")}
    check(len(arch) == 27, f"archive keeps all 27 messages ever seen (got {len(arch)})")
    check(arch["g23"]["on_phone"] == "no" and arch["g23"]["removed_from_phone_by"],
          "message deleted on the phone is kept and marked")
    check(arch["g30"]["first_seen_export"] == second.name.replace("Messages_", ""), "first_seen_export recorded")
    fam = next(c for c in read_csv(archive / "conversations.csv") if c["conversation"] == "Family")
    check("no longer on phone" in (archive / fam["file"]).read_text(encoding="utf-8"), "removed label in transcript")
    check(len(read_csv(second / "messages.csv")) == 26, "daily messages.csv holds only what is on the phone now")
    check(fam["not_on_phone"] == "1", "conversation counts messages no longer on the phone")
    check("gg23" in (archive / "search_data.js").read_text(encoding="utf-8"), "removed message still searchable")

    nums = read_csv(archive / "numbers.csv")
    alex_nums = [r for r in nums if r["contact"] == "Alex Rivera"]
    check(len(alex_nums) == 3, f"number history lists Alex's 3 numbers (got {len(alex_nums)})")
    cur = [r for r in alex_nums if r["status"] == "current"]
    check(len(cur) == 1 and cur[0]["number"] == "+1 (281) 555-0103", "newest number marked current")
    check(all(r["contact"] not in ("55555", "ACME-ALERT") for r in nums), "automated senders left out of number history")
    shared = read_csv(archive / "shared_numbers.csv")
    check(any("Alex Rivera" in r["saved_on"] and "Rivera Home" in r["saved_on"] for r in shared),
          "number saved on two contact cards is flagged")
    people = {r["contact"]: r for r in read_csv(archive / "contacts.csv")}
    a = people.get("Alex Rivera", {})
    check(a.get("messages") == "8" and a.get("sent") == "3", f"contact summary counts Alex's 1:1 messages ({a.get('messages')})")
    check(a.get("your_typical_reply") == "60 min" and a.get("their_typical_reply") == "",
          f"reply time: 1 h for you, none for Alex (gaps over 8 h start a new conversation) ({a.get('your_typical_reply')!r})")
    check(a.get("you_start_pct") not in (None, ""), "conversation starter share computed")
    check(a.get("group_messages_from_them") == "3", "messages in group chats counted")
    check("Family" not in people and "55555" not in people, "groups and automated senders excluded from contact summary")
    check(people.get("Jordan Park", {}).get("days_since_last") not in (None, "", "0"), "days since last message computed")
    quiet = (archive / "quiet.html").read_text(encoding="utf-8")
    check("Jordan Park" in quiet and "data-days=" in quiet, "quiet page lists contacts with silence length")
    check("Home Alarm" not in people, "system numbers saved as contacts stay out of the contact summary")
    idx = (archive / "index.html").read_text(encoding="utf-8")
    check(all(f in idx for f in ("numbers.html", "contacts.html", "quiet.html", "activity.html")), "reports linked from the index")
    monthly = read_csv(archive / "activity.csv")
    n_people = sum(1 for m in arch.values() if m["category"] == "people" and not m["event"])
    check(sum(int(r["people_sent"]) + int(r["people_received"]) for r in monthly) == n_people,
          f"activity.csv people totals match the archive ({n_people})")
    check(monthly[0]["month"] < monthly[-1]["month"] and len({r["month"] for r in monthly}) == len(monthly),
          "activity.csv has one row per month, in order")

    hist = read_csv(archive / "history.csv")
    check(len(hist) == 2 and hist[0]["folder"] == second.name and hist[1]["folder"] == first.name,
          "export history lists both runs, newest first")
    check(hist[0]["new_messages"] == "4" and hist[0]["status"] == "ok", "history shows the run's new-message count")
    hpage = (archive / "history.html").read_text(encoding="utf-8")
    check(f"../{second.name}/whats_new.html" in hpage and f"../{first.name}/index.html" in hpage,
          "history links to each run's folder and what's new")

    atts = read_csv(archive / "attachments.csv")
    check(len(atts) == 6, f"attachment index lists all 6 attachments (got {len(atts)})")
    try:
        import pillow_heif  # noqa: F401
        has_heif = True
    except ImportError:
        has_heif = False
    heic = next(r for r in atts if r["file_name"] == "IMG_0005.HEIC")
    thumb = archive / ("thumbs/" + heic["archive_path"].split("/", 1)[1] + ".jpg")
    summ2 = json.loads((second / "export_summary.json").read_text(encoding="utf-8"))
    raw_csv = (second / "messages.csv").read_text(encoding="utf-8-sig")
    recs = read_csv(second / "messages.csv")
    multi = [m for m in recs if "\n\n" in m["text"]]
    check(len(recs) == summ2["messages_exported"] and multi and '"saved"' in multi[0]["text"]
          and len(raw_csv.splitlines()) > len(recs) + 1,
          "messages.csv: one record per message even when a message spans several lines (count records, not lines)")
    ev = (second.parent / "Archive" / "evidence.html").read_text(encoding="utf-8")
    ev1 = " ".join(ev.split())
    check("one record each" in ev1 and "Don't count lines" in ev1,
          "Legal use guide says one record per message and how to count them")
    if has_heif:
        check(thumb.exists(), "HEIC photo gets a JPEG thumbnail (pillow-heif installed)")
        check(thumb.read_bytes()[:2] == b"\xff\xd8", "thumbnail is a real JPEG")
        jordan = next(c for c in read_csv(archive / "conversations.csv") if c["conversation"] == "Jordan Park")
        check(thumb.name in (archive / jordan["file"]).read_text(encoding="utf-8"), "transcript shows the HEIC thumbnail")
        check(thumb.name in (archive / "attachments.html").read_text(encoding="utf-8"), "attachments page uses the thumbnail")
        check(any("could not be turned into a thumbnail" in w for w in summ2["warnings"]),
              "a damaged HEIC becomes a warning, not a crash")
        check(summ2["reports"]["thumbnails"]["thumbnails_made"] == 0, "thumbnails are made once and reused on later runs")
    # installed-but-blocked (Smart App Control): a load failure must be reported, not crash the run
    import builtins
    real_import = builtins.__import__
    def blocked(name, *a, **k):
        if name == "pillow_heif":
            raise ImportError("DLL load failed while importing _pillow_heif: An Application Control policy has blocked this file.")
        return real_import(name, *a, **k)
    sys.path.insert(0, str(REPO))
    import export_iphone_messages as exp
    builtins.__import__ = blocked
    try:
        st = exp.make_thumbnails(WORK / "nothumbs_site", [{"_atts": [{"path": "attachments/x/a.HEIC"}]}])
    finally:
        builtins.__import__ = real_import
    # converters are tried in order: a failing one (e.g. Windows without the HEIF codec) falls back to the next
    site2 = WORK / "fallback_site"
    (site2 / "attachments/x").mkdir(parents=True)
    (site2 / "attachments/x/a.HEIC").write_bytes(b"x")
    def failing(src, dest):
        raise OSError("component not found")
    def working(src, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\xff\xd8")
    recs2 = [{"_atts": [{"path": "attachments/x/a.HEIC"}]}]
    st2 = exp.make_thumbnails(site2, recs2, converters=([("Windows", failing), ("pillow-heif", working)], []))
    check(st2["made_by"] == {"pillow-heif": 1} and recs2[0]["_atts"][0]["thumb"] == "thumbs/x/a.HEIC.jpg",
          "a thumbnail method that fails falls back to the next one")
    recs3 = [{"_atts": [{"path": "attachments/x/b.HEIC"}]}]
    st3 = exp.make_thumbnails(site2, recs3, converters=([("Windows", failing)], []))
    check(st3["thumbnail_failures"] == 1 and "component not found" in st3["last_error"],
          "when every method fails the reason is kept for the warning")
    if has_heif:
        check("Application Control" in st["load_error"] and not st["available"],
              "pillow-heif blocked from loading is reported as blocked, not as 'not installed'")
    else:
        print("  (pillow-heif not installed: thumbnail checks skipped; run continued without it)")
        check(not thumb.exists(), "no thumbnails without pillow-heif, and no crash")
    types = {r["file_name"].rsplit(".", 1)[-1].lower(): r["type"] for r in atts}
    check(types.get("mov") == "Video" and types.get("pluginpayloadattachment") == "Link preview",
          f"video and link-preview types detected ({types})")
    st = {r["file_name"]: r for r in atts}
    check(st.get("IMG_0001.JPG", {}).get("status") == "saved in archive" and
          (archive / st["IMG_0001.JPG"]["archive_path"]).exists(), "saved attachment linked to its archive file")
    check(st.get("IMG_0002.HEIC", {}).get("status") == "only in iCloud", "missing attachment marked iCloud-only")
    check(st.get("IMG_0001.JPG", {}).get("type") == "Photo", "attachment type detected")
    links = read_csv(archive / "links.csv")
    lk = {r["url"]: r for r in links}
    check("https://www.example.com/cake?serves=8" in lk, "link found, trailing punctuation removed")
    check(lk.get("https://www.example.com/cake?serves=8", {}).get("website") == "example.com", "website from link")
    check(lk.get("https://prize.example/win", {}).get("category") == "automated", "links keep their conversation's category")
    sp = {r["sender"]: r for r in read_csv(archive / "spam.csv")}
    check("prize@spam.example" in sp and int(sp["prize@spam.example"]["score"]) >= 4,
          "unknown email with a link scores high as possible spam")
    check(not any(k in sp for k in ("55555", "ACME-ALERT", "Alex Rivera", "Jordan Park", "Family")),
          "short codes, sender IDs, contacts and groups are not spam candidates")
    check("+1 (936) 555-0177" in sp, "unknown never-answered number listed")
    for page in ("attachments.html", "links.html", "spam.html"):
        check(page in (archive / "index.html").read_text(encoding="utf-8"), f"{page} linked from the index")

    print("== run 3 (archive deleted -> rebuilt from earlier export folders)")
    shutil.rmtree(archive / "conversations")
    (archive / "archive.db").unlink()
    time.sleep(1.1)
    third = run(backup, exports)
    arch = {m["guid"]: m for m in read_csv(archive / "messages.csv")}
    check(len(arch) == 27, f"rebuilt archive has all 27 messages (got {len(arch)})")
    check(arch["g23"]["on_phone"] == "no", "rebuilt archive still marks the deleted message")
    check(arch["g1"]["first_seen_export"] == first.name.replace("Messages_", ""), "rebuilt archive keeps first-seen dates")
    check(arch["g3"]["attachments"].startswith("attachments/"), "rebuilt archive keeps attachment paths")
    check(json.loads((third / "export_summary.json").read_text(encoding="utf-8"))["whats_new"]["new_messages"] == 0,
          "third run with unchanged phone reports no new messages")

    print("== run 4 (fresh folder holding one export made by an early script version)")
    legacy_root = WORK / "legacy_exports"
    legacy = legacy_root / "Messages_2026-01-01_120000"
    legacy.mkdir(parents=True)
    old_rows = read_csv(first / "messages.csv")
    for row in old_rows:                      # early versions: photos inside the export folder, fewer columns
        if row["attachments"].startswith("../Archive/"):
            rel = row["attachments"][len("../Archive/"):]
            (legacy / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(archive / rel, legacy / rel)
            row["attachments"] = rel
        row.pop("contact_number", None)
        row.pop("category", None)
    old_rows.append(dict(old_rows[0], guid="stub-1", date_local="1708-09-21 19:12:43", text="", attachments="",
                         event=""))
    with open(legacy / "messages.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(old_rows[0]))
        w.writeheader()
        w.writerows(old_rows)
    run(backup, legacy_root)
    larch = {m["guid"]: m for m in read_csv(legacy_root / "Archive" / "messages.csv")}
    check("stub-1" not in larch, "placeholder rows from early versions are not imported")
    check(larch["g23"]["on_phone"] == "no", "message only in the legacy export is kept and marked")
    check((legacy_root / "Archive" / larch["g3"]["attachments"]).exists(), "legacy attachment copied into the archive")
    check(larch["g1"]["first_seen_export"] == "2026-01-01_120000", "legacy export sets first-seen date")

    print("== run 5 (cleanup of daily folders older than 30 days)")
    src_csv = second / "messages.csv"
    olds = []
    for day in range(1, 9):                                   # 8 old folders, all messages in the archive
        d = exports / f"Messages_2020-01-0{day}_120000"
        d.mkdir()
        shutil.copy2(src_csv, d / "messages.csv")
        olds.append(d)
    odd = exports / "Messages_2019-06-01_120000"              # holds a message the archive doesn't have
    odd.mkdir()
    rows = read_csv(src_csv)
    rows.append(dict(rows[0], guid="only-here", text="not in the archive"))
    with open(odd / "messages.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (exports / "Notes").mkdir()                               # unrelated folder must be left alone
    kept = exports / "Messages_2019-01-01_120000"             # old, but marked KEEP (e.g. evidence)
    kept.mkdir()
    shutil.copy2(src_csv, kept / "messages.csv")
    (kept / "KEEP.txt").write_text("", encoding="utf-8")    # Explorer's New > Text Document adds .txt
    time.sleep(1.1)
    fifth = run(backup, exports)
    summ = json.loads((fifth / "export_summary.json").read_text(encoding="utf-8"))
    left = sorted(d.name for d in exports.iterdir() if d.is_dir())
    print("  folders now:", left)
    check(len(summ["old_daily_folders_deleted"]) == 7, f"7 old folders deleted (got {len(summ['old_daily_folders_deleted'])})")
    check(olds[-1].exists(), "newest 5 daily folders always kept, even if old")
    check(odd.exists(), "folder with a message missing from the archive is kept")
    check(kept.exists(), "a daily folder containing a KEEP (or KEEP.txt) file is never cleaned up")
    ev = (archive / "evidence.html").read_text(encoding="utf-8")
    check("Using your exports as evidence" in ev and fifth.name.replace("Messages_", "") in ev, "legal use guide lists the runs")
    fp5 = hashlib.sha256((fifth / "integrity.json").read_bytes()).hexdigest()
    check(fp5 in ev and "--verify" in ev and "mailto:" in ev, "guide shows each fingerprint, a check command and an email link")
    check("evidence.html" in (archive / "index.html").read_text(encoding="utf-8"), "guide linked from the index")
    check(any("only-here" not in w and "not in the archive" in w for w in summ["warnings"]), "kept folder reported")
    check((exports / "Notes").exists() and (exports / "Archive").exists(), "archive and other folders untouched")
    check(fifth.exists() and third.exists(), "recent daily folders kept")
    hist = {r["folder"]: r for r in read_csv(archive / "history.csv")}
    check(hist.get(first.name, {}).get("status") == "ok", "runs from before cleanup still listed")
    check(all(hist.get(d.name, {}).get("status") == "folder cleaned up"
              for d in olds[:-1] if not d.exists()), "cleaned-up folders stay in the history, marked")
    check(hist.get(fifth.name, {}).get("new_messages") == "0", "run with nothing new shows 0")
    check("no new messages" in (archive / "index.html").read_text(encoding="utf-8"),
          "index banner says 'no new messages' when nothing changed")

    print("== integrity fingerprints")
    def sha(p):
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    man = json.loads((second / "integrity.json").read_text(encoding="utf-8"))
    listed = {f["file"]: f for f in man["run_folder_files"]}
    check({"messages.csv", "raw/sms.db", "export_summary.json"} <= set(listed), "integrity.json lists the run's files")
    check(all(sha(second / f) == v["sha256"] for f, v in listed.items()), "every recorded fingerprint is correct")
    check(man["raw_copies"].get("raw/sms.db") == "identical to the backup file", "raw sms.db copy matches the backup file")
    check(any(s["role"] == "Manifest.db" for s in man["backup_source_files"]), "backup files that were read are fingerprinted")
    check(man["archive_attachments"] and all(sha((second / a["file"]).resolve()) == a["sha256"]
                                             for a in man["archive_attachments"]), "the run's archive attachments are fingerprinted")
    check(man["tool"]["sha256"] == sha(REPO / "export_iphone_messages.py"), "the script's own fingerprint is recorded")
    hist = {r["folder"]: r for r in read_csv(archive / "history.csv")}
    check(hist[second.name]["integrity_sha256"] == sha(second / "integrity.json"),
          "export history records the fingerprint of integrity.json")
    ah = read_csv(archive / "attachment_hashes.csv")
    check(len(ah) == len({r["path"] for r in ah}) and ah, "attachment fingerprints are kept once each")
    def verify(folder):
        return subprocess.run([sys.executable, str(REPO / "export_iphone_messages.py"), "--verify", str(folder)],
                              capture_output=True, text=True, encoding="utf-8")
    res = verify(second)
    check(res.returncode == 0 and "every file matches" in res.stdout, "--verify passes on an untouched run folder")
    tamper = exports / "Messages_2000-01-01_000000"            # a copy, so the real folders stay untouched
    shutil.copytree(second, tamper)
    (tamper / "messages.csv").write_text((tamper / "messages.csv").read_text(encoding="utf-8-sig") + "x\n", encoding="utf-8")
    (tamper / "whats_new.csv").unlink()
    res = verify(tamper)
    check(res.returncode == 1 and "CHANGED  messages.csv" in res.stdout and "MISSING  whats_new.csv" in res.stdout,
          "--verify reports a changed file and a missing file")
    shutil.rmtree(tamper)
    check(verify(WORK).returncode == 1, "--verify on a folder without integrity.json fails clearly")

    print("== encrypted backup")
    import plistlib
    enc = WORK / "encrypted_backup" / backup.name
    shutil.copytree(backup, enc)
    mp = enc / "Manifest.plist"
    man_pl = plistlib.loads(mp.read_bytes()) if mp.exists() else {}
    man_pl["IsEncrypted"] = True
    mp.write_bytes(plistlib.dumps(man_pl))
    before_db = (archive / "archive.db").read_bytes()
    res = subprocess.run([sys.executable, str(REPO / "export_iphone_messages.py"), "--backup", str(enc),
                          "--output-root", str(exports)], capture_output=True, text=True, encoding="utf-8")
    check(res.returncode != 0 and "#encrypted-backups" in res.stderr and "archive is safe" in res.stderr,
          "an encrypted backup stops with a clear message that points to the README")
    check((archive / "archive.db").read_bytes() == before_db, "an encrypted backup leaves the archive untouched")
    for d in sorted(exports.glob("Messages_*")):            # the stopped run's empty folder isn't a real export
        if not (d / "export_summary.json").exists() and not (d / "messages.csv").exists():
            shutil.rmtree(d)

    print("== installers")
    ps1 = (REPO / "install.ps1").read_text(encoding="utf-8")
    check(all(ord(c) < 128 for c in ps1), "install.ps1 is plain ASCII (Windows PowerShell 5.1 reads it safely)")
    names = re.search(r"\$Files\s*=\s*@\(([^)]*)\)", ps1).group(1)
    for f in re.findall(r"'([^']+)'", names):
        check((REPO / ("docs/images/" + f if f == "logo.ico" else f)).exists(), f"install.ps1 downloads {f}, which exists")
    sh_files = re.search(r'FILES="([^"]+)"', (REPO / "install.sh").read_text(encoding="utf-8")).group(1).split()
    check(all((REPO / f).exists() for f in sh_files), "install.sh downloads files that exist")
    lb = subprocess.run([sys.executable, str(REPO / "export_iphone_messages.py"), "--list-backups", "--backup",
                         str(backup)], capture_output=True, text=True, encoding="utf-8").stdout
    check("unencrypted" in lb, "--list-backups says 'unencrypted', which install.ps1 looks for")
    inst = WORK / "installed"
    env = dict(os.environ, EXPORT_IPHONE_RAW=REPO.as_uri(), EXPORT_IPHONE_DIR=str(inst), EXPORT_IPHONE_YES="n")
    res = subprocess.run(["sh", str(REPO / "install.sh")], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    check(res.returncode == 0 and (inst / "export_iphone_messages.py").exists()
          and os.access(inst / "export_iphone_messages.sh", os.X_OK), "install.sh installs the script")

    cl = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    check("## Unreleased" in cl and re.search(r"^## v\d+\.\d+\.\d+ \(\d{4}-\d\d-\d\d\)$", cl, re.M)
          and "CHANGELOG.md" in (REPO / "README.md").read_text(encoding="utf-8"),
          "CHANGELOG.md has an Unreleased section and dated versions, and the README links to it")

    print("== imported messages (Imported_*/messages.jsonl, e.g. an old Android phone)")
    imp_root = WORK / "imported_exports"
    imp_dir = imp_root / "Imported_Test"
    imp_dir.mkdir(parents=True)
    base = {"message_id": 0, "category": "", "chat_id": "", "chat_identifier": "", "subject": "", "event": "",
            "attachments": "", "_atts": [], "reactions": "", "reply_to": "", "_reply_guid": None, "edited": "",
            "earlier_text": "", "_edits": [], "unsent": "", "recently_deleted": "", "read_at_local": "",
            "delivered_at_local": "", "effect": "", "app_or_link_type": "", "audio_message": "",
            "_imported": "Test import"}
    imported = [dict(base, guid="imp1", date_local="2019-03-01 10:00:00", date_utc="2019-03-01T16:00:00Z",
                     conversation="+12815550101", sender="+12815550101", sender_handle="+12815550101",
                     contact_number="+12815550101", direction="received", service="Android SMS",
                     text="Old Android text", _chat_members=[["+12815550101", "+12815550101"]]),
                dict(base, guid="imp2", date_local="2019-03-02 10:00:00", date_utc="2019-03-02T16:00:00Z",
                     conversation="x", sender="Me", sender_handle="", contact_number="", direction="sent",
                     service="Android MMS", text="Old group text",
                     _chat_members=[["", "+12815550101"], ["", "+19365550177"]])]
    (imp_dir / "messages.jsonl").write_text("".join(json.dumps(r) + "\n" for r in imported), encoding="utf-8")
    run(backup, imp_root)
    imp_arch = imp_root / "Archive"
    arch = {m["guid"]: m for m in read_csv(imp_arch / "messages.csv")}
    check("imp1" in arch and arch["imp1"]["conversation"] == "Alex Rivera" and arch["imp1"]["sender"] == "Alex Rivera",
          "imported messages are named from the current contacts and join the existing conversation")
    check(arch.get("imp2", {}).get("conversation") == "+19365550177, Alex Rivera", "imported group named like the phone's groups")
    check(arch["imp1"]["on_phone"] == "" and arch["imp1"]["service"] == "Android SMS",
          "imported messages keep their own service label and are not called 'on the phone' or removed")
    check("Old Android text" in (imp_arch / "conversations" / "Alex Rivera.html").read_text(encoding="utf-8"),
          "imported message appears in the transcript")
    check(".sent.MMS .b" in (imp_arch / "conversations" / "Alex Rivera.html").read_text(encoding="utf-8"),
          "sent MMS bubbles are green like SMS")
    time.sleep(1.1)
    run(backup, imp_root)
    on = dict(sqlite3.connect(str(imp_arch / "archive.db")).execute(
        "SELECT guid, on_phone FROM messages WHERE guid IN ('imp1','imp2')").fetchall())
    check(on == {"imp1": 1, "imp2": 1}, "a later export never marks imported messages as no longer on the phone")
    (imp_arch / "archive.db").unlink()
    time.sleep(1.1)
    run(backup, imp_root)
    arch = {m["guid"]: m for m in read_csv(imp_arch / "messages.csv")}
    check("imp1" in arch and "imp2" in arch and arch["imp1"]["conversation"] == "Alex Rivera",
          "imported messages come back when the archive is rebuilt")
    check((imp_dir / "messages.jsonl").exists(), "the Imported_ folder is never cleaned up")

    print("== website pages (Guide and What's new, made from README.md and CHANGELOG.md)")
    site = subprocess.run([sys.executable, str(REPO / "tests" / "make_site_pages.py"), "--check"],
                          capture_output=True, text=True)
    check(site.returncode == 0, "docs/guide.html and docs/changes.html are up to date and every website link works "
                                "(else run python tests/make_site_pages.py)" + ("\n" + site.stdout if site.returncode else ""))
    hp = (archive / "help.html").read_text(encoding="utf-8")
    check("<a href='help.html'>Help</a>" in (archive / "index.html").read_text(encoding="utf-8")
          and "id='helpSearch'" in hp and "id='helpBody'" in hp and 'id="encrypted-backups"' in hp
          and "<img src=\"images/" not in hp and "loadHelp" not in hp and "helpResults" in hp,
          "the archive has a Help page in the sidebar with the guide's text (no screenshots) and a search box")
    guide = (REPO / "docs" / "guide.html").read_text(encoding="utf-8")
    check(xe.HELP_SEARCH_JS.strip() in guide and 'id="helpSearch"' in guide and 'id="helpBody"' in guide,
          "the website Guide uses the same Help search as the archive")
    check("function terms(" in xe.HELP_SEARCH_JS and "t.prefix" in xe.HELP_SEARCH_JS,
          "Help search matches the word still being typed as the start of a word")
    sm = (REPO / "docs" / "sitemap.xml").read_text(encoding="utf-8")
    pages_on_site = sorted(p.name for p in (REPO / "docs").glob("*.html"))
    check(all(("exportiphonemessages.org/" + ("" if p == "index.html" else p) + "<") in sm for p in pages_on_site)
          and "Sitemap: https://exportiphonemessages.org/sitemap.xml" in (REPO / "docs" / "robots.txt").read_text(encoding="utf-8"),
          "sitemap.xml lists every website page, and robots.txt points to it")
    idx = (REPO / "docs" / "index.html").read_text(encoding="utf-8")
    gh = re.findall(r'href="(https://github\.com/leducjjr/export-iphone-messages[^"]*)"', idx)
    check(all(re.search(r"/(discussions|issues|blob/main/(LICENSE|install\.ps1|install\.sh))|export-iphone-messages$", u)
              for u in gh) and "guide.html#" in idx and 'href="changes.html"' in idx,
          "the website links to its own Guide and What's new pages, and to GitHub only for Issues, Discussions, "
          "the license, the installers and the repo itself")

    print("== check for updates (only when asked; a fake GitHub folder stands in for the real one)")
    up = (archive / "updates.html").read_text(encoding="utf-8")
    check("<a href='updates.html'>Check for updates</a>" in up and f"data-fp='{xe.program_fingerprint()}'" in up
          and "id='updCheck'" in up and "never checks for updates by itself" in up
          and json.loads(re.search(r"<script type='application/json' id='known'>(.*?)</script>", up).group(1)) == xe.KNOWN_CHANGES,
          "the archive has a Check for updates page that only checks when its button is clicked")
    fake = WORK / "fake_github"
    fake.mkdir(exist_ok=True)
    script_bytes = (REPO / "export_iphone_messages.py").read_bytes()
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    (fake / "export_iphone_messages.py").write_bytes(script_bytes.replace(b"\n", b"\r\n"))   # line endings don't matter
    (fake / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    env = dict(os.environ, EXPORT_IPHONE_UPDATE_RAW=fake.as_uri())

    def check_update(stdin=subprocess.DEVNULL):
        return subprocess.run([sys.executable, str(REPO / "export_iphone_messages.py"), "--check-update"], env=env,
                              capture_output=True, text=True, stdin=stdin)
    r = check_update()
    check(r.returncode == 0 and "You have the latest version" in r.stdout, "--check-update: same files are the latest")
    (fake / "export_iphone_messages.py").write_bytes(re.sub(rb'(?m)^HELP_VERSION = "[^"]*"', b'HELP_VERSION = "9.9.9"',
                                                            script_bytes, count=1) + b"\n# newer\n")
    (fake / "CHANGELOG.md").write_text(changelog.replace("## Unreleased\n", "## Unreleased\n\n- **A brand-new thing.** Made up.\n", 1),
                                       encoding="utf-8")
    r = check_update()
    marker = WORK / "installer_ran.txt"
    if marker.exists():
        marker.unlink()
    check(r.returncode == 0 and "An update is available: version 9.9.9 (you have " in r.stdout
          and "A brand-new thing" in r.stdout and ("curl -fsSL" in r.stdout or "irm " in r.stdout) and not marker.exists(),
          "--check-update: a newer copy lists what's new and, with no one to ask, shows the command instead of running it")
    old_raw, old_in, old_input = xe.UPDATE_RAW, sys.stdin, getattr(xe, "input", None)
    xe.UPDATE_RAW = fake.as_uri()
    os.environ["EXPORT_IPHONE_UPDATE_COMMAND"] = f'"{sys.executable}" -c "open(r\'{marker}\', \'w\').write(\'ran\')"'

    class Tty:
        def isatty(self):
            return True
    try:
        sys.stdin = Tty()
        xe.input = lambda prompt="": "n"
        xe.check_update_cli()
        declined = not marker.exists()
        xe.input = lambda prompt="": "y"
        xe.check_update_cli()
    finally:
        xe.UPDATE_RAW, sys.stdin = old_raw, old_in
        del os.environ["EXPORT_IPHONE_UPDATE_COMMAND"]
        if old_input is None:
            del xe.input
    check(declined and marker.exists(), "--check-update asks first: No leaves it alone, Yes runs the installer")
    env["EXPORT_IPHONE_UPDATE_RAW"] = (WORK / "no_such_place").as_uri()
    r = check_update()
    check(r.returncode == 1 and "Couldn't check for updates" in r.stdout, "...and a failed check says so")

    print("== retry on locked files")
    sys.path.insert(0, str(REPO))
    import export_iphone_messages as xm
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("locked by OneDrive")
        return "ok"
    check(xm._retry(flaky, delay=0.01) == "ok" and calls["n"] == 3, "a briefly locked file is retried until it succeeds")

    print()
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("All checks passed.")


if __name__ == "__main__":
    main()
