"""Attachments: parsing received mail, storing, sending, the sync and the helpers."""

import email
from email.message import EmailMessage
from email.policy import default

import pytest

from SQL import database
from mailFunctions import outbox
from mailFunctions.inbox import _parse_message, _sync_folder
from models.attachment import safe_filename
from models.email import Email
from views.mail_html import inline_images

PDF = b"%PDF-1.4 fake pdf \x00\x01\x02"
PNG = b"\x89PNG\r\n\x1a\nfake image"


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def make_raw(message_id="m1@test", attachments=(), html=None):
    msg = EmailMessage()
    msg["Message-ID"] = f"<{message_id}>"
    msg["From"] = "Alice <alice@test.com>"
    msg["To"] = "bob@test.com"
    msg["Subject"] = "Files"
    msg["Date"] = "Fri, 27 Nov 2026 10:00:00 +0000"
    msg.set_content("See attached")
    if html is not None:
        msg.add_alternative(html, subtype="html")
    for data, maintype, subtype, filename in attachments:
        kwargs = {"filename": filename} if filename else {}
        msg.add_attachment(data, maintype=maintype, subtype=subtype, **kwargs)
    return msg.as_bytes()


# --- Parsing received mail ---------------------------------------------------
def test_parse_message_collects_attachments():
    raw = make_raw(attachments=[(PDF, "application", "pdf", "report.pdf"), (PNG, "image", "png", "billede æøå.png")])
    parsed = _parse_message(raw, 1, "Inbox", 0)
    assert parsed["body"].strip() == "See attached"
    files = [(a["filename"], a["content_type"], a["data"], a["inline"]) for a in parsed["attachments"]]
    assert files == [("report.pdf", "application/pdf", PDF, False), ("billede æøå.png", "image/png", PNG, False)]


def test_parse_message_names_attachments_without_filename():
    parsed = _parse_message(make_raw(attachments=[(PDF, "application", "pdf", None)]), 1, "Inbox", 0)
    assert parsed["attachments"][0]["filename"] == "attachment-1.pdf"


def test_parse_message_without_attachments():
    assert _parse_message(make_raw(), 1, "Inbox", 0)["attachments"] == []


def test_inline_image_is_marked_inline():
    msg = EmailMessage()
    msg["Message-ID"] = "<inline@test>"
    msg.set_content("plain")
    msg.add_alternative('<p>Hi</p><img src="cid:logo123@test">', subtype="html")
    msg.get_payload()[1].add_related(PNG, maintype="image", subtype="png", cid="<logo123@test>")
    msg.add_attachment(PDF, maintype="application", subtype="pdf", filename="real.pdf")
    parsed = _parse_message(msg.as_bytes(), 1, "Inbox", 0)
    by_name = {a["filename"]: a for a in parsed["attachments"]}
    assert by_name["real.pdf"]["inline"] is False
    logo = next(a for a in parsed["attachments"] if a["content_id"] == "logo123@test")
    assert logo["inline"] is True and logo["data"] == PNG


# --- Storage -----------------------------------------------------------------
def _store(message_id="m1@test", folder="Inbox"):
    parsed = _parse_message(make_raw(message_id, [(PDF, "application", "pdf", "report.pdf")]), 1, folder, 0)
    parsed["server_folder"] = "INBOX"
    assert database.save_email(parsed)
    return next(m["id"] for m in database.get_saved_emails() if m["message_id"] == message_id)


def test_saved_attachments_and_count_without_loading_data():
    email_id = _store()
    row = database.get_saved_emails()[0]
    assert row["attachment_count"] == 1
    assert "data" not in row
    assert Email.from_row(row).attachment_count == 1

    [info] = database.get_attachments(email_id)
    assert (info["filename"], info["size"], info["inline"]) == ("report.pdf", len(PDF), 0)
    assert "data" not in info
    assert database.get_attachment_data(info["id"]) == PDF


def test_duplicate_mail_does_not_duplicate_attachments():
    email_id = _store()
    parsed = _parse_message(make_raw("m1@test", [(PDF, "application", "pdf", "report.pdf")]), 1, "Inbox", 0)
    assert database.save_email(parsed) is False
    assert len(database.get_attachments(email_id)) == 1


def test_copy_delete_and_empty_trash_handle_attachments():
    email_id = _store()
    copy_id = database.copy_email(email_id, "Spam")
    assert database.get_attachment_data(database.get_attachments(copy_id)[0]["id"]) == PDF

    database.delete_email(copy_id)
    assert database.get_attachments(copy_id) == []
    assert len(database.get_attachments(email_id)) == 1  # The original keeps its file

    database.move_email(email_id, "Trash")
    database.empty_trash()
    with database.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0


def test_sign_out_removes_attachments():
    _store()
    database.clear_emails()
    with database.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0


