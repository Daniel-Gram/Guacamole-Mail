"""Tests for gap-free new-mail sync (e.g. >50 new mails) and sequential 50-at-a-time backfill."""

import pytest

from SQL import database
from mailFunctions import inbox


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


@pytest.fixture(autouse=True)
def no_spam_filter(monkeypatch):
    monkeypatch.setattr(inbox, "classify", lambda mail: (False, ""))


def _raw_mail(uid, prefix="m", include_message_id=True):
    header = f"Message-ID: <{prefix}{uid}@test>\r\n" if include_message_id else "Message-ID: \r\n"
    return (
        f"{header}From: sender@test.com\r\nTo: me@test.com\r\n"
        f"Subject: Mail {prefix}{uid}\r\nDate: Mon, 7 Dec 2026 10:00:00 +0000\r\n\r\nBody {uid}\r\n"
    ).encode()


class FakeMailboxServer:
    """Multi-folder IMAP fake that records header chunk sizes, full fetches, and supports UIDVALIDITY."""

    def __init__(self, folders, uidvalidity=None, special=None):
        # folders: {imap_folder_name: {uid: raw_bytes}}
        self.folders = {name: dict(msgs) for name, msgs in folders.items()}
        self.uidvalidity = dict(uidvalidity or {})
        self.special = dict(special or {})
        self.selected = None
        self.header_chunks = []   # [(folder, list_of_uids)]
        self.full_fetches = []    # [(folder, list_of_uids)]

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, *_args):
        pass

    def find_special_folder(self, flag):
        return self.special.get(flag)

    def select_folder(self, name, readonly=False):
        assert readonly
        self.selected = name
        uv = self.uidvalidity.get(name)
        return {b"UIDVALIDITY": uv} if uv is not None else {}

    def search(self, _criteria):
        # Return unsorted on purpose to verify the sync sorts UIDs reliably
        return list(reversed(sorted(self.folders[self.selected].keys())))

    def fetch(self, uids, items):
        folder_msgs = self.folders[self.selected]
        if items == ["RFC822"]:
            self.full_fetches.append((self.selected, list(uids)))
            return {uid: {b"RFC822": folder_msgs[uid]} for uid in uids if uid in folder_msgs}
        self.header_chunks.append((self.selected, list(uids)))
        header_key = inbox.HEADER_FETCH.replace("BODY.PEEK", "BODY").encode()
        result = {}
        for uid in uids:
            if uid not in folder_msgs:
                continue
            first_line = folder_msgs[uid].split(b"\r\n", 1)[0]
            result[uid] = {header_key: first_line + b"\r\n\r\n"}
        return result


def test_55_new_mails_after_sync_does_not_miss_5():
    """Core edge case: if 55 new mails arrive between syncs, all 55 are fetched (50 + 5), none missed."""
    server = FakeMailboxServer({"INBOX": {uid: _raw_mail(uid) for uid in range(1, 21)}})
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 20
    assert len(database.get_saved_emails()) == 20

    # 55 new mails arrive (UIDs 21..75)
    for uid in range(21, 76):
        server.folders["INBOX"][uid] = _raw_mail(uid)
    server.header_chunks.clear()
    server.full_fetches.clear()

    batch_counts = []
    new = inbox._sync_folder(
        server, "INBOX", "Inbox", 0, "INBOX",
        on_batch=lambda: batch_counts.append(len(database.get_saved_emails())),
    )

    assert new == 55
    saved_ids = {m["message_id"] for m in database.get_saved_emails()}
    assert saved_ids == {f"m{uid}@test" for uid in range(1, 76)}
    # Fetched in chunks of 50 newest-first, then the remaining 5
    assert [len(uids) for _, uids in server.header_chunks] == [50, 5]
    assert batch_counts == [70, 75]

    # A follow-up sync with no new mail does zero fetches
    server.header_chunks.clear()
    server.full_fetches.clear()
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 0
    assert server.header_chunks == []
    assert server.full_fetches == []


