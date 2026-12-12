<img src="docs/images/logo.svg" alt="" width="72" align="left">

# export_iphone_messages

<br clear="left">

**Website:** [exportiphonemessages.org](https://exportiphonemessages.org/)

A repeatable, free export of iPhone **Messages** (iMessage, SMS, RCS) on a Windows PC
(Mac and Linux work too; see [Mac and Linux](#mac-and-linux)).

It reads the local iPhone backup that Apple's **Apple Devices** app makes. Every message it has
ever exported goes into one cumulative **archive**, with readable transcripts, offline search
across all the years, and CSV files for Excel. Each run also leaves a small time-stamped folder
with a "what's new since last time" report.

No third-party software, no cloud service, Python standard library only. (On Mac and Linux, one optional add-on
makes thumbnails for iPhone HEIC photos; see [HEIC photo previews](#heic-photo-previews).)

## Features

**Browse and search**
- [All conversations](#all-conversations): one start page, people first, sortable and filterable
- [Conversation transcripts](#conversation-transcripts) with photos, reactions, replies, effects and number changes; group members with their numbers; the date pinned at the top as you scroll
- [Search across every message](#search-across-every-message): whole words, wildcards or regular expressions (with a help page), dates, conversation; photo previews; save results as CSV
- [People vs. automated](#people-vs-automated): verification codes, alerts and businesses kept apart

**Keep everything**
- [Cumulative archive](#exportsarchive-the-main-view): every message ever exported, photos stored once
- [Kept after deletion](#kept-after-deletion): messages deleted from the phone stay, labelled
- [What's new since the last export](#whats-new-since-the-last-export) and the [export history](#export-history)
- [Each run's folder](#each-runs-folder), with [automatic cleanup](#automatic-cleanup-of-daily-folders) after 30 days

**Reports**
- [Contact number history](#report-contact-number-history) and [contact summary](#report-contact-summary)
- [Haven't talked in a while](#report-havent-talked-in-a-while) and [activity over time](#report-activity-over-time)
- [Attachments](#report-attachments) with thumbnails, including [HEIC photos](#heic-photo-previews)
- [Link library](#report-link-library), [edited messages](#report-edited-messages) with their earlier text, and [possible spam](#report-possible-spam)

**Evidence**
- [Legal use guide](#legal-use-guide): step-by-step page with your exports' fingerprints
- [Using exports as evidence](#using-exports-as-evidence): fingerprints, `--verify`, keeping a run's folder, and the limits

**Running it**
- [Quick install](#quick-install) with one command, or [Windows setup](#one-time-setup-windows) by hand, [Mac and Linux](#mac-and-linux), [options](#options)
- [Running on a schedule](#running-on-a-schedule-task-scheduler) with Task Scheduler or cron
- [What changed in each release](CHANGELOG.md)
- [Help inside the archive](#help-inside-the-archive), searchable and offline
- [Troubleshooting a phone the PC doesn't see](#troubleshooting-the-pc-doesnt-see-the-iphone), [encrypted backups](#encrypted-backups) and [getting help](#getting-help-and-feedback)

## Quick install

**Windows:** open **PowerShell** (Start menu, type *PowerShell*), paste this line and press Enter.
No administrator rights are needed.

```
irm https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.ps1 | iex
```

It walks you through everything:

1. Installs Python if needed (with winget, for your user only).
2. Offers to install Apple's **Apple Devices** app from the Microsoft Store.
3. Asks for a folder (default: *Documents\iPhone Messages Export*; a OneDrive folder works well) and
   downloads the script there.
4. Adds **Export iPhone Messages** and **iPhone Messages archive** shortcuts to the Start menu and
   desktop.
5. Offers to run the export every day (Task Scheduler).
6. If an iPhone backup is already on the PC, offers to run the first export and opens the archive.

Run the same line again to **update** to the newest version; your exports are never touched. The
[changelog](CHANGELOG.md) lists what changed in each release. To
**remove** it, run the line and answer **U**: the program files, shortcuts and schedule are removed
and your exports are kept.

**Mac or Linux:** paste this into Terminal (see [Mac and Linux](#mac-and-linux) for the backup step):

```
curl -fsSL https://raw.githubusercontent.com/leducjjr/export-iphone-messages/main/install.sh | sh
```

*Why not a downloadable .exe?* Windows 11's **Smart App Control** blocks programs that aren't
digitally signed, and it can't be bypassed for one app, so an unsigned .exe would simply not run on
many PCs. The installer only uses Python (which is signed) and the script itself, so it works with
Smart App Control turned on. You can read the installers before running them:
[install.ps1](install.ps1), [install.sh](install.sh).

---

## Feature tour

*Every screenshot uses made-up demo data, never real messages.*

### All conversations

The start page: a search box, what's new since the last run, and every conversation, with people
listed first. A panel on the left of every page links to all the pages, grouped as **Messages**,
**People & numbers**, **Activity & content**, and **Exports & evidence**. It moves to the top on narrow
screens and is left out when you print. Columns sort when clicked, and the filter box matches names
or numbers. Counts show new messages and messages no longer on the phone.

![All conversations](docs/images/archive-index.png)

### People vs. automated

Verification codes, alerts, toll-free numbers, sender IDs and system numbers are kept apart from
people. Tick **Show automated** to see them. A conversation can be moved either way in
`conversation_categories.csv`.

![Automated conversations](docs/images/automated.png)

### Conversation transcripts

Laid out like the Messages app: photos inline, reactions, replies, edits and effects.

Each conversation opens with a **members table**: everyone in a group chat (or the contact, in a
one-to-one chat) with their phone numbers or email addresses, written in a readable form such as
`+1 (281) 555-0101`. Someone who isn't in your contacts shows as *(not in contacts)* next to their
number. In group chats every message also shows who sent it and from which number.

![Group members](docs/images/group-members.png)

A divider marks where a contact switched numbers. Each day starts with its date and weekday, and
that date stays pinned at the top of the window while you scroll through the day, so you always
know when the messages on screen were sent.

Long conversations get a **date panel** on the right: every year and month with its message count.
Click a month to jump to it, use **Go to a day**, or the **Oldest** and **Newest** buttons. As you
scroll, the panel highlights the month you're reading. It's hidden on narrow windows and when
printing.

![Date panel](docs/images/conversation-timeline.png)


![Conversation transcript](docs/images/conversation.png)

### Search across every message

Offline search with filters for conversation, people or automated, sent or received, and dates.
Click a date to jump to that message. Words match **whole words** by default, so "cat" finds
"cat" and "cat's" but not "location". Use `*` for any letters (`cat*` finds cats and catering) and
`?` for one letter. Switch to **Anywhere in a word** to match parts of words, or **Regular
expression** for patterns such as `\bcats?\b` or `\d{3}-\d{4}`. The **Search help & pattern
examples** page, linked next to the search box, explains each mode and lists ready-made patterns
(phone numbers, amounts, dates, emails, links) with a **Try it** link for each. You don't need a search word: pick just a date range (and,
for example, **Received**) to list every message from those days. **Save all matches as CSV**
downloads every match, not only the first 500 shown. Photos and link previews show as thumbnails (untick
**Previews** to hide them). **Edited messages only** lists edited messages; their earlier versions
are searchable, shown under each result, and included in the CSV.

![Search](docs/images/search.png)

![Search help](docs/images/search-help.png)

### Help, inside the archive

**Help** in the sidebar has this guide, built in so it works offline. Type a few words in its search
box, such as "deleted from my phone" or "encrypted backup", and it shows the matching parts as you
type, even partway through a word, each with the sentence that matched. Click one to jump to it. It only matches words, with no AI
involved, so it can't make anything up. The same search is on the
[website's Guide](https://exportiphonemessages.org/guide.html).

![Help](docs/images/help.png)

### What's new since the last export

New messages, new conversations, number changes, numbers seen for the first time, and messages
that disappeared from the phone since the previous run.

![What's new](docs/images/whats-new.png)

### Kept after deletion

A message deleted from the phone stays in the archive, labelled with the date it was last seen.

![Message no longer on the phone](docs/images/no-longer-on-phone.png)

### Report: contact number history

Every number or email each contact has used with you, first and last use, which one is current,
and numbers saved on more than one contact card.

![Contact number history](docs/images/number-history.png)

### Report: contact summary

Per contact: messages, first and last, busiest year, who usually starts conversations, typical
reply times (yours and theirs), and messages they sent in group chats.

![Contact summary](docs/images/contact-summary.png)

### Report: haven't talked in a while

People you used to text, longest silence first, with filters for how long and how many messages.

![Haven't talked in a while](docs/images/quiet.png)

### Report: activity over time

Messages per month (sent and received), a weekday-by-hour heatmap of when you text, and a yearly
table. Hover for numbers, and pick one conversation to see just that person or group. Everything is
clickable: a month opens a day-by-day chart for that month, a day or a heatmap square (say,
Thursdays at 3 PM) opens those exact messages in Search, and **Go to a day** jumps straight to one
date.

![Activity over time](docs/images/activity.png)

### Report: attachments

Every photo, video, voice message, link preview and file, with a clickable preview, its type,
date, conversation and sender. Filter by type, by saved vs. iCloud-only, or by name. Photos show a
thumbnail and videos their first frame (loaded as you scroll). iPhone HEIC photos show a JPEG
thumbnail (see [HEIC photo previews](#heic-photo-previews)). Other formats the
browser can't display, such as some iPhone videos, show a labelled tile that still opens the file. iCloud-only items keep their name and date so they can be matched to iCloud for Windows.

![Attachments](docs/images/attachments.png)

### Report: link library

Every web link found in your messages, newest first, with the most-shared websites as one-click
filters. Links open in a new tab; dates open the message.

![Link library](docs/images/links.png)

### Report: edited messages

Every message that was edited after sending (iOS 16 and later), with the original wording, any
versions in between, and the text as it reads now. Filter by text, by people or automated, and by
who edited it. In the conversation itself, an edited message has an **Edited N times: show earlier
text** link that opens the history in place. Also saved as `edits.csv`, and every message in
`messages.csv` has an `earlier_text` column.

![Edited messages](docs/images/edits.png)

### Legal use guide

A step-by-step page in the archive for anyone who may need their messages as evidence: how to keep
an export from being cleaned up, send its fingerprint to an attorney, check later that nothing
changed, make PDF copies of conversations, and what to hand over. It lists every export with its
fingerprint, a **Copy** button, an **Email it** link, and a **Copy check command** button with
the exact command to paste. Details are in [Using exports as evidence](#using-exports-as-evidence).

![Legal use guide](docs/images/evidence.png)

### Report: possible spam

One-on-one senders who aren't in your contacts and whom you never answered, scored by how
junk-like they look (email or international sender, a link, one-off, deleted). Verification codes
and named sender IDs are left out. Includes how to block or report on the iPhone.

![Possible spam](docs/images/spam.png)

### Export history

Every run, newest first: when it ran, which backup it read, how many messages were new, number
changes, messages gone from the phone, and links to that run's folder, what's-new report, summary
and CSV. Runs whose folder was removed by the 30-day cleanup stay listed. A run that re-read the
same backup as the one before is marked *same*, a reminder to back up the phone. Each run's
**fingerprints** link opens its `integrity.json`, and `history.csv` lists every run's fingerprint.

![Export history](docs/images/export-history.png)

### Each run's folder

Every run also leaves a small dated folder with links to the archive, its what's-new report and
the CSV files.

![Daily export folder](docs/images/daily-folder.png)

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
| `attachments.html` / `attachments.csv` | **Attachments**: every photo, video, voice message and file with date, conversation, sender, type, and whether the file is saved in the archive or only in iCloud. |
| `links.html` / `links.csv` | **Link library**: every web link in your messages, with website, sender and the message it came in. |
| `spam.html` / `spam.csv` | **Possible spam**: unknown one-on-one senders you never answered, with a score and the reasons. |
| `history.html` / `history.csv` | **Export history**: every run with its backup date, new messages, number changes, messages gone from the phone, warnings, and links to its folder and what's-new report. The log is kept in `archive.db`, so runs stay listed after their folder is cleaned up. |
| `numbers.html` / `numbers.csv` | **Number history**: every number or email each saved contact has used with you, first and last use, which one is current, and numbers saved on more than one contact card (`shared_numbers.csv`). |
| `contacts.html` / `contacts.csv` | **Contact summary**: per contact you've texted one-on-one: messages sent and received, first and last, busiest year, share of conversations you started, typical reply time (yours and theirs), and messages they sent in group chats. |
| `quiet.html` | **Haven't talked in a while**: contacts sorted by time since the last message, with filters for how long and how many messages you used to exchange. |
| `activity.html` / `activity.csv` | **Activity over time**: messages per month (sent and received), a weekday-by-hour heatmap, and a yearly table, for everyone or one conversation. `activity.csv` has monthly totals. |
| `messages.csv` | Every message in the archive, plus `on_phone`, `first_seen_export`, `last_seen_export` and `removed_from_phone_by`. |
| `conversations.csv` | One row per conversation: category, participants and numbers, counts, first and last message. |
| `archive.db` | The archive itself (SQLite). The HTML and CSV are regenerated from it on every run. |

### `exports/Messages_YYYY-MM-DD_HHMMSS/`: one per run

These are lightweight: no photos or transcripts, which live in the archive.

| File | What it is |
|---|---|
| `index.html` | Links to the archive, the what's-new report and the CSVs. |
| `whats_new.html` / `whats_new.csv` | Changes since the previous run: new messages, new conversations, contacts who started using a different number, numbers seen for the first time, and messages that are no longer on the phone. |
| `messages.csv` | Every message on the phone at the time of this backup, one record each. A message with line breaks spans several lines in a text editor but is still one record: count messages in Excel, or use the export's message count (**On phone** on the Export history page, or `messages_exported` in `export_summary.json`), not by counting lines. Attachment paths point into `../Archive/`. |
| `conversations.csv`, `handles.csv` | Conversations, and every phone number or email with its contact name, at the time of this backup. |
| `raw/` | Snapshot of the original `sms.db` and `AddressBook.sqlitedb` from that backup. |
| `export_summary.txt` / `.json` | Which backup was used, counts and warnings. |
| `integrity.json` | SHA-256 fingerprints of every file above, of the backup files that were read, and of the archive photos this run's messages refer to. See [Using exports as evidence](#using-exports-as-evidence). |

## One-time setup (Windows)

The [quick install](#quick-install) does all of this for you. These are the same steps by hand.
On a Mac or Linux, see [Mac and Linux](#mac-and-linux) instead.

### 1. Get the files

On the GitHub page, click **Code → Download ZIP**, unzip it, and put the folder wherever you
want the exports to live. A OneDrive folder works well if you want to open them from several PCs.
You only need two files: `export_iphone_messages.py` and `export_iphone_messages.bat`
(`export_iphone_messages.sh` on Mac or Linux).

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

### 3. Install Apple Devices

**Apple Devices** is Apple's free Windows app for backing up, updating and syncing an iPhone. It
replaced iTunes for device management on Windows.

1. Open the **Microsoft Store** app (Start menu → type *Microsoft Store*).
2. Search for **Apple Devices**. Check that the publisher is **Apple Inc.**
3. Click **Get** (or **Install**) and wait for it to finish.

Notes:

- It's only offered through the Microsoft Store and needs **Windows 10 or later**. Apple's own
  instructions: [Install the Apple Devices app on Windows](https://support.apple.com/guide/devices-windows/mchl5ded2763/windows).
- If the installer stays on "Retrieving information from the Microsoft Store…", open the Store
  app itself and click **Get** there, rather than using the installer downloaded from the
  Store website.
- If **iTunes** is also installed, use Apple Devices for backups. The script finds backups from
  either app (iTunes keeps them in `%APPDATA%\Apple Computer\MobileSync\Backup`).
- If your PC can't run Apple Devices, iTunes for Windows also works: the script reads its backups too.

### 4. Back up the iPhone to the PC

1. **Connect the iPhone with a cable that carries data** (see
   [Troubleshooting: the PC doesn't see the iPhone](#troubleshooting-the-pc-doesnt-see-the-iphone)).
2. **Unlock the phone.** When it asks **Trust This Computer?**, tap **Trust** and enter your passcode.
3. Open Apple Devices and click your iPhone in the sidebar. On the **General** page:
   - choose **Back up all of the data on your iPhone to this computer**
   - leave **Encrypt local backup** **unchecked** (the script can't read encrypted backups; if
     Apple Devices asks *Do you want backups to be encrypted?*, choose **Don't Encrypt**. To keep
     an encrypted backup too, see [Encrypted backups](#encrypted-backups))
   - click **Back Up Now** and wait. The first backup can take a while.
4. When it's done, **Last backup to this computer** shows today's date.
5. If you use *Messages in iCloud*, first scroll back in an old conversation on the phone so the
   full history has downloaded.

The backup goes to `%USERPROFILE%\Apple\MobileSync\Backup\<device-id>\`. The script finds it by itself.

## Mac and Linux

The script itself runs anywhere Python 3.9+ runs. Only the setup and the launcher differ: use
`export_iphone_messages.sh` instead of the `.bat`.

```
chmod +x export_iphone_messages.sh     # first time only
./export_iphone_messages.sh
```

Check Python with `python3 --version`. If it's missing or older than 3.9, install it from
[python.org](https://www.python.org/downloads/) (Mac) or your package manager (Linux).

**Mac.** Back up in **Finder**: connect the iPhone, select it in the sidebar, choose *Back up all of
the data on your iPhone to this Mac*, leave *Encrypt local backup* off, and click *Back Up Now*.
The script finds the backup in `~/Library/Application Support/MobileSync/Backup`. macOS hides that
folder from Terminal until you allow it: **System Settings > Privacy & Security > Full Disk
Access**, turn on Terminal (or your terminal app), then reopen Terminal. The script tells you if
this is the problem.

**Linux.** There's no Apple app, so make the backup with the free
[libimobiledevice](https://libimobiledevice.org/) tools, for example on Ubuntu or Debian:

```
sudo apt install libimobiledevice-utils usbmuxd
idevicepair pair                          # tap "Trust" on the phone
idevicebackup2 backup --full ~/iphone-backup
./export_iphone_messages.sh --backup ~/iphone-backup/<device-id>
```

The first backup must be unencrypted; if the phone has backup encryption turned on, run
`idevicebackup2 encryption off <password>` first. Support for brand-new iOS versions can lag
behind Apple's own apps, so if pairing or backup fails, update libimobiledevice.

**Scheduling.** Instead of Task Scheduler, use cron (`crontab -e`), for example every day at 7 PM:
`0 19 * * * /path/to/export_iphone_messages.sh`. The Mac and Linux launcher never waits for a key
press, so `--scheduled` isn't needed.

## Running it

Double-click **`export_iphone_messages.bat`**. It finds the newest backup and writes to
`.\exports\` next to the script. When it finishes, open **`exports\index.html`**.

When you double-click it, the window stays open for up to 2 minutes so you can read the summary
(press any key to close it sooner). Typed in an open Command Prompt window, it returns straight
away. Scheduled runs never wait (see [Running on a schedule](#running-on-a-schedule-task-scheduler)).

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

Add these after the file name in the `.bat` (or `.sh`), or run `py export_iphone_messages.py --help`.

| Option | Effect |
|---|---|
| `--output-root PATH` | Where the `Archive` and `Messages_*` folders go (the `.bat` uses `.\exports`). |
| `--backup PATH` | Use a specific backup folder instead of the newest one, for example `%USERPROFILE%\Apple\MobileSync\Backup\<device-id>`. |
| `--since YYYY-MM-DD` | Only read messages on or after this date. The archive keeps everything older, and nothing is marked "no longer on phone" on such a run. |
| `--no-attachments` | Don't copy photos, videos or files, which makes it much faster and smaller. |
| `--no-thumbnails` | Don't make JPEG thumbnails for HEIC photos. |
| `--no-compare` | Skip the what's-new comparison with the previous export. |
| `--keep-days N` | Delete daily folders older than N days (default 30; `0` = keep all). |
| `--categories PATH` | Category overrides file. Default: `conversation_categories.csv` next to the script. |
| `--scheduled` | Never wait at the end, even when the window is visible. Use this from Task Scheduler. |
| `--list-backups` | List the backups found and exit. |
| `--verify FOLDER` | Check a `Messages_*` folder against its fingerprints and exit (see [Using exports as evidence](#using-exports-as-evidence)). |
| `--check-update` | Check GitHub for a newer version, list what's new, and ask before running the installer (see [Checking for updates](#checking-for-updates)). |

### HEIC photo previews

iPhones save most photos as HEIC, which Chrome, Edge and Firefox can't show, so the script makes a
small JPEG thumbnail of each saved HEIC photo in `Archive\thumbs\`. The first run can take a few
minutes for thousands of photos. Later runs only convert new photos. The thumbnails appear on the
attachments page and in the conversations, and clicking one opens the original photo.

- **Windows:** nothing to install. The script uses Windows' own photo decoder, the same one the
  Photos app uses. It needs **HEIF Image Extensions** and **HEVC Video Extensions** from the
  Microsoft Store, which most PCs already have. If they're missing, the run says so.
- **Mac and Linux:** install two free packages once (Python 3.11 or newer):
  `python3 -m pip install pillow pillow-heif`.

Without a decoder, the run prints a one-line tip and carries on, and HEIC photos show as a labelled
tile. Use `--no-thumbnails` to skip this step.

**Windows Smart App Control.** On PCs with Smart App Control turned on, Windows blocks the
pillow-heif package ("Part of this app has been blocked") because its files aren't digitally
signed. You don't need pillow-heif on Windows, so you can ignore that or uninstall it with
`py -m pip uninstall pillow-heif`.

### Checking for updates

The app never checks for updates by itself: it only contacts GitHub when you ask. Two ways:

- In the archive, **Help → Check for updates** has a **Check for updates** button. It downloads the
  latest script and changelog from GitHub, compares them with your copy, and lists what's new. If
  there's an update, it shows the install command with a **Copy** button: paste it into PowerShell
  (Windows) or Terminal (Mac and Linux) and answer **I** (install or update). Your exports, shortcuts and
  daily schedule are kept. A web page can't run programs, so the page shows the command rather than
  running it.
- In a console window in the program's folder, run `export_iphone_messages.bat --check-update`
  (`./export_iphone_messages.sh --check-update` on Mac and Linux). It does the same check, then asks
  **Update now? [y/N]** and runs the installer only if you answer **y** (on Windows, in a new window).

Nothing about your messages is sent: the check only downloads two files from GitHub.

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

## Encrypted backups

The script reads only **unencrypted** backups. An encrypted backup also saves your passwords,
Health and HomeKit data, so you may want one for restoring the phone. Before deciding, know this:

**Apple Devices (and Finder on a Mac) keeps one backup per phone, in one folder.** Turning on
*Encrypt local backup* makes the next backup replace the unencrypted one. From then on the export
stops with "This backup is encrypted" and nothing new reaches the archive. The archive itself is
safe; it just stops growing.

You can have both. Pick one of these:

**Option 1: iCloud Backup for restoring, a local unencrypted backup for the archive (simplest).**
Turn on iCloud Backup on the phone (*Settings > [your name] > iCloud > iCloud Backup*). iCloud
backups are encrypted by Apple, and restoring a phone from one brings back what an unencrypted
computer backup leaves out. Keep the backup on the computer unencrypted for this tool.

**Option 2: an occasional encrypted copy, kept somewhere else.** For example once a month:

1. In Apple Devices, tick **Encrypt local backup**, set a password **you won't lose** (without it the
   backup can't be restored), and click **Back Up Now**.
2. When it finishes, close Apple Devices. Copy the phone's whole backup folder, for example
   `%USERPROFILE%\Apple\MobileSync\Backup\00008150-...`, to somewhere **outside** the `Backup` folder,
   such as `Documents\iPhone encrypted backup 2026-12`. Copy, don't move.
3. Open Apple Devices again, untick **Encrypt local backup** (it asks for the password), and click
   **Back Up Now**. The regular folder now holds an unencrypted backup again, and the daily export
   carries on.

To restore the phone from the encrypted copy later, put that folder back into the `Backup` folder
first (rename or move the current one aside), then use **Restore Backup** in Apple Devices.

Keep encrypted copies out of the `Backup` folder: the script uses the newest backup it finds there,
and stops if that one is encrypted. On a Mac the folder is
`~/Library/Application Support/MobileSync/Backup`; on Linux, `idevicebackup2 encryption on|off`
switches encryption.

## Using exports as evidence

Message exports can matter in legal matters such as custody, employment, harassment or contract
disputes. The archive's **Legal use guide** page (`Archive\evidence.html`, linked from every page)
walks through these steps with your own exports, fingerprints and ready-to-paste commands. This tool helps you **find and organise** messages, and it records fingerprints so you
can show later that an export hasn't been changed. It is not legal advice, and it is not a
forensic tool. Ask your attorney what they need before relying on it.

### What each run records

Every run writes **`integrity.json`** into its `Messages_*` folder, with:

- the date and time of the export, the computer's name, the phone's name, model, iOS version and
  device ID, and when the backup was made
- a **SHA-256 fingerprint** of every file in the run folder (`messages.csv`, the `raw/` database
  copies, the what's-new report, the summary)
- fingerprints of the backup files that were read (`sms.db`, the address book, `Manifest.db`,
  `Info.plist`, `Manifest.plist`), and whether the `raw/` copies were identical to them
- fingerprints of the archive photos and files this run's messages refer to (also kept in
  `Archive\attachment_hashes.csv`)
- the fingerprint of the script itself, so you can show which version made the export

A fingerprint is a 64-character code calculated from a file's exact contents. Changing even one
character of the file gives a completely different code. At the end of each run the script prints
the fingerprint of `integrity.json` itself, and the [export history](#export-history) keeps it.

### Checking a folder later

```
py export_iphone_messages.py --verify "exports\Messages_2026-12-04_113743"
```

It recalculates every fingerprint and lists any file that is **CHANGED** or **MISSING**:

```
Checking exports\Messages_2026-12-04_113743
  Fingerprint of integrity.json: 6ff1c964d2313a92...
  At export time, raw/sms.db was identical to the backup file.
  15 file(s) unchanged, 0 changed, 0 missing.
  RESULT: every file matches its recorded fingerprint.
```

Anyone can also check a single file without this script: in PowerShell,
`Get-FileHash "raw\sms.db"` (SHA-256 is the default), or on a Mac, `shasum -a 256 raw/sms.db`.
Compare the result with the value in `integrity.json`.

### Keeping a run's folder

Daily folders are deleted after 30 days. To keep one for good, create an empty file named **`KEEP`**
inside it: in File Explorer, right-click inside the folder, choose **New > Text Document**, and name
it `KEEP` (a hidden `.txt` ending is fine). The cleanup never deletes a folder that has one. You can also copy the
whole folder somewhere safe, such as a USB drive. Fingerprints don't depend on where the files are.

### Making it stronger

A fingerprint proves the files haven't changed **since it was recorded**. It doesn't prove when it
was recorded, because whoever controls the computer could redo the export. To pin down the date,
send the run's fingerprint (the last lines of the output, or the `integrity_sha256` column in
`Archive\history.csv`) to someone else right away, for example by email to your attorney or to
yourself at a different provider. Their copy is independent proof that those exact files existed
by then.

### What it can't show

- Messages deleted from the phone before a backup was made were never exported. The archive only
  keeps what it has seen.
- An unsent message keeps no text, and edit history is only what the phone kept.
- Photos that live only in iCloud aren't in the backup. They're listed by name only.
- The HTML pages and CSV files are readable copies made from the database. The strongest record
  is the `raw\sms.db` copy, together with its fingerprint and the fact that it matched the backup.
- A court or the other side may still ask for a forensic extraction made directly from the phone.

## People vs. automated

Conversations are sorted automatically:

- **Automated:** short codes (for example `55555`), sender IDs with letters, toll-free numbers
  (800, 833, 844, 855, 866, 877, 888), carrier or system numbers (including any number of 12 or
  more digits without a `+` country code, even if it's saved as a contact), and unknown email
  senders you never replied to.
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

## Troubleshooting: the PC doesn't see the iPhone

Symptom: you plug in the phone, it charges, but Apple Devices still shows *Connect a Device* and
the phone never asks *Trust This Computer?*

### 1. The cable: charging-only vs. data cables

Many USB cables, especially cheap ones and the ones bundled with chargers, power banks, earbuds and
gadgets, only carry **power**. They have no data wires, so the phone charges but the PC never sees it.
This is the most common cause.

- **Apple's own cables carry data.** The USB-C cable that comes with USB-C iPhones (iPhone 15 and
  later) supports charging **and** data at USB 2 speed, which is plenty for backups
  ([Apple: Charge and connect with the USB-C connector on your iPhone](https://support.apple.com/105099)).
  Apple's Lightning cables for older iPhones also carry data. An Apple cable that doesn't work is
  usually damaged; try another one.
- **Third-party cables vary.** Hints that a cable carries data:
  - it's labelled with a data speed (*480 Mbps*, *5/10/20/40 Gbps*, *USB 3*, *SuperSpeed*) or a
    Thunderbolt logo; a wattage alone (*60W*, *100W*) says nothing about data
  - its USB-A end has a **blue** tongue or extra contacts (USB 3), which always carry data
  - it's thick and well made rather than very thin
- **The quickest test:** unlock the phone and plug it in. If *Trust This Computer?* appears, the
  cable carries data.
- **A USB cable tester** (about $15, LED boards that show which wires are connected) can sort a
  drawer of cables: if the **D+ / D−** pins (A6/A7 on USB-C boards) light up, the cable carries data.

### 2. The port

- Plug **directly into the PC**. Avoid hubs, docks, monitor ports, keyboard ports and front-panel
  ports. A port on the back of a desktop is most reliable.
- Try a different port. USB 3 ports (often blue, or marked *SS*) work fine; USB 2 ports do too.

### 3. The phone

- **Unlock it** before plugging in, and keep it unlocked until *Trust This Computer?* appears.
  A locked iPhone may refuse data connections.
- If you tapped **Don't Trust** by mistake: on the iPhone, **Settings → General → Transfer or Reset
  iPhone → Reset → Reset Location & Privacy**, then plug in again.

### 4. Windows and the Apple Devices app

- **Restart the PC** after installing Apple Devices. Its background service and USB driver
  sometimes don't start until a reboot.
- Open **Device Manager** (right-click Start) with the phone plugged in:
  - *Apple iPhone* under **Portable Devices**, or *Apple Mobile Device USB Driver* under
    **Universal Serial Bus devices**: Windows sees the phone. Restart Apple Devices.
  - The same with a **yellow warning icon**: the driver didn't install. Uninstall and reinstall
    Apple Devices from the Microsoft Store, then restart.
  - **Nothing appears at all**, even under *Other devices*: almost always the cable or the port.
- Update Windows (**Settings → Windows Update**) and Apple Devices (**Microsoft Store → Library →
  Get updates**).

### Backing up over Wi-Fi

After one successful cable connection, you can tick **Show this iPhone when on Wi-Fi** in Apple
Devices. The phone can then sync when it's on the same network as the PC and Apple Devices is open.
This is handy for scheduled exports.

## Good to know

- **Encrypted backups aren't supported.** Turn encryption off in Apple Devices and back up again.
  To keep an encrypted backup as well, see [Encrypted backups](#encrypted-backups).
- **"Not in backup" attachments:** with Messages in iCloud, older photos may live only in iCloud.
  The transcript lists them by name. iCloud for Windows can download the photo library separately.
- **Empty placeholder rows:** some databases contain blocks of rows with no date, text or
  attachment, usually left over from moving between phones. They're skipped and counted in the summary.
- **Phone number spellings:** `8325550123`, `18325550123` and `+18325550123` are treated as the
  same number, so their threads merge into one conversation, as on the phone.
- **Disk space:** photos are stored once in the archive. Each daily folder holds a copy of the
  messages database (`raw/`), so old daily folders are cleaned up after 30 days (see above).
- **Privacy:** the app reads your backup and writes the archive on your own computer, and sends
  nothing anywhere. The only time it goes online is when you ask it to
  [check for updates](#checking-for-updates). Exports contain your private messages: keep them out of
  this repository (`exports/` is git-ignored) and be careful where they sync.

## Getting help and feedback

- **Questions or setup help:** ask in [Discussions](https://github.com/leducjjr/export-iphone-messages/discussions).
- **Something broken:** open a [bug report](https://github.com/leducjjr/export-iphone-messages/issues/new/choose).
- **Ideas:** open a [feature idea](https://github.com/leducjjr/export-iphone-messages/issues/new/choose).
- **Security problems:** report them [privately](https://github.com/leducjjr/export-iphone-messages/security/advisories/new)
  (see [SECURITY.md](SECURITY.md)).

**Everything posted on GitHub is public.** Your exports hold your private messages and other
people's names and phone numbers, so never post screenshots of your own archive or attach exported
files. The text from the export window, with names and numbers replaced by `XXX`, is usually all
that's needed. More in [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE): free to use, copy, change and share, including commercially, as long as the copyright
and license notice stay with it. The software comes **without any warranty**: check important
exports yourself, and see [Using exports as evidence](#using-exports-as-evidence) for what it can
and can't show.

## Acknowledgements

- [chcbz](https://github.com/chcbz) pointed out that "one row per message" can mislead anyone who
  counts lines in `messages.csv`, since a message with line breaks spans several lines
  ([discussion](https://github.com/leducjjr/export-iphone-messages/discussions/1)).
- [imessage-exporter](https://github.com/ReagentX/imessage-exporter) by ReagentX documents how
  iOS stores edit history in `message_summary_info`. This project's edited-messages feature is based
  on that format description (no code was copied).

## Development

What's planned next: see [`docs/ROADMAP.md`](docs/ROADMAP.md).

- The website lives in `docs/`. Its Guide and What's new pages (`docs/guide.html`, `docs/changes.html`)
  are made from this README and `CHANGELOG.md` by `python tests/make_site_pages.py`; don't edit them by hand.

- `export_iphone_messages.py` is a single file using only the standard library. HEIC thumbnails
  use Windows' own decoder through `ctypes` on Windows, and optional `pillow` + `pillow-heif`
  elsewhere.
- `tests/smoke_test.py` builds a fake backup (`tests/make_mock_backup.py`), runs several exports
  (before and after changes on the phone, rebuilding a deleted archive, seeding from an
  early-version export folder, cleanup) and checks the results. With `pillow-heif` installed
  it also checks real and damaged HEIC thumbnails. The Windows decoder can only be tested on
  Windows: run an export there and look for `made with Windows (N)`. Run `python tests/smoke_test.py` before committing changes.
- `tests/make_screenshots.py` regenerates the README screenshots from made-up demo data (needs
  `pip install playwright` and `python -m playwright install chromium`; dev only).
- See [`CLAUDE.md`](CLAUDE.md) for architecture, design decisions and the roadmap, and
  [`docs/sms-db-notes.md`](docs/sms-db-notes.md) for the quirks of Apple's Messages database.
