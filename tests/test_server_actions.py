"""Server-side deletes, run against a fake IMAP client (no network)."""

import pytest

from SQL import database
from mailFunctions import server_actions
from mailFunctions.server_actions import MAX_ATTEMPTS, apply_pending_actions, process_pending_actions


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


class FakeIMAPClient:
    """Folders map name -> {uid: message_id}. Records the write calls."""

    def __init__(self, capabilities=(b"MOVE", b"UIDPLUS"), trash="[Gmail]/Trash", sent="[Gmail]/Sent Mail",
                 junk="[Gmail]/Spam"):
        self.caps = tuple(capabilities)
        self.special = {b"\\Trash": trash, b"\\Sent": sent, b"\\Junk": junk}
        self.folders = {"INBOX": {}, trash: {}, sent: {}, junk: {}}
        self.selected = None
        self.calls = []
        self.next_uid = 100
        self.fail = None

    def capabilities(self):
        return self.caps

    def find_special_folder(self, flag):
        return self.special.get(flag)

    def select_folder(self, name, readonly=False):
        assert not readonly, "Actions must open the folder for writing"
        if self.fail:
            raise self.fail
        self.selected = name

    def search(self, criteria):
        assert criteria[:2] == ["HEADER", "Message-ID"]
        return [uid for uid, mid in self.folders[self.selected].items() if mid == criteria[2]]

    def move(self, uids, dest):
        self.calls.append(("move", self.selected, dest))
        for uid in uids:
            self.folders[dest][self._uid()] = self.folders[self.selected].pop(uid)

    def copy(self, uids, dest):
        self.calls.append(("copy", self.selected, dest))
        for uid in uids:
            self.folders[dest][self._uid()] = self.folders[self.selected][uid]

    def delete_messages(self, uids):
        self.calls.append(("delete_messages", self.selected))
        self.flagged = list(uids)

    def expunge(self, uids=None):
        self.calls.append(("expunge", self.selected, uids))
        for uid in self.flagged:
            self.folders[self.selected].pop(uid)

    def _uid(self):
        self.next_uid += 1
        return self.next_uid


def _server_mail(client, message_id, folder="INBOX", role="INBOX", local_folder="Inbox"):
    client.folders[folder][len(client.folders[folder]) + 1] = message_id
    database.save_email({"message_id": message_id, "subject": message_id, "folder": local_folder,
                         "server_folder": role})
    return next(m["id"] for m in database.get_saved_emails() if m["message_id"] == message_id)


def test_trash_moves_to_the_server_trash():
    client = FakeIMAPClient()
    database.move_email(_server_mail(client, "m1"), "Trash")
    assert apply_pending_actions(client) == []
    assert client.calls == [("move", "INBOX", "[Gmail]/Trash")]
    assert list(client.folders["[Gmail]/Trash"].values()) == ["m1"]
    assert database.get_pending_actions() == []


def test_trash_without_move_extension_copies_then_deletes():
    client = FakeIMAPClient(capabilities=())
    database.move_email(_server_mail(client, "m1"), "Trash")
    apply_pending_actions(client)
    assert [c[0] for c in client.calls] == ["copy", "delete_messages", "expunge"]
    assert client.calls[-1] == ("expunge", "INBOX", None)  # No UIDPLUS: plain EXPUNGE
    assert client.folders["INBOX"] == {}
    assert list(client.folders["[Gmail]/Trash"].values()) == ["m1"]


def test_delete_permanently_removes_it_from_the_server_trash():
    client = FakeIMAPClient()
    email_id = _server_mail(client, "m1")
    database.move_email(email_id, "Trash")
    database.delete_email(email_id)
    apply_pending_actions(client)
    assert client.calls[1:] == [("delete_messages", "[Gmail]/Trash"), ("expunge", "[Gmail]/Trash", [101])]
    assert client.folders["INBOX"] == {} and client.folders["[Gmail]/Trash"] == {}


def test_restore_moves_it_back():
    client = FakeIMAPClient()
    email_id = _server_mail(client, "m1")
    database.move_email(email_id, "Trash")
    database.move_email(email_id, "Inbox")
    apply_pending_actions(client)
    assert list(client.folders["INBOX"].values()) == ["m1"]
    assert client.folders["[Gmail]/Trash"] == {}


