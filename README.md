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

### 1. Get the files

On the GitHub page, click **Code → Download ZIP**, unzip it, and put the folder wherever you
want the exports to live. A OneDrive folder works well if you want to open them from several PCs.
You only need two files: `export_iphone_messages.py` and `export_iphone_messages.bat`.

### 2. Make sure Python 3.9 or newer is installed

Open **Command Prompt** (press the Windows key, type `cmd`, press Enter) or **PowerShell**, and run:

```
py --version
```

| What you see | Meaning |
|---|---|
| `Python 3.12.4` (any 3.9 or higher) | You're set. Skip to step 3. |
| `Python 3.8.x` or older | Too old. Install a newer version below. |
| `'py' is not recognized…` | Python isn't installed. Also try `python --version`. If that opens the Microsoft Store or prints nothing, it's only a Windows placeholder, so install Python below. |

Other useful checks:

```
py -0p                  (lists every Python version installed, with its location)
where python            (shows which python.exe Windows finds first)
```

**Install Python with winget** (built into Windows 10 and 11):

```
winget --version                                   (confirms winget is available)
winget search Python.Python                        (lists the Python versions you can install)
winget show --id Python.Python.3.13 --versions     (shows the exact releases of one version)
winget install --id Python.Python.3.13 -e          (installs it; use the newest 3.x from the search)
```

Accept the source agreement if asked (type `Y`). Windows may show a permission prompt during the
install. When it finishes, **close the window, open a new one**, and run `py --version` again.

To update later: `winget upgrade --id Python.Python.3.13 -e`.

**No winget?** Download the installer from <https://www.python.org/downloads/windows/>. On the
first screen, tick **Add python.exe to PATH** and keep the **py launcher** option selected.

The script uses only Python's built-in libraries, so nothing else needs installing.

### 3. Back up the iPhone to the PC

1. Install **Apple Devices** from the Microsoft Store.
2. **Connect the iPhone with a cable that carries data.** Many USB-C cables only charge. Unlock
   the phone. If it shows "Trust This Computer?", the cable works: tap **Trust** and enter your passcode.
3. In Apple Devices, choose **Back up all of the data on your iPhone to this computer**, leave
   **Encrypt local backup unchecked**, and click **Back Up Now**.
4. If you use *Messages in iCloud*, first scroll back in an old conversation on the phone so the
   full history has downloaded.

