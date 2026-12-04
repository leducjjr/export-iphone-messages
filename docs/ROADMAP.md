# Roadmap: what's in the works

Reports and features planned for the exporter. Each new report becomes its own page linked from
`Archive/index.html`, with sortable, filterable tables and a CSV when the data is tabular.

Status: **Done** · **Next** · **Planned**

## Done

| # | Item | Notes |
|---|---|---|
| 1 | **What's new since last export** | `whats_new.html` / `whats_new.csv` in each daily folder, with a banner on the index. Shows new messages per conversation, new conversations, contacts who started using a different number, numbers seen for the first time, and messages no longer on the phone. |
| 2 | **Search page** | Offline search across every message in the archive, with filters for conversation (type to filter), people or automated, sent or received, and dates. Results link to the exact message. |
| 9 | **Automated vs. personal** | Short codes, sender IDs, toll-free and carrier numbers, and unknown email senders are separated from people. Overrides go in `conversation_categories.csv`. |
| – | **Cumulative archive** | One view of every message ever exported. Messages deleted from the phone are kept and labelled. Photos are stored once. |
| – | **Daily folder cleanup** | Daily folders older than 30 days are removed automatically, with safeguards. |

## Planned

### Most useful for regular runs

**3. Contact number history.** Every contact with each number or email they've used, and the first
and last date for each, so contacts who switched phones are all on one page. Also flags numbers
shared by more than one contact (for example, a family landline).

### People and patterns

**4. Contact summary.** Per person: messages sent and received, first and last contact, busiest
year, who usually starts conversations, and typical reply time (yours and theirs).

**5. Haven't talked in a while.** People you used to text regularly, sorted by how long it's been
since the last message.

**6. Activity over time.** Messages per month across all years, plus an hour-of-day by day-of-week
chart showing when you text most.

### Content

**7. Link library.** Every shared link (link previews), grouped by website and conversation.

**8. Attachment index.** Every photo, video and file with its date, sender and conversation,
including the ones that are only in iCloud, so they can be matched to iCloud for Windows.

**10. Possible spam.** Random email senders, unexpected international numbers and other one-off
unknown contacts, gathered on one page.

## Suggested order

**Next:** 3 (contact number history). It builds directly on the per-message phone numbers already
in the archive.

Then 4 and 5, which share the same per-contact numbers, then 6, 8, 7 and 10.

## Ideas noted along the way

- Hide your own other numbers (for example, a second phone saved on your own contact card) from
  group member lists, as an option.
- Decode edit history (`message_summary_info`) so edited messages can show their earlier text.
- Quieter console output on scheduled runs when nothing has changed.