def test_message_already_gone_counts_as_done():
    client = FakeIMAPClient()
    email_id = _server_mail(client, "m1")
    client.folders["INBOX"].clear()  # Deleted on the phone in the meantime
    database.move_email(email_id, "Trash")
    assert apply_pending_actions(client) == []
    assert client.calls == [] and database.get_pending_actions() == []


def test_no_trash_folder_fails_and_never_deletes():
    client = FakeIMAPClient(trash=None)
    database.move_email(_server_mail(client, "m1"), "Trash")
    errors = apply_pending_actions(client)
    assert errors and "Trash" in errors[0]
    assert client.calls == []
    assert list(client.folders["INBOX"].values()) == ["m1"]
    assert database.get_pending_actions()[0]["attempts"] == 1


def test_errors_are_retried_then_dropped():
    client = FakeIMAPClient()
    database.move_email(_server_mail(client, "m1"), "Trash")
    client.fail = OSError("connection reset")
    for attempt in range(1, MAX_ATTEMPTS):
        assert apply_pending_actions(client) == ["connection reset"]
        assert database.get_pending_actions()[0]["attempts"] == attempt
    assert "Gave up" in apply_pending_actions(client)[0]
    assert database.get_pending_actions() == []


def test_process_skips_login_when_queue_is_empty(monkeypatch):
    def no_network(*_args, **_kwargs):
        raise AssertionError("Should not connect")
    monkeypatch.setattr(server_actions, "IMAPClient", no_network)
    assert process_pending_actions() == []


def test_sync_links_sent_mail_and_tags_new_mail():
    from email.message import EmailMessage
    from mailFunctions.inbox import _sync_folder
    from mailFunctions.outbox import queue_mail

    queue_mail("r@test.dk", "Earlier", "Body")
    queue_mail("r@test.dk", "Hi", "Body")
    earlier, local = sorted(database.get_saved_emails(), key=lambda m: m["subject"])
    for m in (earlier, local):
        database.mark_sent_mails(m["id"])

    def raw(message_id, subject):
        msg = EmailMessage()
        msg["Message-ID"] = f"<{message_id}>"
        msg["Subject"] = subject
        msg["Date"] = "Fri, 27 Nov 2026 10:00:00 +0000"
        msg.set_content("x")
        return msg.as_bytes()

    class SyncClient:
        def select_folder(self, name, readonly=False):
            assert readonly
        def search(self, _criteria):
            return [1, 2, 3]
        def fetch(self, _ids, _what):
            return {1: {b"RFC822": raw(earlier["message_id"], "Earlier")},
                    2: {b"RFC822": raw(local["message_id"], "Hi")},
                    3: {b"RFC822": raw("new@x", "New")}}

    assert _sync_folder(SyncClient(), "[Gmail]/Sent Mail", "Outbox", 1, "SENT") == 1
    rows = {m["message_id"]: m["server_folder"] for m in database.get_saved_emails()}
    # Both of our own sent mails are linked, even though they were already stored locally
    assert rows == {earlier["message_id"]: "SENT", local["message_id"]: "SENT", "new@x": "SENT"}


# --- Mail from the server's spam folder (server_folder 'JUNK') ------------------------
def test_trash_moves_junk_mail_from_the_server_spam_folder_to_trash():
    client = FakeIMAPClient()
    ID = _server_mail(client, "j1", folder="[Gmail]/Spam", role="JUNK", local_folder="Spam")
    database.move_email(ID, "Trash")
    assert [(a["kind"], a["source"], a["target"]) for a in database.get_pending_actions()] == [("trash", "JUNK", "TRASH")]
    assert apply_pending_actions(client) == []
    assert client.calls == [("move", "[Gmail]/Spam", "[Gmail]/Trash")]
    assert list(client.folders["[Gmail]/Trash"].values()) == ["j1"]


def test_delete_removes_junk_mail_from_the_server_spam_folder():
    client = FakeIMAPClient()
    ID = _server_mail(client, "j1", folder="[Gmail]/Spam", role="JUNK", local_folder="Inbox")
    database.delete_email(ID)
    assert apply_pending_actions(client) == []
    assert client.folders["[Gmail]/Spam"] == {}


def test_moving_junk_mail_between_local_folders_stays_local():
    client = FakeIMAPClient()
    ID = _server_mail(client, "j1", folder="[Gmail]/Spam", role="JUNK", local_folder="Spam")
    database.move_email(ID, "Inbox")
    assert database.get_pending_actions() == []