The backup goes to `%USERPROFILE%\Apple\MobileSync\Backup\<device-id>\`. The script finds it by itself.

## Running it

Double-click **`export_iphone_messages.bat`**. It finds the newest backup and writes to
`.\exports\` next to the script. When it finishes, open **`exports\index.html`**.

Each run updates the archive and adds a new small folder. Apple Devices keeps only **one**
backup per device and overwrites it each time, so the archive is the only place that keeps
messages that have since been deleted from the phone. **Never delete the `Archive` folder.**

### Automatic cleanup of daily folders

Daily `Messages_*` folders older than **30 days** are deleted at the end of each run. Their
messages are already in the archive. As safeguards:

- the **newest 5** daily folders are always kept, however old they are
- a folder is only deleted if **every message in it is already in the archive**; otherwise it's
  kept and listed in the summary
- only folders named `Messages_YYYY-MM-DD_HHMMSS` are touched, and their age comes from the
  date in the name, not file times (which OneDrive changes)

Change the period with `--keep-days 60`, or turn cleanup off with `--keep-days 0`.

If the `Archive` folder is ever lost, the next run rebuilds it from the remaining daily folders.
Photos are stored only in the archive, so they can't be recovered this way.

### Options

Add these after the file name in the `.bat`, or run `py export_iphone_messages.py --help`.

| Option | Effect |
|---|---|
| `--output-root PATH` | Where the `Archive` and `Messages_*` folders go (the `.bat` uses `.\exports`). |
| `--backup PATH` | Use a specific backup folder instead of the newest one, for example `%USERPROFILE%\Apple\MobileSync\Backup\<device-id>`. |
| `--since YYYY-MM-DD` | Only read messages on or after this date. The archive keeps everything older, and nothing is marked "no longer on phone" on such a run. |
| `--no-attachments` | Don't copy photos, videos or files, which makes it much faster and smaller. |
| `--no-compare` | Skip the what's-new comparison with the previous export. |
| `--keep-days N` | Delete daily folders older than N days (default 30; `0` = keep all). |
| `--categories PATH` | Category overrides file. Default: `conversation_categories.csv` next to the script. |
| `--scheduled` | No "Press any key" at the end. Use this from Task Scheduler. |
| `--list-backups` | List the backups found and exit. |

### Running on a schedule (Task Scheduler)

**With the Task Scheduler window:**

1. Open **Task Scheduler** → **Create Basic Task…**, give it a name such as *iPhone Messages export*,
   and choose **Daily** and a time.
2. Action: **Start a program**.
   - *Program/script*: the full path to `export_iphone_messages.bat`
   - *Add arguments*: `--scheduled`
   - *Start in*: the folder that contains the `.bat`
3. Finish. To test it, right-click the task and choose **Run**, then check that a new
   `exports\Messages_…` folder appeared.

**Or set it up with PowerShell.** Open PowerShell (no admin rights needed), change the first line to
the folder that contains `export_iphone_messages.bat`, and paste the whole block. `$env:OneDrive` is
your OneDrive folder; for a folder elsewhere, write the full path, such as `"C:\Tools\export_iphone_messages"`.

```powershell
$folder   = "$env:OneDrive\export_iphone_messages"   # folder containing the .bat
if (-not (Test-Path "$folder\export_iphone_messages.bat")) { throw "export_iphone_messages.bat not found in $folder" }
$action   = New-ScheduledTaskAction -Execute "$folder\export_iphone_messages.bat" `
              -Argument "--scheduled" -WorkingDirectory $folder
$trigger  = New-ScheduledTaskTrigger -Daily -At "9:00 PM"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
              -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName "iPhone Messages export" -Action $action -Trigger $trigger `
              -Settings $settings -Description "Daily export of iPhone Messages from the local backup"
```

- `-At "9:00 PM"`: pick a time when the PC is usually on. `-StartWhenAvailable` runs a missed
  export as soon as the PC is next on.
- The task runs as you, while you're signed in, so a console window briefly appears when it runs.

Useful commands afterwards:

```powershell
Start-ScheduledTask -TaskName "iPhone Messages export"                 # run it now, as a test
Get-ScheduledTaskInfo -TaskName "iPhone Messages export"               # last run time and result (0 = success)
Set-ScheduledTask -TaskName "iPhone Messages export" `
    -Trigger (New-ScheduledTaskTrigger -Daily -At "6:00 AM")           # change the time
Disable-ScheduledTask -TaskName "iPhone Messages export"               # pause it
Enable-ScheduledTask  -TaskName "iPhone Messages export"               # resume it
Unregister-ScheduledTask -TaskName "iPhone Messages export" -Confirm:$false   # remove it
```

After a test run, check that a new `exports\Messages_…` folder appeared and that
`Get-ScheduledTaskInfo` shows `LastTaskResult : 0`.

The script can't make the iPhone back up. Apple Devices has no command for that, so an export
only contains what was in the **last backup**. Keep backups current by connecting the phone
regularly, or turn on **Show this iPhone when on Wi-Fi** in Apple Devices so the phone can sync
over Wi-Fi while the app is running. Each export's summary warns when the backup is more than a
day old. If nothing changed, the run simply reports no new messages.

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
- **Disk space:** photos are stored once in the archive. Each daily folder holds a copy of the
  messages database (`raw/`), so old daily folders are cleaned up after 30 days (see above).
- **Privacy:** exports contain your private messages. Keep them out of this repository
  (`exports/` is git-ignored) and be careful where they sync.

## Development

- `export_iphone_messages.py` is a single file using only the standard library.
- `tests/smoke_test.py` builds a fake backup (`tests/make_mock_backup.py`), runs several exports
  (before and after changes on the phone, rebuilding a deleted archive, seeding from an
  early-version export folder) and checks the results. Run `python tests/smoke_test.py` before committing changes.
- See [`CLAUDE.md`](CLAUDE.md) for architecture, design decisions and the roadmap, and
  [`docs/sms-db-notes.md`](docs/sms-db-notes.md) for the quirks of Apple's Messages database.