def test_first_login_backfills_all_mails_sequentially_50_at_a_time():
    """First login fetches 135 mails sequentially in chunks of 50 (50, 50, 35), newest first."""
    server = FakeMailboxServer({"INBOX": {uid: _raw_mail(uid) for uid in range(1, 136)}})
    published_totals = []

    new = inbox._sync_folder(
        server, "INBOX", "Inbox", 0, "INBOX",
        on_batch=lambda: published_totals.append(len(database.get_saved_emails())),
    )

    assert new == 135
    assert [uids for _, uids in server.header_chunks] == [
        list(range(86, 136)),  # newest 50
        list(range(36, 86)),   # next 50
        list(range(1, 36)),    # oldest 35
    ]
    assert published_totals == [50, 100, 135]
    assert not database.has_incomplete_backfill()
    state = database.get_sync_state("INBOX")
    assert (state["highest_uid"], state["lowest_uid"], state["backfill_done"]) == (135, 1, 1)


def test_check_for_new_email_first_login_fetches_recent_per_folder_then_backfills(monkeypatch):
    """Pass 1 shows the newest 50 of INBOX, SENT and JUNK first; Pass 2 backfills the rest 50 at a time."""
    database.save_credentials("me@test.com", "pw", "imap.test", "smtp.test", 465)
    server = FakeMailboxServer(
        folders={
            "INBOX": {uid: _raw_mail(uid, "in") for uid in range(1, 121)},          # 120 mails
            "[Gmail]/Sent Mail": {uid: _raw_mail(uid, "s") for uid in range(1, 71)},  # 70 mails
            "[Gmail]/Spam": {uid: _raw_mail(uid, "j") for uid in range(1, 16)},       # 15 mails
        },
        special={b"\\Sent": "[Gmail]/Sent Mail", b"\\Junk": "[Gmail]/Spam"},
    )
    monkeypatch.setattr(inbox, "IMAPClient", lambda *_a, **_k: server)

    snapshots = []
    assert inbox.check_for_new_email(on_batch=lambda: snapshots.append(len(database.get_saved_emails()))) is True

    # Order of header chunks: Pass 1 (INBOX 50, SENT 50, JUNK 15), then Pass 2 (INBOX 50, INBOX 20, SENT 20)
    assert [(folder, len(uids)) for folder, uids in server.header_chunks] == [
        ("INBOX", 50),
        ("[Gmail]/Sent Mail", 50),
        ("[Gmail]/Spam", 15),
        ("INBOX", 50),
        ("INBOX", 20),
        ("[Gmail]/Sent Mail", 20),
    ]
    assert snapshots == [50, 100, 115, 165, 185, 205]
    assert len(database.get_saved_emails()) == 205
    assert not database.has_incomplete_backfill()


def test_backfill_pauses_and_resumes_without_missing_or_redownloading(monkeypatch):
    """Pausing mid-backfill (e.g. user sent a mail) saves progress and resumes cleanly on next sync."""
    database.save_credentials("me@test.com", "pw", "imap.test", "smtp.test", 465)
    server = FakeMailboxServer({"INBOX": {uid: _raw_mail(uid) for uid in range(1, 131)}})
    monkeypatch.setattr(inbox, "IMAPClient", lambda *_a, **_k: server)

    # Pause after 2 chunks (100 mails: 81..130 in Pass 1 and 31..80 in Pass 2)
    chunks_seen = {"n": 0}

    def on_batch():
        chunks_seen["n"] += 1

    assert inbox.check_for_new_email(
        on_batch=on_batch,
        should_pause=lambda: chunks_seen["n"] >= 2,
    ) is True

    assert len(database.get_saved_emails()) == 100
    assert database.has_incomplete_backfill()

    # Meanwhile 3 brand-new mails arrive before backfill resumes
    for uid in (131, 132, 133):
        server.folders["INBOX"][uid] = _raw_mail(uid)
    server.full_fetches.clear()

    assert inbox.check_for_new_email() is True
    assert not database.has_incomplete_backfill()
    saved_ids = {m["message_id"] for m in database.get_saved_emails()}
    assert saved_ids == {f"m{uid}@test" for uid in range(1, 134)}
    # Only the 3 new mails + 30 remaining older mails were downloaded (zero re-downloads)
    downloaded_uids = [uid for _, uids in server.full_fetches for uid in uids]
    assert sorted(downloaded_uids) == list(range(1, 31)) + [131, 132, 133]


