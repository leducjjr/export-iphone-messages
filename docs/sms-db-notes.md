# Notes on Apple's Messages database (sms.db) in an iPhone backup

These were collected while building this tool against real iOS 18–27 backups. Schemas vary by iOS
version, so the exporter checks which columns exist (`PRAGMA table_info`) before selecting them.

## Finding files in a backup

- Backup folder: `%USERPROFILE%\Apple\MobileSync\Backup\<UDID>\` (Apple Devices app), or
  `%APPDATA%\Apple Computer\MobileSync\Backup\` (older iTunes).
- `Manifest.db` → table `Files(fileID, domain, relativePath, …)`. A file lives at
  `<backup>\<fileID[:2]>\<fileID>`.
- Messages database: domain `HomeDomain`, path `Library/SMS/sms.db`
  (fileID `3d0d7e5fb2ce288813306e4d4636395e047a3d28`).
- Address book: `HomeDomain`, `Library/AddressBook/AddressBook.sqlitedb`
  (fileID `31bb7ba8914766d4ba40d6dfb6113c8b614be442`). `ABPerson` holds names, `ABMultiValue`
  holds values (property 3 = phone, 4 = email).
- Attachments: domain `MediaDomain`, `Library/SMS/Attachments/…`. In `attachment.filename` they
  appear as `~/Library/SMS/Attachments/…`.
- `Manifest.plist` → `IsEncrypted`. An encrypted backup's Manifest.db can't be read without the password.
  Apple Devices/Finder keep one backup per device (`Backup/<UDID>/`), so turning encryption on replaces
  the unencrypted backup. README "Encrypted backups" explains keeping an encrypted copy outside `Backup/`.
- `Info.plist` → `Device Name`, `Product Version`, `Last Backup Date`.

## Tables used

| Table | Use |
|---|---|
| `message` | One row per message, tapback, or group event |
| `handle` | `id` = phone number or email (spelling varies: `8325550123`, `+18325550123`) |
| `chat` | A thread. `display_name` for named groups, `style` 43 = group, 45 = 1:1 |
| `chat_handle_join` | Thread members |
| `chat_message_join` | Message → thread, plus `message_date` (useful when `message.date` is bad) |
| `chat_recoverable_message_join` | "Recently Deleted" messages (iOS 16+) |
| `attachment`, `message_attachment_join` | Attachments |

## Quirks

- **Dates** count from 2001-01-01 UTC, in nanoseconds on modern iOS (seconds on very old iOS).
- **Placeholder dates**: some rows have `date`, `date_read` and `date_delivered` set to INT64_MIN,
  which naively converts to the year 1708. Use `chat_message_join.message_date` instead. If
  everything is a placeholder and the row has no content, it's an empty stub. One real database
  had about 2,000 of these in a single block of ROWIDs, left over from a phone migration.
- **Text in attributedBody**: on newer iOS, `text` is often NULL and the text sits in
  `attributedBody`, an NSArchiver *typedstream*. After the `NSString` class name comes a `+`
  byte, then a length (one byte, or `0x81` + 2-byte LE, or `0x82` + 4-byte LE), then UTF-8 bytes.
- **U+FFFC** (object replacement character) marks where an attachment sits in the text. Strip it.
- **Tapbacks** are separate rows. `associated_message_type` 2000–2007 add a reaction (2000 love,
  2001 like, 2002 dislike, 2003 laugh, 2004 emphasize, 2005 question, 2006 emoji reaction with
  `associated_message_emoji`, 2007 sticker). 3000–3007 remove one. The target is
  `associated_message_guid`, written as `p:0/<guid>` or `bp:<guid>`.
- **Replies**: `thread_originator_guid` = guid of the message being replied to.
- **Edits and unsends**: `date_edited`, `date_retracted` (iOS 16+). Edit history is in
  `message_summary_info`, a binary plist. Its `ec` key maps each message part (`"0"`, `"1"`, ...)
  to a list of edit events `{d: seconds since 2001, t: attributedBody typedstream}`. The first
  event is the original text and the last is the current text. `rp` lists unsent parts (their
  text isn't kept). Decoded by `decode_edit_history`. (Format as documented by [imessage-exporter](https://github.com/ReagentX/imessage-exporter),
  `imessage-database/src/message_types/edited.rs`.)
- **Group events**: `item_type` 1 = member added or removed (`group_action_type` 0 or 1,
  `other_handle`), 2 = renamed (`group_title`), 3 = left or photo changed.
- **App messages**: `balloon_bundle_id`, for example `com.apple.messages.URLBalloonProvider`
  (link preview) or `…:com.google.Maps.MessagesExtension`. The last `:`-separated part names the app.
- **Effects**: `expressive_send_style_id`, for example
  `com.apple.messages.effect.CKConfettiEffect`.
- **Sent 1:1 messages** usually carry the recipient in `handle_id`. Sent group messages have
  `handle_id` 0.
- **The same person** can appear as several handles and chats: per service (SMS, iMessage, RCS)
  and per number spelling. Canonicalize numbers before grouping.
- **Missing attachments**: with Messages in iCloud and Optimize Storage on, many attachments exist
  only in iCloud. The row is present but the file isn't in Manifest.db.