# --- Sending -----------------------------------------------------------------
def test_queue_mail_stores_attachments_with_guessed_type():
    assert outbox.queue_mail("r@test.dk", "Hi", "Body", attachments=[{"filename": "a.pdf", "data": PDF}])
    mail = database.get_outbox_mails()[0]
    [att] = database.get_attachments_with_data(mail["id"])
    assert (att["filename"], att["content_type"], att["data"]) == ("a.pdf", "application/pdf", PDF)


def test_send_email_builds_a_multipart_message(monkeypatch):
    database.save_credentials("me@test.com", "pw", "imap.test.com", "smtp.test.com", 465)
    sent = []

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_exc):
            return False
        def login(self, *_args):
            pass
        def send_message(self, msg):
            sent.append(msg.as_bytes())

    monkeypatch.setattr(outbox.smtplib, "SMTP_SSL", FakeSMTP)
    attachments = [{"filename": "report.pdf", "data": PDF, "content_type": "application/pdf"},
                   {"filename": "notes.unknownext", "data": b"x"}]
    assert outbox.send_email("r@test.dk", "Hi", "Body text", attachments=attachments)

    msg = email.message_from_bytes(sent[0], policy=default)
    assert msg.get_content_type() == "multipart/mixed"
    assert msg.get_body(("plain",)).get_content().strip() == "Body text"
    parts = list(msg.iter_attachments())
    assert [(p.get_filename(), p.get_content_type()) for p in parts] == [
        ("report.pdf", "application/pdf"), ("notes.unknownext", "application/octet-stream")]
    assert parts[0].get_payload(decode=True) == PDF


def test_send_without_attachments_stays_plain(monkeypatch):
    msg = EmailMessage()
    msg.set_content("x")
    outbox.add_attachments(msg, [])
    assert msg.get_content_type() == "text/plain"


# --- Sync only downloads new mail ---------------------------------------------
class SyncClient:
    def __init__(self, messages):
        self.messages = messages  # uid -> raw bytes
        self.full_fetches = []

    def select_folder(self, _name, readonly=False):
        assert readonly

    def search(self, _criteria):
        return sorted(self.messages)

    def fetch(self, uids, what):
        if what == ["RFC822"]:
            self.full_fetches.extend(uids)
            return {uid: {b"RFC822": self.messages[uid]} for uid in uids}
        assert what[0].startswith("BODY.PEEK[HEADER.FIELDS")
        result = {}
        for uid in uids:
            header = email.message_from_bytes(self.messages[uid], policy=default)["Message-ID"]
            result[uid] = {b"BODY[HEADER.FIELDS (MESSAGE-ID)]": f"Message-ID: {header}\r\n\r\n".encode()}
        return result


def test_sync_downloads_only_unknown_messages():
    client = SyncClient({1: make_raw("old@test"), 2: make_raw("new@test", [(PDF, "application", "pdf", "f.pdf")])})
    assert _sync_folder(client, "INBOX", "Inbox", 0, "INBOX") == 2
    assert sorted(client.full_fetches) == [1, 2]

    client.messages[3] = make_raw("newest@test")
    client.full_fetches.clear()
    assert _sync_folder(client, "INBOX", "Inbox", 0, "INBOX") == 1
    assert client.full_fetches == [3]  # Already-stored mail is not downloaded again
    assert {m["message_id"]: m["attachment_count"] for m in database.get_saved_emails()} == {
        "old@test": 0, "new@test": 1, "newest@test": 0}


def test_sync_downloads_in_batches():
    client = SyncClient({uid: make_raw(f"m{uid}@test") for uid in range(1, 26)})
    calls = []
    original = client.fetch
    client.fetch = lambda uids, what: (calls.append((len(uids), what[0])), original(uids, what))[1]
    _sync_folder(client, "INBOX", "Inbox", 0, "INBOX")
    assert [n for n, what in calls if what == "RFC822"] == [10, 10, 5]


# --- Helpers -----------------------------------------------------------------
def test_safe_filename():
    assert safe_filename("report.pdf") == "report.pdf"
    assert safe_filename("../../.bashrc") == "bashrc"
    assert safe_filename("..\\..\\evil.exe") == "evil.exe"
    assert safe_filename('a<b>:c"d|e?f*g.txt') == "a_b__c_d_e_f_g.txt"
    assert safe_filename("") == "attachment"
    assert safe_filename("..") == "attachment"
    assert safe_filename("billede æøå.png") == "billede æøå.png"


def test_inline_images_replaces_cid_and_respects_budget():
    images = [{"content_id": "Logo@Test", "content_type": "image/png", "data": PNG},
              {"content_id": "big@test", "content_type": "image/png", "data": b"x" * 3000}]
    html = '<img src="cid:logo@test"><img src="CID:big@test"><img src="cid:missing@test">'
    out = inline_images(html, images, budget=1000)
    assert 'src="data:image/png;base64,' in out
    assert "cid:logo@test" not in out
    assert "CID:big@test" in out  # Over the budget: left as it was
    assert "cid:missing@test" in out
    assert inline_images(html, []) == html
