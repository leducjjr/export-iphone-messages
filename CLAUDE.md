# CLAUDE.md: context for future development sessions

## What this project is

A personal tool that exports iPhone Messages from a **local, unencrypted iPhone backup** on
Windows into browsable HTML, offline search, and CSV. It is run **repeatedly** (manually or from
Task Scheduler). Each run writes a new `Messages_YYYY-MM-DD_HHMMSS` folder and compares itself
with the previous one.

User-facing documentation: `README.md`. Database quirks: `docs/sms-db-notes.md`.

## How the owner uses it

- Windows PCs. The script folder lives in a OneDrive-synced folder so it is reachable from several
  machines. The `.bat` writes to `.\exports` next to the script, so exports sync too. The iPhone
  backup itself is local to the one PC the phone is plugged into.
- Backups come from the **Apple Devices** app (Microsoft Store), which keeps one backup per device in
  `%USERPROFILE%\Apple\MobileSync\Backup\<UDID>\` and overwrites it on every backup.
- Python is installed with winget and run with the `py` launcher.
- Photos and videos are also synced separately with iCloud for Windows, so attachments missing from
  the backup are acceptable. They are listed by name, not treated as errors.
- The owner is a software developer. They review the HTML and CSV output closely and report
  issues with screenshots.

## Hard rules

- **No personal data in this repo.** It is public. Never commit exports, `sms.db`, address books,
  real names or phone numbers, or `conversation_categories.csv`. Tests use only the made-up data in
  `tests/make_mock_backup.py`.
- **Standard library only**, Python 3.9+. No pip installs required to run.
- **Never modify the backup.** Databases are copied into `raw/` and read from the copy.
- **Each run makes a new folder.** Never overwrite or edit earlier exports. They are the history.
- Keep `export_iphone_messages.py` as a single file, so the owner can copy one `.py` and one `.bat`.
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
6. **build_whats_new**: diff against the previous export by `guid`. Writes `whats_new.csv` and
   returns page HTML, the index banner and per-conversation new counts.
7. **run_export**: the pipeline.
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
   - Write the CSVs, transcripts (anchors `id='m<ROWID>'`, NEW tags, number-change dividers),
     `search_data.js`, `search.html`, `whats_new.*`, `index.html` and the summary.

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
- **Automated vs. people** is decided from the handles, never from contact names. Businesses
  saved with ordinary phone numbers stay in People unless overridden.
- **Search data** is a JS file with compact arrays (`window.CONVS`, `window.MSGS`). Results are
  capped at 500 rows for speed. Words are ANDed. `"quotes"` search for an exact phrase.

## Testing

```
python tests/smoke_test.py
```

This builds a fake backup in `tests/_work` (git-ignored), runs a "before" and an "after" export,
and checks: attributedBody decoding, contact names, tapbacks, replies, edits, effects, recovered
placeholder dates, skipped stubs, app-message labels, attachments (copied and missing), number
merging, per-message numbers, number-change dividers, unique file names, every classification
rule and the override file, and every what's-new count.

To look at the pages, open `tests/_work/exports/Messages_*/index.html`.

## Roadmap (agreed with the owner, not built yet)

1. ~~What's new since last export~~ (done)
2. ~~Search page~~ (done)
3. Contact number history: every contact, each number used, first and last date, and numbers shared by contacts.
4. Contact summary: sent and received per person, first and last contact, busiest year, who starts
   conversations, typical reply times.
5. "Haven't talked in a while": people you used to text often, by time since the last message.
6. Activity over time: messages per month, and an hour-of-day by weekday heatmap.
7. Link library: shared links grouped by website and conversation.
8. Attachment index: every attachment with date, sender and conversation, including the ones
   missing from the backup.
9. ~~Automated vs. personal~~ (done)
10. Possible spam: unknown one-off senders, foreign numbers, random email senders.

New reports should be separate HTML pages linked from `index.html`, with sortable and filterable
tables, plus a CSV when the data is tabular.
