#!/usr/bin/env python3
"""
Regenerates the README screenshots in docs/images from made-up demo data (never real messages).

    pip install playwright && python -m playwright install chromium
    python tests/make_screenshots.py

Dev-only: Playwright is not needed to run the exporter itself.
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WORK = HERE / "_work" / "screens"
IMAGES = REPO / "docs" / "images"
sys.path.insert(0, str(HERE))
import make_mock_backup  # noqa: E402


def export(backup, root):
    subprocess.run([sys.executable, str(REPO / "export_iphone_messages.py"), "--backup", str(backup),
                    "--output-root", str(root), "--categories", str(WORK / "none.csv")], check=True,
                   capture_output=True)
    return sorted(root.glob("Messages_*"))[-1]


def main():
    from playwright.sync_api import sync_playwright
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    IMAGES.mkdir(parents=True, exist_ok=True)
    root = WORK / "exports"
    backup = make_mock_backup.build(WORK / "backup", "before", demo=True)
    export(backup, root)
    time.sleep(1.1)
    backup = make_mock_backup.build(WORK / "backup", "after", demo=True)
    latest = export(backup, root)
    arch = root / "Archive"

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1280, "height": 640}, device_scale_factor=1.5)

        def shot(url, name, height=None, before=None):
            pg.goto(url)
            if before:
                before()
            pg.wait_for_timeout(300)
            clip = {"x": 0, "y": 0, "width": 1280, "height": height} if height else None
            pg.screenshot(path=str(IMAGES / name), clip=clip, full_page=bool(height))
            print("wrote", IMAGES / name)

        shot((arch / "index.html").as_uri(), "archive-index.png", 600)
        shot((arch / "conversations" / "Alex Rivera.html").as_uri(), "conversation.png", 900)
        shot((arch / "search.html").as_uri() + "?q=book&cat=", "search.png", 420)
        shot((latest / "whats_new.html").as_uri(), "whats-new.png", 760)
        shot((arch / "conversations" / "Family.html").as_uri(), "no-longer-on-phone.png", 700)
        shot((arch / "conversations" / "Family.html").as_uri(), "group-members.png", 196)
        shot((arch / "numbers.html").as_uri(), "number-history.png", 420)
        shot((arch / "contacts.html").as_uri(), "contact-summary.png", 360)
        shot((arch / "quiet.html").as_uri(), "quiet.png", 330,
             before=lambda: (pg.fill("#qm", "10"), pg.select_option("#qd", "180")))
        shot((arch / "activity.html").as_uri(), "activity.png", 930)

        def show_auto():
            pg.click("#showauto")
            pg.evaluate("document.getElementById('autosec').scrollIntoView()")
        pg.goto((arch / "index.html").as_uri())
        show_auto()
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(IMAGES / "automated.png"))
        print("wrote", IMAGES / "automated.png")
        shot((latest / "index.html").as_uri(), "daily-folder.png", 300)
        shot((arch / "history.html").as_uri(), "export-history.png", 330)
        shot((arch / "attachments.html").as_uri(), "attachments.png", 620,
             before=lambda: pg.wait_for_timeout(800))
        shot((arch / "links.html").as_uri(), "links.png", 560)
        shot((arch / "edits.html").as_uri(), "edits.png", 330)
        shot((arch / "evidence.html").as_uri(), "evidence.png", 900)
        shot((arch / "conversations" / "Taylor Brooks.html").as_uri(), "conversation-timeline.png", None,
             before=lambda: pg.evaluate("document.querySelector(\"aside.tl a[data-m='2024-06']\").closest('details').open=true;"
                                        "document.querySelector(\"aside.tl a[data-m='2024-06']\").click()"))
        shot((arch / "search_help.html").as_uri(), "search-help.png", 900)
        shot((arch / "help.html").as_uri() + "?q=deleted%20from%20my%20phone", "help.png", 760)
        shot((arch / "spam.html").as_uri(), "spam.png", 360)
        b.close()


if __name__ == "__main__":
    main()
