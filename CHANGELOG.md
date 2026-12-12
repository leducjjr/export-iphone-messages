# Changelog

What changed in each release of export_iphone_messages. The installers always download the newest
version, so to update, run the [install command](README.md#quick-install) again. Your exports and
archive are kept.

Version numbers: the last number goes up for fixes (1.2.**1**), the middle one for new features
(1.**3**.0).

## Unreleased

- **Check for updates, only when you ask.** **Help → Check for updates** in the archive compares your
  copy with the latest on GitHub, lists what's new and shows the update command to copy. In a console,
  `--check-update` does the same and asks before running the installer. The app never checks by itself.
- **Help, inside the archive.** A new **Help** page in the sidebar holds the guide, works offline,
  and has a search box: results appear as you type, even partway through a word, with no AI
  involved. The website's Guide has the same search.
- **Messages imported from other sources.** The archive can now hold messages added by a separate
  import tool (for example from an old Android phone's backup), kept in an `Imported_...` folder next
  to the daily folders. They're labelled with their own service (such as "Android SMS"), named from
  your current contacts on every export, never marked "no longer on the phone", and restored if the
  archive is ever rebuilt.
- **Green bubbles for sent MMS**, like SMS.
- **Website: readable Guide and What's new pages.** The website now has its own copies of the README
  and this changelog, so they open on a phone without a GitHub account or sign-in. The site's
  links point there; GitHub is linked only for Issues, Discussions, the license and the installers.
  The site also has a `sitemap.xml` and `robots.txt`, so search engines find every page.
- **Clearer wording on counting messages.** The Legal use guide and README now say `messages.csv`
  has one record per message, and that a message with line breaks spans several lines in a text
  editor, so count messages in Excel or with the export's own count, not by counting lines.

## v1.2.0 (2026-12-04)

- **Date stays at the top of conversations.** Each day now starts with its date and weekday
  ("Sat 2024-02-10"), and that date stays pinned at the top of the window while you scroll through
  the day, so you always know when the messages on screen were sent.
- **Changelog.** This file, so you can see what changed in each release.

## v1.1.0 (2026-12-04)

- **Date panel on long conversations.** Conversations with 150 or more messages over two or more
  months get a panel on the right listing years and months, with message counts. Click a month to
  jump to it, use **Go to a day**, or jump to the **Oldest** or **Newest** message. The panel
  highlights the month you're reading.
- **Exact conversation match in Search.** Picking a conversation on the Search page now shows only
  that conversation, not also longer names that contain it.
- **Encrypted backups explained.** If the backup is encrypted, the export stops with a clear message
  and a link to [steps for keeping an encrypted backup](README.md#encrypted-backups) alongside the
  unencrypted one this tool reads. The archive is never touched when this happens.

## v1.0.0 (2026-12-04)

The first official release.

- **Messages:** readable transcripts with photos, reactions, replies and effects; a cumulative
  archive that keeps messages deleted from the phone; people and automated senders kept apart;
  differently written numbers merged into one conversation.
- **Search:** offline, by words, dates, conversation, or sent/received; whole words with `*` and `?`
  wildcards, or regular expressions with a help page; photo previews; every match saved to CSV.
- **Reports:** contact summary, number history, haven't talked in a while, clickable activity over
  time, attachments with thumbnails (including HEIC photos), link library, edited messages with
  their earlier text, possible spam.
- **Exports and evidence:** what's new since the last export, export history, SHA-256 fingerprints,
  a `--verify` check, and a step-by-step Legal use guide.
- **Install:** one-command installers for Windows, Mac and Linux, with an optional daily run.
