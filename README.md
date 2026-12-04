# export_iphone_messages

A repeatable, free export of iPhone **Messages** (iMessage, SMS, RCS) on a Windows PC.

It reads the local iPhone backup that Apple's **Apple Devices** app makes. Every message it has
ever exported goes into one cumulative **archive**, with readable transcripts, offline search
across all the years, and CSV files for Excel. Each run also leaves a small time-stamped folder
with a "what's new since last time" report.

No third-party software, no cloud service, Python standard library only.

---

## What you get

Open **`exports/index.html`**. It takes you to the archive.

```
exports/
  index.html                  -> opens Archive/index.html
  Archive/                    all messages ever exported (updated every run)
  Messages_YYYY-MM-DD_HHMMSS/ one small folder per run
```

### `exports/Archive/`: the main view

Messages are added to the archive and never removed. If a message disappears from the phone
(deleted, or removed by a setting such as "Keep Messages: 1 Year"), it stays in the archive
with a **"no longer on phone"** label and the date it was last seen.

| File / folder | What it is |
|---|---|
| `index.html` | Start here. Search box, what's-new banner, and every conversation (sortable, filterable). People are listed first; automated senders (verification codes, alerts) are in their own section. Columns show new messages and messages no longer on the phone. |
| `search.html` | Offline search across every message in the archive. Filters for conversation, people or automated, sent or received, and date range. Click a result to jump to that message. |
| `conversations/*.html` | One transcript per conversation, laid out like the Messages app, with photos, video and voice messages inline, plus reactions, replies, edits and effects. Each message shows which phone number was used, and a divider marks where a contact switched numbers. |
| `attachments/<conversation>/` | Photos, videos and files, stored **once** and renamed `YYYY-MM-DD_HHMMSS_<original name>`. A file is kept even if the phone later offloads it to iCloud. |
| `messages.csv` | Every message in the archive, plus `on_phone`, `first_seen_export`, `last_seen_export` and `removed_from_phone_by`. |
| `conversations.csv` | One row per conversation: category, participants and numbers, counts, first and last message. |
| `archive.db` | The archive itself (SQLite). The HTML and CSV are regenerated from it on every run. |

### `exports/Messages_YYYY-MM-DD_HHMMSS/`: one per run

These are lightweight: no photos or transcripts, which live in the archive.

| File | What it is |
|---|---|
| `index.html` | Links to the archive, the what's-new report and the CSVs. |
| `whats_new.html` / `whats_new.csv` | Changes since the previous run: new messages, new conversations, contacts who started using a different number, numbers seen for the first time, and messages that are no longer on the phone. |
| `messages.csv` | Every message on the phone at the time of this backup, one row each. Attachment paths point into `../Archive/`. |
| `conversations.csv`, `handles.csv` | Conversations, and every phone number or email with its contact name, at the time of this backup. |
| `raw/` | Snapshot of the original `sms.db` and `AddressBook.sqlitedb` from that backup. |
| `export_summary.txt` / `.json` | Which backup was used, counts and warnings. |

## One-time setup (Windows)

1. **Install Python 3.9 or newer.** In PowerShell or Command Prompt:
   ```
   winget search Python.Python
   winget install --id Python.Python.3.13 -e      (use the newest 3.x listed)
   ```
   Open a new window and check with `py --version`.
2. **Install Apple Devices** from the Microsoft Store.
3. **Connect the iPhone with a cable that carries data.** Many USB-C cables only charge. If the
   phone shows "Trust This Computer?", the cable works.
4. In Apple Devices, choose **Back up all of the data on your iPhone to this computer**, leave
   **Encrypt local backup unchecked**, and click **Back Up Now**.
5. If you use *Messages in iCloud*, first scroll back in an old conversation on the phone so the
   full history has downloaded.

## Running it

Double-click **`export_iphone_messages.bat`**. It finds the newest backup by itself and writes to
`.\exports\` next to the script. When it finishes it prints the path to `index.html`.

Each run updates the archive and adds a new small folder. Apple Devices keeps only **one**
backup per device and overwrites it each time, so the archive is the only place that keeps
messages that have since been deleted from the phone.

If the `Archive` folder is ever deleted, the next run rebuilds it from the `Messages_*` folders
that are still there.

### Options

Add these after the script name in the `.bat`, or run `py export_iphone_messages.py --help`.

| Option | Effect |
|---|---|
| `--output-root PATH` | Where the `Messages_*` folders go (the `.bat` uses `.\exports`). |
| `--backup PATH` | Use a specific backup folder instead of the newest one, for example `%USERPROFILE%\Apple\MobileSync\Backup\<device-id>`. |
| `--since YYYY-MM-DD` | Only read messages on or after this date. The archive keeps everything older, and nothing is marked "no longer on phone" on such a run. |
| `--no-attachments` | Don't copy photos, videos or files, which makes it much faster and smaller. |
| `--no-compare` | Skip the what's-new comparison with the previous export. |
| `--categories PATH` | Category overrides file. Default: `conversation_categories.csv` next to the script. |
| `--list-backups` | List the backups found and exit. |

### Running on a schedule

Create a task in **Task Scheduler** that runs `export_iphone_messages.bat`. An export only contains
what was in the last backup, so pair it with regular backups. Either connect the phone, or turn on
**Show this iPhone when on Wi-Fi** in Apple Devices to sync over Wi-Fi. The summary warns you when
the backup is more than a day old.

## People vs. automated

Conversations are sorted automatically:

- **Automated:** short codes (for example `55555`), sender IDs with letters, toll-free numbers
  (800, 833, 844, 855, 866, 877, 888), carrier or system numbers, and unknown email senders you
  never replied to.
- **People:** everything else, including all group chats.

To move a conversation, copy `conversation_categories.example.csv` to
`conversation_categories.csv` and add rows:

```
match,category
Example Plumbing Co,automated
+18005551234,automated
55555,people
```

`match` can be the conversation name or any phone number or email in it, in any format.
Your `conversation_categories.csv` is ignored by git because it contains real names and numbers.

## Good to know

- **Encrypted backups aren't supported.** Turn encryption off in Apple Devices and back up again.
- **"Not in backup" attachments:** with Messages in iCloud, older photos may live only in iCloud.
  The transcript lists them by name. iCloud for Windows can download the photo library separately.
- **Empty placeholder rows:** some databases contain blocks of rows with no date, text or
  attachment, usually left over from moving between phones. They're skipped and counted in the summary.
- **Phone number spellings:** `8325550123`, `18325550123` and `+18325550123` are treated as the
  same number, so their threads merge into one conversation, as on the phone.
- **Disk space:** photos are stored once in the archive. Each daily folder still holds a copy of
  the messages database (`raw/`), so you can delete old daily folders whenever you like. The
  archive keeps their messages.
- **Privacy:** exports contain your private messages. Keep them out of this repository
  (`exports/` is git-ignored) and be careful where they sync.

## Development

- `export_iphone_messages.py` is a single file using only the standard library.
- `tests/smoke_test.py` builds a fake backup (`tests/make_mock_backup.py`), runs several exports
  (before and after changes on the phone, rebuilding a deleted archive, seeding from an
  early-version export folder) and checks the results. Run `python tests/smoke_test.py` before committing changes.
- See [`CLAUDE.md`](CLAUDE.md) for architecture, design decisions and the roadmap, and
  [`docs/sms-db-notes.md`](docs/sms-db-notes.md) for the quirks of Apple's Messages database.
