#!/usr/bin/env python3
"""
Builds a small fake iPhone backup (same layout as Apple Devices / iTunes makes) so the
exporter can be tested without anyone's real messages.

    python tests/make_mock_backup.py <folder> [before|after]

"before" and "after" are two states of the same phone, used to test the
"what's new since the last export" report:
  after = before + new messages, a contact's third number, a brand-new conversation,
          and one message deleted.

Every name, number and message here is made up.
"""
import datetime as dt
import hashlib
import plistlib
import sqlite3
import sys
from pathlib import Path

APPLE_EPOCH = dt.datetime(2001, 1, 1, tzinfo=dt.timezone.utc)
INT64_MIN = -9223372036854775808


def ns(y, mo, d, h=12, mi=0):
    t = dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc)
    return int((t - APPLE_EPOCH).total_seconds() * 1_000_000_000)


def attributed_body(text):
    """Minimal NSArchiver typedstream holding an NSString, like iOS writes to message.attributedBody."""
    raw = text.encode("utf-8")
    length = bytes([len(raw)]) if len(raw) < 0x80 else b"\x81" + len(raw).to_bytes(2, "little")
    return (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject"
            b"\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + length + raw + b"\x86\x84")


SMS_SCHEMA = """
CREATE TABLE handle(ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
CREATE TABLE chat(ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT, display_name TEXT, service_name TEXT, style INTEGER);
CREATE TABLE chat_handle_join(chat_id INTEGER, handle_id INTEGER);
CREATE TABLE chat_message_join(chat_id INTEGER, message_id INTEGER, message_date INTEGER);
CREATE TABLE chat_recoverable_message_join(chat_id INTEGER, message_id INTEGER, delete_date INTEGER);
CREATE TABLE message(ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB, date INTEGER,
  date_read INTEGER, date_delivered INTEGER, date_edited INTEGER, date_retracted INTEGER, is_from_me INTEGER,
  handle_id INTEGER, service TEXT, subject TEXT, item_type INTEGER, group_title TEXT, group_action_type INTEGER,
  other_handle INTEGER, associated_message_guid TEXT, associated_message_type INTEGER, associated_message_emoji TEXT,
  thread_originator_guid TEXT, expressive_send_style_id TEXT, balloon_bundle_id TEXT, is_audio_message INTEGER,
  cache_has_attachments INTEGER, message_summary_info BLOB);
CREATE TABLE attachment(ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, total_bytes INTEGER);
CREATE TABLE message_attachment_join(message_id INTEGER, attachment_id INTEGER);
"""

# (rowid, id, service)
HANDLES = [
    (1, "+12815550101", "iMessage"),    # Alex Rivera, number 1
    (2, "+12815550102", "iMessage"),    # Alex Rivera, number 2
    (3, "sam@example.com", "iMessage"),  # Sam Lee (email)
    (4, "7135550199", "SMS"),           # same person as handle 5, spelled without +1
    (5, "+17135550199", "iMessage"),
    (10, "55555", "SMS"),               # short code
    (11, "ACME-ALERT", "SMS"),          # alphanumeric sender ID
    (12, "+18885550123", "SMS"),        # toll-free
    (13, "900080001234", "SMS"),        # carrier/system number
    (14, "prize@spam.example", "iMessage"),  # unknown email, never replied
    (15, "771234567890", "SMS"),        # 12-digit system number saved as a contact
]
AFTER_HANDLES = [(6, "+12815550103", "iMessage"), (7, "+19365550177", "SMS")]

# (rowid, guid, chat_identifier, display_name, service, style 43=group 45=1:1, [handle ids])
CHATS = [
    (1, "c1", "+12815550101", None, "iMessage", 45, [1]),
    (2, "c2", "+12815550102", None, "iMessage", 45, [2]),
    (3, "c3", "chat-family", "Family", "iMessage", 43, [1, 3]),
    (4, "c4", "7135550199", None, "SMS", 45, [4]),
    (5, "c5", "+17135550199", None, "iMessage", 45, [5]),
    (10, "c10", "55555", None, "SMS", 45, [10]),
    (11, "c11", "ACME-ALERT", None, "SMS", 45, [11]),
    (12, "c12", "+18885550123", None, "SMS", 45, [12]),
    (13, "c13", "900080001234", None, "SMS", 45, [13]),
    (14, "c14", "prize@spam.example", None, "iMessage", 45, [14]),
    (15, "c15", "771234567890", None, "SMS", 45, [15]),
    (20, "c20", "chat-long-1", "Z" * 85, "SMS", 43, [1, 3]),        # two long names that shorten
    (21, "c21", "chat-long-2", "Z" * 85 + "Y", "SMS", 43, [1, 3]),  # to the same file name
]
AFTER_CHATS = [(6, "c6", "+12815550103", None, "iMessage", 45, [6]),
               (7, "c7", "+19365550177", None, "SMS", 45, [7])]


def edit_history(*versions):
    """message_summary_info plist for an edited message: (ns time, text) pairs, original first."""
    return plistlib.dumps({"otr": {"0": {}}, "ep": [0],
                           "ec": {"0": [{"d": t // 1_000_000_000, "t": attributed_body(x)} for t, x in versions]}},
                          fmt=plistlib.FMT_BINARY)


def M(rowid, chat, text, when, from_me=0, handle=0, service="iMessage", **kw):
    row = dict(ROWID=rowid, guid=f"g{rowid}", text=text, date=when, date_read=when, date_delivered=when,
               is_from_me=from_me, handle_id=handle, service=service, item_type=0, cache_has_attachments=0)
    row.update(kw)
    return chat, row


MESSAGES = [
    M(1, 1, "Hi, this is Alex", ns(2024, 1, 5, 14), handle=1),
    M(2, 1, None, ns(2024, 1, 5, 15), from_me=1, attributedBody=attributed_body("Text kept only in attributedBody")),
    M(3, 1, "￼", ns(2024, 1, 6, 9), handle=1, cache_has_attachments=1),          # photo in backup
    M(4, 1, None, ns(2024, 1, 6, 10), from_me=1, associated_message_guid="p:0/g1", associated_message_type=2000),
    M(5, 1, "Edited message", ns(2024, 1, 7, 9), handle=1, date_edited=ns(2024, 1, 7, 9, 5),
      message_summary_info=edit_history((ns(2024, 1, 7, 9), "Edited mesage"), (ns(2024, 1, 7, 9, 3), "Edited message, take 2"),
                                        (ns(2024, 1, 7, 9, 5), "Edited message"))),
    M(6, 2, "New phone, same Alex", ns(2025, 3, 1, 10), handle=2),
    M(7, 2, 'Got it, "saved"\n\nThanks!', ns(2025, 3, 1, 11), from_me=1, handle=2, thread_originator_guid="g6"),  # comma, quotes, blank line
    M(8, 3, "Welcome to the family chat", ns(2024, 6, 1, 10), handle=3,
      expressive_send_style_id="com.apple.messages.effect.CKConfettiEffect"),
    M(9, 3, None, ns(2024, 6, 1, 11), from_me=1, item_type=2, group_title="Family"),
    M(10, 3, "Missing photo", ns(2024, 6, 2, 12), handle=1, cache_has_attachments=1),  # photo only in iCloud
    M(11, 3, "Date was a placeholder", INT64_MIN, handle=3),                         # recovered from join date
    M(12, 4, "SMS spelling", ns(2023, 4, 1, 8), handle=4, service="SMS"),
    M(13, 5, "iMessage spelling", ns(2023, 4, 2, 8), handle=5),
    M(14, 3, None, ns(2024, 6, 3, 8), from_me=1,
      balloon_bundle_id="com.apple.messages.MSMessageExtensionBalloonPlugin:0000:com.google.Maps.MessagesExtension"),
    M(15, 10, "Your code is 123456", ns(2025, 5, 1, 8), handle=10, service="SMS"),
    M(16, 11, "Sale today only", ns(2025, 5, 2, 8), handle=11, service="SMS"),
    M(17, 12, "Appointment confirmed", ns(2025, 5, 3, 8), handle=12, service="SMS"),
    M(18, 13, "Carrier notice", ns(2025, 5, 4, 8), handle=13, service="SMS"),
    M(19, 14, "You won a prize! Claim it at https://prize.example/win.", ns(2025, 5, 5, 8), handle=14),
    M(24, 15, "Alarm armed", ns(2025, 5, 6, 8), handle=15, service="SMS"),
    M(25, 3, "Recipe for the cake: https://www.example.com/cake?serves=8.", ns(2024, 6, 4, 9), handle=3),
    M(20, 20, "Long name chat one", ns(2025, 6, 1, 8), handle=1, service="SMS"),
    M(21, 21, "Long name chat two", ns(2025, 6, 1, 9), handle=1, service="SMS"),
    M(22, 3, None, INT64_MIN, from_me=1, service="SMS"),                               # empty stub row: skipped
    M(23, 3, "This message is deleted before the second run", ns(2025, 7, 1, 8), from_me=1),
]
JOIN_DATE_OVERRIDE = {11: ns(2024, 6, 2, 13), 22: INT64_MIN}

AFTER_MESSAGES = [
    M(30, 6, "Alex again, third phone", ns(2026, 1, 10, 9), handle=6),
    M(31, 6, "Saved it", ns(2026, 1, 10, 10), from_me=1, handle=6),
    M(32, 7, "Hello from someone new", ns(2026, 1, 11, 9), handle=7, service="SMS"),
    M(33, 10, "Your code is 654321", ns(2026, 1, 12, 9), handle=10, service="SMS"),
]
AFTER_DELETED = {23}

# message rowid -> (attachment filename on phone, mime, present in backup?)
ATTACHMENTS = {3: ("~/Library/SMS/Attachments/aa/01/GUID1/IMG_0001.JPG", "image/jpeg", True),
               10: ("~/Library/SMS/Attachments/bb/02/GUID2/IMG_0002.HEIC", "image/heic", False),
               8: ("~/Library/SMS/Attachments/cc/03/GUID3/VID_0003.MOV", "video/quicktime", True),
               25: ("~/Library/SMS/Attachments/dd/04/GUID4/9A1B2C3D-0000-4E5F.pluginPayloadAttachment", "", True),
               12: ("~/Library/SMS/Attachments/ee/05/GUID5/IMG_0005.HEIC", "image/heic", True),
               13: ("~/Library/SMS/Attachments/ff/06/GUID6/IMG_0006.HEIC", "image/heic", True)}   # damaged on purpose

CONTACTS = [("Alex", "Rivera", ["(281) 555-0101", "281-555-0102"]), ("Sam", "Lee", ["sam@example.com"]),
            ("Jordan", "Park", ["713-555-0199"]),
            ("Rivera", "Home", ["+1 281 555 0101"]),   # same number on a second card (shared line)
            ("Home", "Alarm", ["771234567890"])]
AFTER_CONTACT_NUMBERS = {"Alex": ["+1 281 555 0103"]}

# Extra made-up conversations for documentation screenshots (demo=True); test-only edge cases are left out.
DEMO_SKIP_CHATS = {20, 21}
DEMO_SKIP_MESSAGES = {20, 21, 22}
DEMO_HANDLES = [(40, "+15125550144", "iMessage"), (41, "+15125550145", "iMessage"), (42, "+15125550146", "SMS")]
DEMO_CHATS = [(40, "c40", "+15125550144", None, "iMessage", 45, [40]),
              (41, "c41", "chat-book-club", "Book Club", "iMessage", 43, [40, 41, 42]),
              (42, "c42", "+15125550146", None, "SMS", 45, [42])]
DEMO_MESSAGES = [
    M(40, 40, "Are we still on for Saturday?", ns(2025, 9, 12, 18), handle=40),
    M(41, 40, "Yes! 10am at the park", ns(2025, 9, 12, 18, 5), from_me=1, handle=40),
    M(42, 40, "Perfect, I'll bring coffee", ns(2025, 9, 12, 18, 6), handle=40),
    M(43, 40, None, ns(2025, 9, 12, 18, 7), from_me=1, associated_message_guid="p:0/g42", associated_message_type=2000),
    M(44, 41, "Next book: The Old Lighthouse", ns(2025, 10, 2, 19), handle=41),
    M(45, 41, "Already started it", ns(2025, 10, 2, 19, 10), handle=42, service="SMS"),
    M(46, 41, "Same here, chapter 3 is great", ns(2025, 10, 2, 19, 12), from_me=1),
    M(47, 41, None, ns(2025, 10, 2, 19, 13), handle=40, associated_message_guid="p:0/g46", associated_message_type=2003),
    M(48, 40, "Happy birthday!!", ns(2026, 1, 9, 8), from_me=1, handle=40,
      expressive_send_style_id="com.apple.messages.effect.CKHappyBirthdayEffect"),
]
# Friendlier wording for screenshots; the same rows still exercise the same code paths.
DEMO_TEXT = {1: "Hi! It's Alex", 2: "Great to hear from you! How's the new job?", 3: "Sunset from the porch",
             5: "Running 10 min late, sorry!", 6: "New phone, same Alex. Save this number!",
             8: "Welcome to the family chat", 10: "Look at the cake!", 11: "Dinner at 7 on Sunday?",
             23: "See you at the reunion", 30: "Changed numbers again, this one's for work",
             31: "Saved it, thanks", 7: "Got it"}

DEMO_LINES = ["On my way", "Sounds good!", "Can you call me later?", "Ha, that's great", "Did you see the game?",
              "Running late, 10 min", "Thanks!", "What time works?", "Grabbing coffee, want one?", "See you soon",
              "Happy Friday!", "Love it", "Let me check and get back to you", "Yes!", "Good morning",
              "Look at this https://news.example.com/local/park-reopens", "Recipe: https://recipes.example.org/lemon-cake",
              "Here's the place https://maps.example.net/?q=coffee", "Tickets https://tickets.example.com/show/1234"]


def demo_history():
    """A few hundred made-up messages over several years so charts and reports look realistic."""
    import random
    rnd = random.Random(7)
    out, rowid = [], 1000
    plans = [(40, 40, dt.date(2023, 3, 1), dt.date(2026, 1, 8), 320),   # Taylor: steady, recent
             (42, 42, dt.date(2023, 9, 1), dt.date(2025, 4, 20), 70)]   # Casey: went quiet in 2025
    for chat, handle, start, end, n in plans:
        span = (end - start).days
        for _ in range(n):
            day = start + dt.timedelta(days=int(span * rnd.random() ** 0.8))
            hour = rnd.choices(range(24), weights=[1, 1, 0, 0, 0, 1, 2, 4, 6, 5, 4, 5, 7, 6, 5, 5, 6, 8, 10, 11,
                                                   10, 8, 5, 2])[0]
            if day.weekday() >= 5:
                hour = min(23, hour + 1)
            local = dt.datetime(day.year, day.month, day.day, hour, rnd.randrange(60)).astimezone()  # local time
            when = int((local - APPLE_EPOCH).total_seconds() * 1_000_000_000)
            out.append(M(rowid, chat, rnd.choice(DEMO_LINES), when, from_me=int(rnd.random() < 0.5), handle=handle,
                         service="iMessage" if handle != 42 else "SMS"))
            rowid += 1
    return out


DEMO_CONTACTS = [("Taylor", "Brooks", ["512-555-0144"]), ("Morgan", "Diaz", ["512-555-0145"]),
                 ("Casey", "Nguyen", ["512-555-0146"])]

def demo_picture(w=320, h=200, tint=0):
    """A small sunset-like gradient PNG, made with the standard library only."""
    import struct
    import zlib
    rows = b""
    for y in range(h):
        t = y / (h - 1)
        r, g, bl = int(250 - 60 * t), int(170 - 110 * t), int(90 + 60 * t)
        r, g, bl = [(r, g, bl), (g, bl, r), (bl, r, g)][tint % 3]
        if y > h * 0.75:
            r, g, bl = 40, 45, 60                            # horizon
        rows += b"\x00" + bytes((r, g, bl)) * w
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def heic_picture():
    """A real HEIC photo if pillow-heif is installed (dev only), else None."""
    try:
        import io
        import pillow_heif
        from PIL import Image
        pillow_heif.register_heif_opener()
        buf = io.BytesIO()
        Image.frombytes("RGB", (320, 200), demo_picture_raw()).save(buf, "HEIF")
        return buf.getvalue()
    except Exception:
        return None


def demo_picture_raw(w=320, h=200):
    return b"".join(bytes((int(250 - 60 * y / h), int(170 - 110 * y / h), int(90 + 60 * y / h))) * w for y in range(h))


# a 1x1 JPEG
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
    "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100"
    "000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114"
    "328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a63646566"
    "6768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3"
    "d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9")


def file_id(domain, rel):
    return hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()


def build(folder, state="before", demo=False):
    after = state == "after"
    root = Path(folder) / "00008000-MOCKDEVICE0001"
    root.mkdir(parents=True, exist_ok=True)
    for p in root.glob("*"):
        if p.is_file():
            p.unlink()
    manifest = sqlite3.connect(root / "Manifest.db")
    manifest.execute("DROP TABLE IF EXISTS Files")
    manifest.execute("CREATE TABLE Files(fileID TEXT, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")

    def place(domain, rel):
        fid = file_id(domain, rel)
        (root / fid[:2]).mkdir(exist_ok=True)
        manifest.execute("INSERT INTO Files VALUES(?,?,?,1,NULL)", (fid, domain, rel))
        p = root / fid[:2] / fid
        if p.exists():
            p.unlink()
        return p

    # sms.db
    sms = sqlite3.connect(place("HomeDomain", "Library/SMS/sms.db"))
    sms.executescript(SMS_SCHEMA)
    for h in HANDLES + (AFTER_HANDLES if after else []) + (DEMO_HANDLES if demo else []):
        sms.execute("INSERT INTO handle VALUES(?,?,?)", h)
    for rowid, guid, ident, name, svc, style, members in CHATS + (AFTER_CHATS if after else []) + (DEMO_CHATS if demo else []):
        if demo and rowid in DEMO_SKIP_CHATS:
            continue
        sms.execute("INSERT INTO chat VALUES(?,?,?,?,?,?)", (rowid, guid, ident, name, svc, style))
        for hid in members:
            sms.execute("INSERT INTO chat_handle_join VALUES(?,?)", (rowid, hid))
    for chat, row in MESSAGES + (AFTER_MESSAGES if after else []) + (DEMO_MESSAGES + demo_history() if demo else []):
        if after and row["ROWID"] in AFTER_DELETED:
            continue
        if demo and row["ROWID"] in DEMO_SKIP_MESSAGES:
            continue
        if demo and row["ROWID"] in DEMO_TEXT:
            row = dict(row)
            if row.get("attributedBody"):
                row["attributedBody"] = attributed_body(DEMO_TEXT[row["ROWID"]])
            else:
                row["text"] = DEMO_TEXT[row["ROWID"]] + ("\ufffc" if row.get("text") == "\ufffc" else "")
            if row.get("message_summary_info"):
                row["message_summary_info"] = edit_history((row["date"], "Running 5 min late"),
                                                           (row["date_edited"], DEMO_TEXT[row["ROWID"]]))
        cols = ",".join(row)
        sms.execute(f"INSERT INTO message({cols}) VALUES({','.join('?' * len(row))})", list(row.values()))
        sms.execute("INSERT INTO chat_message_join VALUES(?,?,?)",
                    (chat, row["ROWID"], JOIN_DATE_OVERRIDE.get(row["ROWID"], row["date"])))
    atts = dict(ATTACHMENTS)
    if demo:
        for k, mid in enumerate((1010, 1060, 1120, 1200, 1250, 1330)):
            atts[mid] = (f"~/Library/SMS/Attachments/d{k}/0{k}/DEMO{k}/IMG_{2100 + k}.PNG", "image/png", k % 3 != 2)
    for n, (mid, (fname, mime, present)) in enumerate(atts.items(), 1):
        sms.execute("INSERT INTO attachment VALUES(?,?,?,?,?)", (n, fname, mime, fname.rsplit("/", 1)[-1], 100))
        sms.execute("INSERT INTO message_attachment_join VALUES(?,?)", (mid, n))
        if present:
            data = TINY_JPEG if not demo else demo_picture(tint=n)
            if fname.endswith("IMG_0005.HEIC"):
                data = heic_picture() or b"not-heic"
            elif fname.endswith("IMG_0006.HEIC"):
                data = b"\x00\x00\x00\x18ftypheic damaged"
            elif fname.endswith(".MOV"):
                data = b"\x00\x00\x00\x14ftypqt  not-a-real-video"   # unplayable on purpose: tests the fallback tile
            place("MediaDomain", fname[2:]).write_bytes(data)
    sms.commit()
    sms.close()

    # AddressBook
    ab = sqlite3.connect(place("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb"))
    ab.executescript("CREATE TABLE ABPerson(ROWID INTEGER PRIMARY KEY, First, Last, Organization, Nickname);"
                     "CREATE TABLE ABMultiValue(record_id, property, value);")
    for pid, (first, last, values) in enumerate(CONTACTS + (DEMO_CONTACTS if demo else []), 1):
        ab.execute("INSERT INTO ABPerson VALUES(?,?,?,NULL,NULL)", (pid, first, last))
        extra = AFTER_CONTACT_NUMBERS.get(first, []) if after else []
        for v in values + extra:
            ab.execute("INSERT INTO ABMultiValue VALUES(?,?,?)", (pid, 4 if "@" in v else 3, v))
    ab.commit()
    ab.close()

    manifest.commit()
    manifest.close()
    with open(root / "Info.plist", "wb") as f:
        plistlib.dump({"Device Name": "Mock iPhone", "Product Version": "18.0",
                       "Last Backup Date": dt.datetime(2026, 1, 15 if after else 1, 12, 0)}, f)
    with open(root / "Manifest.plist", "wb") as f:
        plistlib.dump({"IsEncrypted": False}, f, fmt=plistlib.FMT_BINARY)
    return root


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "before", demo="demo" in sys.argv[3:]))
