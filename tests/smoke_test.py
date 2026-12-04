#!/usr/bin/env python3
"""
End-to-end check of export_iphone_messages.py against a fake backup (no real data needed).

    python tests/smoke_test.py

Runs two exports (before / after) into tests/_work and checks the outputs.
Exit code 0 = all checks passed.
"""
import csv
import json
import shutil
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
    msgs = read_csv(first / "messages.csv")
    convs = {c["conversation"]: c for c in read_csv(first / "conversations.csv")}
    by_guid = {m["guid"]: m for m in msgs}

    check(by_guid["g2"]["text"] == "Text kept only in attributedBody", "text decoded from attributedBody")
    check(by_guid["g1"]["sender"] == "Alex Rivera", "contact name resolved")
    check("Loved" in by_guid["g1"]["reactions"], "tapback applied to its target")
    check(by_guid["g7"]["reply_to"].startswith("New phone"), "reply linked to original")
    check(by_guid["g5"]["edited"] == "yes", "edited flag")
    check(by_guid["g8"]["effect"] == "Confetti", "message effect")
    check(by_guid["g11"]["date_local"].startswith("2024-06-02"), "placeholder date recovered from join date")
    check("g22" not in by_guid, "empty stub row skipped")
    check(by_guid["g14"]["text"] == "[Google Maps message]", "app message labelled")
    check(by_guid["g3"]["attachments"].startswith("attachments/"), "attachment copied")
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
    check(cat.get("prize@spam.example") == "automated", "unknown email never replied -> automated")
    check(cat.get("Alex Rivera") == "people" and cat.get("Family") == "people", "people stay people")
    page = (first / convs["Alex Rivera"]["file"]).read_text(encoding="utf-8")
    check("Number changed" in page, "number-change divider shown")
    check("id='m1'" in page, "message anchors present for search links")
    for name in ("index.html", "search.html", "search_data.js", "whats_new.html", "export_summary.json"):
        check((first / name).exists(), f"{name} written")
    check("First export" in (first / "index.html").read_text(encoding="utf-8"), "first run says nothing to compare")

    print("== run 2 (after)")
    time.sleep(1.1)   # export folders are stamped to the second
    backup = make_mock_backup.build(backups, "after")
    second = run(backup, exports)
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
    check("NEW" in (second / read_csv(second / "conversations.csv")[0]["file"]).read_text(encoding="utf-8"),
          "new messages tagged in transcript")

    print()
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("All checks passed.")


if __name__ == "__main__":
    main()
