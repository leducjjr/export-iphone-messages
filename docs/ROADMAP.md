# Roadmap: what's in the works

Reports and features planned for the exporter. Each new report becomes its own page linked from
`Archive/index.html`, with sortable, filterable tables and a CSV when the data is tabular.

Status: **Done** · **Next** · **Planned**

## Done

| # | Item | Notes |
|---|---|---|
| 1 | **What's new since last export** | `whats_new.html` / `whats_new.csv` in each daily folder, with a banner on the index. Shows new messages per conversation, new conversations, contacts who started using a different number, numbers seen for the first time, and messages no longer on the phone. |
| 2 | **Search page** | Offline search across every message in the archive, with filters for conversation (type to filter), people or automated, sent or received, and dates. Results link to the exact message. |
| 3 | **Contact number history** | `numbers.html` / `numbers.csv`: each number per contact with first/last use and current/earlier status; `shared_numbers.csv` for numbers saved on several cards. |
| 4 | **Contact summary** | `contacts.html` / `contacts.csv`: counts, first/last, busiest year, who starts conversations (8-hour gap), median reply times within 24 hours, group-chat messages. |
| 5 | **Haven't talked in a while** | `quiet.html`: longest silence first, measured to the latest backup, filterable by silence length and message count. |
| 6 | **Activity over time** | `activity.html` / `activity.csv`: monthly stacked bars (sent/received), weekday-by-hour heatmap, yearly table; everyone, people, automated, or one conversation. |
| 7 | **Link library** | `links.html` / `links.csv`: every link with website, sender and message; top websites as one-click filters. |
| 8 | **Attachment index** | `attachments.html` / `attachments.csv`: every attachment, type, saved vs. iCloud-only, optional thumbnails. |
| 9 | **Automated vs. personal** | Short codes, sender IDs, toll-free and carrier numbers, and unknown email senders are separated from people. Overrides go in `conversation_categories.csv`. |
| – | **Export history** | `history.html` / `history.csv`: every run with links to its folder and what's new; kept in `archive.db` so cleaned-up runs stay listed. |
| 10 | **Possible spam** | `spam.html` / `spam.csv`: unknown 1:1 senders never answered, scored (email/international +2, link +1, one-off +1, deleted +1). |
| – | **Cumulative archive** | One view of every message ever exported. Messages deleted from the phone are kept and labelled. Photos are stored once. |
| – | **HEIC photo previews** | Windows decodes with its own codecs (no install); Mac/Linux use optional `pillow` + `pillow-heif`. Cached JPEG thumbnails (`Archive/thumbs`) on the attachments page and in transcripts. |
| – | **Edited messages** | `edits.html` / `edits.csv`: original, in-between and current text of edited messages, decoded from `message_summary_info`; transcripts show the earlier text in place; `earlier_text` column in `messages.csv`. |
| – | **Integrity fingerprints** | `integrity.json` per run (SHA-256 of run files, backup sources, attachments, the script), fingerprint in the export history, `--verify FOLDER`, `KEEP` marker; README section "Using exports as evidence"; in-archive **Legal use guide** page (`evidence.html`). |
| – | **Search improvements** | List by dates or conversation without a word, save all matches as CSV, photo previews, edited-messages filter with earlier versions. |
| – | **One-command installers** | `install.ps1` (Windows: Python via winget, Apple Devices, shortcuts, daily schedule, first export, update and uninstall) and `install.sh` (Mac/Linux). No .exe because Smart App Control blocks unsigned programs. |
| – | **Conversation date panel** | Long transcripts get a right-hand panel of years and months (with counts) to jump to, Go to a day, Oldest/Newest, and the current month highlighted while scrolling. |
| – | **Sticky date in transcripts** | Each day's date (with weekday) stays pinned at the top of a conversation while you scroll through that day. |
| – | **Daily folder cleanup** | Daily folders older than 30 days are removed automatically, with safeguards. |
| – | **Help inside the archive** | A searchable Help page in the sidebar (the guide, offline, no AI), with the same search on the website's Guide; adopted from Hearthvault. |

## Planned

Nothing planned. Every roadmap item is done, and the owner is happy with the tool as it is
(December 2026). New ideas go below; check with the owner before starting one.

## Ideas noted along the way

None open.

## Decided against

- Hiding your own other numbers (for example, a second phone saved on your own contact card) from
  group member lists.
- Quieter console output on scheduled runs when nothing has changed.
