"""The sync stops early when asked (closing / logging out), without touching the network."""

import pytest

from SQL import database
from mailFunctions import inbox, server_actions


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def raw_mail(n):
    return (f"Message-ID: <m{n}@test>\r\nFrom: a@test.com\r\nTo: me@test.com\r\n"
            f"Subject: Mail {n}\r\nDate: Mon, 7 Dec 2026 10:00:00 +0000\r\n\r\nBody {n}\r\n").encode()


class FakeFolderClient:
    """An INBOX with `count` messages. Records how many full downloads were asked for."""

    def __init__(self, count):
        self.uids = list(range(1, count + 1))
        self.full_fetches = 0

    def select_folder(self, name, readonly=False):
        pass

    def search(self, criteria):
        return list(self.uids)

    def fetch(self, uids, items):
        if items == ["RFC822"]:
            self.full_fetches += 1
            return {uid: {b"RFC822": raw_mail(uid)} for uid in uids}
        header = inbox.HEADER_FETCH.replace("BODY.PEEK", "BODY").encode()
        return {uid: {header: f"Message-ID: <m{uid}@test>\r\n\r\n".encode()} for uid in uids}


@pytest.fixture
def no_spam_filter(monkeypatch):
    monkeypatch.setattr(inbox, "classify", lambda mail: (False, ""))


def test_sync_folder_stops_between_batches(no_spam_filter):
    client = FakeFolderClient(count=25)  # 3 batches of DOWNLOAD_BATCH (10)
    stop = {"now": False}

    def should_stop():
        return stop["now"]

    real_save = inbox.save_email

    def save_then_stop(mail):
        saved = real_save(mail)
        if len(database.get_saved_emails()) == inbox.DOWNLOAD_BATCH:
            stop["now"] = True  # Closing while the first batch is being saved
        return saved
    inbox.save_email = save_then_stop
    try:
        new = inbox._sync_folder(client, "INBOX", "Inbox", 0, "INBOX", should_stop)
    finally:
        inbox.save_email = real_save

    assert client.full_fetches == 1
    assert new == inbox.DOWNLOAD_BATCH
    assert len(database.get_saved_emails()) == inbox.DOWNLOAD_BATCH


def test_sync_folder_runs_to_the_end_without_should_stop(no_spam_filter):
    client = FakeFolderClient(count=25)
    assert inbox._sync_folder(client, "INBOX", "Inbox", 0, "INBOX") == 25
    assert client.full_fetches == 3


def test_check_for_new_email_does_not_connect_when_stopping(monkeypatch):
    database.save_credentials("me@test.com", "pw", "imap.test", "smtp.test", 465)

    def no_connect(*_args, **_kwargs):
        raise AssertionError("Should not connect while stopping")
    monkeypatch.setattr(inbox, "IMAPClient", no_connect)

    assert inbox.check_for_new_email(should_stop=lambda: True) is False


def test_pending_actions_stop_and_the_rest_stays_queued(monkeypatch):
    with database.get_db() as conn:
        database._enqueue(conn, "delete", "a@test", "INBOX")
        database._enqueue(conn, "delete", "b@test", "INBOX")
        conn.commit()

    done = []
    monkeypatch.setattr(server_actions, "apply_action", lambda client, action: done.append(action["message_id"]))

    errors = server_actions.apply_pending_actions(object(), should_stop=lambda: bool(done))

    assert errors == []
    assert done == ["a@test"]
    assert [a["message_id"] for a in database.get_pending_actions()] == ["b@test"]


def test_process_pending_actions_does_not_connect_when_stopping(monkeypatch):
    with database.get_db() as conn:
        database._enqueue(conn, "delete", "a@test", "INBOX")
        conn.commit()
    database.save_credentials("me@test.com", "pw", "imap.test", "smtp.test", 465)
    monkeypatch.setattr(server_actions, "IMAPClient", lambda *a, **k: pytest.fail("connected"))

    assert server_actions.process_pending_actions(should_stop=lambda: True) == []