def test_stop_mid_55_new_mails_never_skips_remaining_5():
    """If app closes after the first 50 of 55 new mails, highest_uid stays put so the 5 are fetched next time."""
    server = FakeMailboxServer({"INBOX": {uid: _raw_mail(uid) for uid in range(1, 11)}})
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 10

    for uid in range(11, 66):  # 55 new mails
        server.folders["INBOX"][uid] = _raw_mail(uid)

    # Stop right after the first 50-mail chunk finishes
    stop = {"now": False}
    assert inbox._sync_folder(
        server, "INBOX", "Inbox", 0, "INBOX",
        should_stop=lambda: stop["now"],
        on_batch=lambda: stop.__setitem__("now", True),
    ) == 50
    assert len(database.get_saved_emails()) == 60
    assert database.get_sync_state("INBOX")["highest_uid"] == 10

    # Next sync skips the 50 already saved and downloads only the 5 that were left
    server.full_fetches.clear()
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 5
    downloaded = [uid for _, uids in server.full_fetches for uid in uids]
    assert sorted(downloaded) == [11, 12, 13, 14, 15]
    assert len(database.get_saved_emails()) == 65
    assert database.get_sync_state("INBOX")["highest_uid"] == 65


def test_uidvalidity_change_resets_cursor_without_duplicating_mails():
    """If the server changes UIDVALIDITY and renumbers UIDs, new mails are found and old ones aren't duplicated."""
    server = FakeMailboxServer(
        {"INBOX": {10: _raw_mail(1), 20: _raw_mail(2)}},
        uidvalidity={"INBOX": 100},
    )
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 2

    # Server rebuilds mailbox with new UIDVALIDITY and lower UIDs (1, 2, 3), including one new mail
    server.uidvalidity["INBOX"] = 200
    server.folders["INBOX"] = {1: _raw_mail(1), 2: _raw_mail(2), 3: _raw_mail(3)}
    server.full_fetches.clear()

    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 1
    assert [uid for _, uids in server.full_fetches for uid in uids] == [3]
    assert {m["message_id"] for m in database.get_saved_emails()} == {"m1@test", "m2@test", "m3@test"}
    assert database.get_sync_state("INBOX")["uidvalidity"] == 200


def test_empty_folder_then_55_new_mails_later():
    """A folder that starts empty on first login still fetches >50 mails if they arrive later."""
    server = FakeMailboxServer({"INBOX": {}})
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 0
    assert database.get_sync_state("INBOX")["backfill_done"] == 1

    server.folders["INBOX"] = {uid: _raw_mail(uid) for uid in range(1, 56)}
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 55
    assert len(database.get_saved_emails()) == 55


def test_clear_emails_resets_sync_state():
    """Logging out clears folder_sync_state so the next account starts a full sequential sync."""
    server = FakeMailboxServer({"INBOX": {uid: _raw_mail(uid) for uid in range(1, 11)}})
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 10
    assert database.get_sync_state("INBOX")["highest_uid"] == 10

    database.clear_emails()
    assert database.get_sync_state("INBOX") == {
        "uidvalidity": 0, "highest_uid": 0, "lowest_uid": 0, "backfill_done": 0,
    }


def test_empty_message_id_header_falls_back_to_uid():
    """Two mails with blank 'Message-ID:' headers both save cleanly using their UID as fallback."""
    server = FakeMailboxServer({
        "INBOX": {
            1: _raw_mail(1, include_message_id=False),
            2: _raw_mail(2, include_message_id=False),
        }
    })
    assert inbox._sync_folder(server, "INBOX", "Inbox", 0, "INBOX") == 2
    assert {m["message_id"] for m in database.get_saved_emails()} == {"1", "2"}
