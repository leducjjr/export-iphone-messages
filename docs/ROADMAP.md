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
| 9 | **Automated vs. personal** | Short codes, sender IDs, toll-free and carrier numbers, and unknown email senders are separated from people. Overrides go in `conversation_categories.csv`. |
| – | **Export history** | `history.html` / `history.csv`: every run with links to its folder and what's new; kept in `archive.db` so cleaned-up runs stay listed. |
| – | **Cumulative archive** | One view of every message ever exported. Messages deleted from the phone are kept and labelled. Photos are stored once. |
| – | **Daily folder cleanup** | Daily folders older than 30 days are removed automatically, with safeguards. |

## Planned

### Content

**7. Link library.** Every shared link (link previews), grouped by website and conversation.

**8. Attachment index.** Every photo, video and file with its date, sender and conversation,
including the ones that are only in iCloud, so they can be matched to iCloud for Windows.

**10. Possible spam.** Random email senders, unexpected international numbers and other one-off
unknown contacts, gathered on one page.

## Suggested order

**Next:** 8 (attachment index), then 7 (link library) and 10 (possible spam).

## Ideas noted along the way

- Hide your own other numbers (for example, a second phone saved on your own contact card) from
  group member lists, as an option.
- Decode edit history (`message_summary_info`) so edited messages can show their earlier text.
- Quieter console output on scheduled runs when nothing has changed.
