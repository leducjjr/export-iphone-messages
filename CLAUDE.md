# CLAUDE.md: context for future development sessions

## What this project is

Repo: `leducjjr/export-iphone-messages` (renamed from `export_iphone_messages` on 2026-12-06; GitHub
redirects the old name, so never create a new repo with it). File names keep underscores (Python
module names can't contain hyphens; existing installs and scheduled tasks use them).

A personal tool that exports iPhone Messages from a **local, unencrypted iPhone backup** on
Windows (the owner's platform; Mac and Linux are supported for people he shares it with) into browsable HTML, offline search, and CSV. It is run **repeatedly** (manually or from
Task Scheduler, possibly daily).

Layout under the output root (the `.bat` uses `.\exports`):

- `Archive/`: the **main view**. A cumulative SQLite store (`archive.db`) of every message ever
  exported, keyed by message `guid`, plus the site generated from it (index, search, transcripts),
  the attachments (stored once) and archive-wide CSVs. Messages are never removed. Ones that
  vanish from the phone get `on_phone=0` and a "no longer on phone" label.
- `Messages_YYYY-MM-DD_HHMMSS/`: **lightweight** per-run folders: CSVs of what was on the phone,
  `whats_new.*` against the previous run, the `raw/` DB snapshot, and the summary.
- `index.html`: redirects to `Archive/index.html`.
- Daily folders older than `--keep-days` (default 30) are deleted at the end of a run by
  `cleanup_daily_folders`: the newest 5 are always kept, a folder is deleted only if every message
  in it is in the archive, only `Messages_YYYY-MM-DD_HHMMSS` names are touched, and age comes from
  the name, never file times.

License: MIT (`LICENSE`, SPDX headers in the script and installers). Feedback: Issues with forms
(`.github/ISSUE_TEMPLATE/`: bug report with a required privacy checkbox, feature idea; blank issues
off; questions go to Discussions Q&A), `SECURITY.md` (private vulnerability reporting is on),
`CONTRIBUTING.md`. Every channel warns that posts are public: no real messages, names or numbers. User-facing documentation: `README.md`. Database quirks: `docs/sms-db-notes.md`. When outside
projects or docs inform a solution, credit them in the README's **Acknowledgements** section.

## How the owner uses it

- Windows PCs. The script folder lives in a OneDrive-synced folder so it is reachable from several
  machines. The `.bat` writes to `.\exports` next to the script, so exports sync too. The iPhone
  backup itself is local to the one PC the phone is plugged into.
- Backups come from the **Apple Devices** app (Microsoft Store), which keeps one backup per device in
  `%USERPROFILE%\Apple\MobileSync\Backup\<UDID>\` and overwrites it on every backup.
- Python is installed with winget and run with the `py` launcher.
- Runs daily from Task Scheduler (`.bat --scheduled`: never waits at the end). Otherwise the `.bat`
  waits (`timeout /t 120`) only when `%CMDCMDLINE%` contains its own name (double-click or
  PowerShell), never when typed in an open Command Prompt. The owner plans to
  share the tool with others, so README setup steps must work for non-developers.
- Photos and videos are also synced separately with iCloud for Windows, so attachments missing from
  the backup are acceptable. They are listed by name, not treated as errors.
- The owner is a software developer. They review the HTML and CSV output closely and report
  issues with screenshots.

## Hard rules

- **No personal data in this repo.** It is public. Never commit exports, `sms.db`, address books,
  real names or phone numbers, or `conversation_categories.csv`. Tests use only the made-up data in
  `tests/make_mock_backup.py`.
- **Standard library only**, Python 3.9+. No pip installs required to run. HEIC/TIFF thumbnails
  (`make_thumbnails`, cached in `Archive/thumbs/<conv>/<file>.jpg`, `a['thumb']`) try, in order:
  `_wic_converter` on Windows (Windows' own codecs through `ctypes` COM vtable calls; Smart App
  Control blocks unsigned pillow-heif `.pyd` files, so this is the Windows default), then optional
  `pillow` + `pillow-heif`. Each file falls back to the next converter. Without any, the run
  behaves as before and logs a tip. Never make a package required.
- **Never modify the backup.** Databases are copied into `raw/` and read from the copy.
- **Each run makes a new `Messages_*` folder.** Never edit earlier ones.
- **The archive never loses messages.** Only `merge` writes to `archive.db`. It upserts by guid and
  only ever flips `on_phone`. If `archive.db` is missing, `seed_archive` rebuilds it from the
  `Messages_*` folders' `messages.csv` (oldest first), including folders made by early versions
  (photos inside the folder, missing columns, 1708 placeholder rows).
- Cleanup must never delete the `Archive` folder, the current run's folder, a folder with a `KEEP`
  file, or anything not named like a daily folder. Every safeguard has a smoke-test check.
- `Archive/conversations/` pages are overwritten every run and pages for conversations that no
  longer exist are removed. **Never `rmtree` a folder inside the archive**: on Windows, OneDrive
  or an open Explorer or browser window locks it (WinError 5). All archive writes go through
  `write_file` and `remove_file`, which retry briefly on `PermissionError`.
- Keep `export_iphone_messages.py` as a single file, so the owner can copy one `.py` and one `.bat`
  (or `.sh` on Mac/Linux, which end users may use). Keep the script OS-neutral: `pathlib`, no
  Windows-only calls. `find_backups` explains the macOS Full Disk Access block instead of crashing.
- **Installers**: `install.ps1` (Windows; `irm … | iex`; installs Python 3.13 with winget for the
  user, offers Apple Devices `9NP83LWLPZ9K`, downloads `$Files` from `main`, shortcuts, optional Task
  Scheduler job, first export; U = uninstall keeping exports) and `install.sh` (Mac/Linux; `curl … |
  sh`; env `EXPORT_IPHONE_RAW/DIR/YES` for tests; optional cron). No .exe: Smart App Control blocks
  unsigned executables with no per-app override (owner's PC has it on). `install.ps1` must stay
  ASCII and work in Windows PowerShell 5.1 (`$ErrorActionPreference='Continue'` because native
  stderr would otherwise stop it); shortcuts use WScript.Shell with a `.url` fallback in case
  PowerShell is restricted. PowerShell can't be run in the dev workspace, so check it on Windows
  after changes. Verified on the owner's PC (Windows PowerShell 5.1, Smart App Control on, 2026-12-04):
  Python found, shortcuts created with WScript.Shell, task scheduled, first export ran. The smoke test checks both installers' file lists exist and the `--list-backups`
  words the PowerShell installer looks for.
- Run `python tests/smoke_test.py` after every change. Add a check there for every bug fixed or
  feature added, and extend the mock backup if needed.

## Usability expectations (owner's standards for anything they use)

- Tables have **sortable columns** (click the header) and a **type-to-filter** box.
- Picklists are **type-to-filter** (for example, the conversation filter on the search page is an
  `<input list=…>`).
- Show phone numbers in a readable form, `+1 (832) 555-0123`, next to names wherever it helps.

## Architecture (export_iphone_messages.py, top to bottom)

1. **Helpers**: `apple_time` (2001 epoch, ns or s, rejects placeholders), `decode_attributed_body`
   (typedstream → text), `canonical_handle` (one spelling per number or email, used for merging),
   `pretty_number`, `norm_handle` (last 10 digits, for matching the address book).
2. **Classification**: `handle_kind`, `classify` (people or automated, with a reason),
   `load_overrides` (`conversation_categories.csv`: `match,category`).
3. **Previous export**: `find_previous_export` (newest sibling `Messages_*` folder, compared by
   name), `load_previous_export` (reads its `messages.csv` keyed by message `guid`, plus `handles.csv`).
4. **Backups**: `find_backups` / `describe_backup` (Info.plist, Manifest.plist `IsEncrypted`),
   `Backup.locate` (looks up a file in Manifest.db by domain and relativePath), `attachment_index`.
5. **Page assets**: `CSS`, `SORT_FILTER_JS` (sortable tables, filter box, show-automated toggle),
   `SEARCH_HTML` (the search page; loads `search_data.js`, because `fetch` doesn't work on `file://`).
6. **Archive** (class): `merge(records, stamp, mark_removed)`, `all_records()`, `count_removed()`.
   On merge it keeps attachment paths and `_chat_members` the archive already has.
   **seed_archive**: rebuild from earlier `Messages_*` folders.
7. **build_conversations(records, overrides)**: group by name, members from each record's
   `_chat_members` (so archived messages never depend on the current DB's chat ROWIDs), classify,
   unique file names. Used twice: for this run's records (daily CSV) and for all archive records (site).
8. **write_csv**, **render_site(site, …)** (transcripts, `search_data.js`, `search.html`, `index.html`).
   Anchors are `id='g<guid>'` (ROWIDs can repeat across phones and restores).
8b. **build_reports(site, …)**: `numbers.html/.csv` + `shared_numbers.csv` (needs `ContactNames.all`,
   every card a number is saved on), `contacts.html/.csv`, `quiet.html`. People = 1:1 conversations
   with a saved contact in the people category. Conversation start = first message after 8 h of
   silence; reply = direction switch within 24 h (median). "Days since" is measured to the backup date.
   `activity.html/.csv`: data embedded as `window.ACT` (per-conversation monthly and weekday×hour
   counts, plus `d` = per-day counts as days since the first month) and drawn client-side as SVG by
   `ACTIVITY_JS`. Clicks go to Search through `searchURL()` (month → day chart; day, year, heatmap
   square → `search.html?from/to` or `?wd=&hr=` with the page's scope or conversation). Search reads
   `q, mode, cat, conv, from, to, wd, hr` from the URL; weekday/hour show as a removable chip. Colours come from the dataviz reference
   palette (sent `#257de0`, received `#f47230`, validated; the orange is under 3:1 contrast, so the
   yearly table is the required table view). Heatmap uses the blue sequential ramp.
   **Export history**: `Archive.record_run` stores each run's summary in the `runs` table of
   `archive.db`; `backfill_runs` adds folders it doesn't know (runs **before** cleanup so nothing is
   missed; a folder without `export_summary.json` is logged as incomplete); `build_history_page`
   writes `history.html/.csv` after the summary is written.
   **Attachments page**: Preview column first (img for jpg/png/gif/webp and link previews; `<video>`
   first frame loaded lazily by an IntersectionObserver; labelled tile when the browser can't
   decode, e.g. HEVC). HEIC photos use their `Archive/thumbs` JPEG when one exists (row field 11). `attachment_kind` adds "Link preview" (`.pluginPayloadAttachment`)
   and "Sticker" (`.heics`).
   **Large lists** (`attachments.html`, `links.html`) embed their rows as JSON and render with the
   shared `DATATABLE_JS` (`makeTable`: filters, sortable headers, first 500 matches), like search.
   `spam.html` candidates = 1:1, not a saved contact, never replied, not a short code or sender ID;
   score +2 email/international, +1 link, +1 one-off (≤2 messages), +1 deleted from the phone.
   `edits.html/.csv`: edited messages (`_edits` = `[[local time, text], ...]` from
   `decode_edit_history`, original first; the archive keeps `_edits` it already has). Transcripts
   show a `<details class='eh'>` with the earlier versions.
   **Transcript date panel**: `timeline_panel(msgs)` adds a right-hand `aside.tl` (years → months with
   counts, links to `#dYYYY-MM-DD` day headings, Go to a day, Oldest/Newest) to conversations with at
   least `TIMELINE_MIN` (150) messages over 2+ months; `TIMELINE_JS` highlights the month in view.
   **Sticky date**: each day is an empty `div.day#dYYYY-MM-DD` (the jump target) followed by
   `div.dh` (`day_label`: "Sat 2024-02-10", English weekday) with `position:sticky`. Keep them
   separate: a stuck element reports its stuck position, so jumping back to it would do nothing.
   The label has no border or shadow because the stuck labels stack and those would darken.
   `.m,.ev` have `scroll-margin-top` so a linked message isn't hidden under the label.
   Search's conversation box matches a full name exactly (`EXACT`), otherwise by substring.
   **Help page** (`help.html`, `help_page()`, sidebar group "Help"; adopted from Hearthvault's Help): the README's
   user-facing text, built in so it works offline, with a search box. `HELP_HTML`/`HELP_VERSION` sit between the
   `# <help-html>` markers and are **written by `tests/make_site_pages.py`** from README.md (no screenshots; changelog
   and image links go to the website): never edit them by hand, re-run the script after any README change (the
   smoke test's `--check` fails otherwise). Search is `HELP_SEARCH_JS` (between `# <help-search>` markers; the
   generator copies it word for word into the website Guide): no AI, word stems with rarer words and heading words
   counting more, sections = `#helpBody` h2/h3, lists whose every item starts with a link (the Features index) are
   skipped, `?q=` pre-fills it. The word still being typed (no space after it, 2+ letters, not a stop word) also
   matches as a prefix (`terms`/`has`), so results appear and narrow while typing ("archi" finds archive). **Keep the README current with every user-visible change: it is the Help.**
   **Navigation**: every page has the left-side panel from `sidebar(prefix)` (prefix = path to the
   Archive: `''`, `'../'` for conversations, `'../Archive/'` for run folders), built from `NAV`
   (groups of pages; `@latest` = the newest run's what's new and folder, from `SITE['latest']`, set in
   `run_export` before anything is rendered). A small script highlights the open page. **Add every new
   page to `NAV`.** Pages use `<body class='side'>`; the panel is hidden in print.
   **Logo**: `LOGO_SVG` (original design, two speech bubbles on a blue tile; copy in
   `docs/images/logo.svg` / `logo.png`, keep them in sync). `write_file` adds it as the tab icon
   (`FAVICON`, an SVG data URI) to every `.html` page, and the panel shows it next to the title.
   Don't make it resemble Apple's green Messages icon.
8c. **Integrity**: `write_integrity` writes `<run>/integrity.json` after the summary (SHA-256 of every
   run-folder file, the backup source files read, the run's archive attachments via
   `attachment_hashes` (cached in `Archive/attachment_hashes.csv`, hashed once), the script itself,
   and whether `raw/` copies match the backup). Its own SHA-256 goes into the run's `runs` row as
   `integrity_sha256` (`backfill_runs` recomputes it after an archive rebuild) and the history page.
   `--verify FOLDER` (`verify_folder`) recomputes everything, exit 1 on any change. A run folder
   containing a `KEEP` file (any extension, `is_kept`; Explorer adds a hidden `.txt`) is never cleaned
   up. `build_evidence_page` writes `evidence.html` ("Legal use guide": plain-language steps for
   non-technical users, OS-specific wording, and each run's fingerprint with Copy / Email it (mailto) /
   Copy check command buttons). README "Using exports as evidence" covers the same; keep both
   accurate, say it isn't legal advice, and never overstate what the fingerprints prove.
9. **build_whats_new**: diff against the previous `Messages_*` folder by `guid`. Writes
   `whats_new.csv` and returns page HTML, the index banner and per-conversation new counts. Links
   use `link_prefix='../Archive/'`.
10. **run_export**: the pipeline.
   - Load handles, chats, participants, chat joins (`chat_message_join` plus the recoverable join).
   - Load all messages. Effective time = `date`, then the join `message_date`, then delivered, then read.
   - Tapbacks (`associated_message_type` 2000–3007) are folded into a `reactions` string on their
     target. They are not exported as messages.
   - Records: one dict per message. Keys starting with `_` are internal (not in the CSV).
     `contact_number` is the other party's number in 1:1 chats, for sent messages too.
   - Conversations are **merged by display name**. Name = chat `display_name`, else participant
     contact names, else the canonical number. Same-named SMS, iMessage and RCS threads merge, as
     on the phone.
   - Per conversation: members (name → numbers), category, a unique file name.
   - Attachments are copied straight into `Archive/attachments/`, skipping files that already exist.
   - Merge the records into the archive (seed it first if new), build conversations for the daily
     CSVs and for the archive, write what's new, render the archive site, write the indexes and summary.

## Decisions and why

- **Merge conversations by name**, not chat ROWID. iOS keeps separate chats per service and per
  number spelling. The owner wanted them merged the way the phone shows them. `chat_id` is kept
  in the CSV for traceability.
- **Canonical numbers**: 10 digits → `+1…`, 11 digits starting with 1 → `+…`. Sender IDs with
  letters are left alone (`g123456` must not become `123456`).
- **Placeholder dates**: rows with `date = INT64_MIN` exist. Recover the date from
  `chat_message_join.message_date`. Rows with no date, no text, no attachment and no event are
  empty stubs and are skipped and counted.
- **What's new keys on `guid`**, so comparisons still work after renaming contacts or changing
  how the script names conversations. A conversation is "new" if all its messages are new.
- **Automated vs. people** is decided from the handles, never from contact names. Digit-only
  numbers longer than 11 digits without `+` count as carrier/system numbers (a real
  case: an alarm company's 12-digit sender saved as a contact). Businesses
  saved with ordinary phone numbers stay in People unless overridden.
- **Archive instead of full per-run copies** (owner's choice): daily runs would otherwise duplicate
  gigabytes of photos in OneDrive. Removed messages are **kept and labelled** (owner's choice), not
  dropped.
- A `--since` run is partial, so it **never** marks messages as removed.
- **Updates only when the user asks** (owner's choice: the app promises it sends nothing anywhere; adopted from
  Hearthvault's Settings → Updates). **Never add an automatic or scheduled check.** Archive `updates.html`
  (`updates_page`, sidebar Help group): its button fetches the script and CHANGELOG.md from `UPDATE_RAW` (GitHub raw
  allows cross-origin reads, so it works from `file://`), compares the script's SHA-256 (CRLF evened out) with
  `program_fingerprint()` embedded at export time, lists changelog items not in `KNOWN_CHANGES`, and shows the
  install commands with Copy buttons (a page can't run programs). `--check-update` (`check_update_cli`) does the same
  in the console and, only after "Update now? [y/N]" = y, runs `update_command()` (Windows: `powershell -NoExit … irm
  … | iex` in a new console; else `curl … | sh`). `HELP_VERSION` and `KNOWN_CHANGES` are written into the script by
  `tests/make_site_pages.py` from CHANGELOG.md. Tests use `EXPORT_IPHONE_UPDATE_RAW` (a fake folder) and
  `EXPORT_IPHONE_UPDATE_COMMAND`.
- **Imported messages** (`Imported_*/messages.jsonl`, one full record per line with `_imported` set to
  a source description; written by private import tools that are not in this repo, e.g. the owner's
  Mood Messenger/Android importer): `merge` never marks them removed, `all_records` gives them
  `on_phone=""`, `load_imported` (called from `seed_archive`) restores them on a rebuild,
  `relabel_imported` names them from the current address book each run (they store numbers in
  `_chat_members`). Their `service` says where they came from ("Android SMS"/"Android MMS"); guids
  must not collide with phone guids. Cleanup never touches `Imported_*`. Smoke-tested.
- **Encrypted backups** aren't read (no AES in the standard library). Apple Devices/Finder keep one
  backup per device, so encryption replaces the unencrypted one; the run then stops with a message
  linking README "Encrypted backups" (iCloud Backup for restores, or an occasional encrypted copy kept
  outside `Backup/`). The smoke test checks the message and that the archive is untouched.
- **Search data** is a JS file with compact arrays (`window.CONVS`, `window.MSGS`). Results are
  capped at 500 rows for speed. Words are ANDed. `"quotes"` search for an exact phrase. Match mode:
  whole words (default; Unicode-aware lookarounds `(?<![\p{L}\p{N}_])`, `*`/`?` wildcards), anywhere
  in a word, or a regular expression (invalid ones show an error). Highlighting works on the raw text
  (`ranges` → escape between matches), never by regex-replacing escaped HTML. Regex mode uses flags
  `isu` (dotAll). `search_help.html` (`search_help_page`, examples in `SEARCH_HELP_EXAMPLES`, each
  checked to compile with `iu` and match its sample) links to `search.html?mode=re&cat=&q=…`.

## Testing

```
python tests/smoke_test.py
```

This builds a fake backup in `tests/_work` (git-ignored) and runs five exports: before, after
(phone changed), with the archive deleted (rebuilt from the daily folders), a fresh root holding
an early-version export folder (seeding and migration), and a run that cleans up old daily
folders (checking every safeguard). It checks the archive (count,
removed marking, first-seen dates, attachment paths), the lightweight daily folders, and: attributedBody decoding, contact names, tapbacks, replies, edits, effects, recovered
placeholder dates, skipped stubs, app-message labels, attachments (copied and missing), number
merging, per-message numbers, number-change dividers, unique file names, every classification
rule and the override file, every what's-new count, thumbnail fallback between converters, and a
pillow-heif that is installed but blocked from loading. With pillow-heif installed, the mock has a
real and a damaged HEIC and the thumbnails are checked too. `_wic_converter` can't run on Linux:
it was verified on the owner's Windows PC (390 HEIC photos, portrait photos upright). Re-check
there after touching it.

To look at the pages, open `tests/_work/exports/index.html`.

**Screenshots** in `docs/images/` come from `tests/make_screenshots.py`, which builds the mock
backup with `demo=True` (friendlier texts, a generated picture, extra made-up contacts, a few
hundred generated messages over several years in local time, and no test-only edge cases). Every
feature in the README tour has a screenshot. Re-run it after visible UI changes. Never use real screenshots: the repo
is public.

## Website

GitHub Pages serves `docs/` (`docs/index.html` + `docs/site.css`, plain HTML/CSS, no build step;
`.nojekyll`). One page: hero with the Q&A as a chat, feature rows using `docs/images` demo
screenshots, install steps, recent releases, help. Font: Atkinson Hyperlegible, self-hosted in
`docs/fonts` (OFL) so the site makes no outside requests; no analytics, by design. Keep it short and
link to the Guide for detail. **`docs/guide.html` and `docs/changes.html` are generated** by
`tests/make_site_pages.py` from README.md (every section but Development) and CHANGELOG.md: never edit
them by hand; run `python tests/make_site_pages.py` after changing either file (`--check`, run by the smoke
test, fails when they're stale or any website link/anchor/image is broken). Anchors follow GitHub's
heading slugs, so `README.md#x` links map to `guide.html#x`. The same script writes `docs/sitemap.xml`
(`SITE_PAGES`: add any new page there; a smoke check fails if a `docs/*.html` page is missing) and
`docs/robots.txt` (hides `docs/*.md` and fonts; points to the sitemap, which is submitted in Google Search
Console as a Domain property verified by a TXT record at Bluehost). Website links go to these pages; GitHub only
for Issues, Discussions, LICENSE, the installers/scripts and the repo (smoke-tested). Reference: the same
script in `leducjjr/hearthvault`. **At each release, add it to the "What's new" list** (newest first,
three releases shown). The `// Copy buttons` script block is copied word for word from the
Hearthvault site (`leducjjr/hearthvault`, `docs/index.html`), which is the source: change it there first,
then copy it here. Custom domain **exportiphonemessages.org** (registered at Bluehost; A records
to GitHub Pages, `www` CNAME to leducjjr.github.io; `docs/CNAME` holds the name, keep it). The
`og:image`/`og:url` tags use that domain.

## Releases

**`CHANGELOG.md`** is the user-facing list of changes: add every user-visible change under
**Unreleased** in the same commit, and at release time move it under `## vX.Y.Z (date)`. The release
notes on GitHub are built from that section plus the update commands. Claude Code sessions can't
create releases, so draft the notes in Markdown and the owner publishes them. The installers always pull
`main`; releases are labelled snapshots people can watch. Number new ones `v1.0.x` for fixes and
`v1.x.0` for features, with a short "what changed" list; use fenced code blocks for commands in the notes.

## Roadmap

The roadmap lives in **[`docs/ROADMAP.md`](docs/ROADMAP.md)**. Start there when picking up new work,
and keep it current: move items to **Done** when they ship. All ten original
roadmap items are done and nothing is planned. The owner declined the remaining ideas (listed under
"Decided against"); don't start new work without asking.

New reports should be separate HTML pages linked from `index.html`, with sortable and filterable
tables, plus a CSV when the data is tabular.
