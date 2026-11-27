import pytest
from SQL import database
from mailFunctions.outbox import queue_mail


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """
    Creates a fresh, temporary SQLite database for each test,
    so the real database (SQL/mails.db) is not affected.
    """
    test_db_file = tmp_path / "test_mails.db"
    monkeypatch.setattr(database, "DB_PATH", str(test_db_file))
    database.init_db()


def test_save_email_and_avoid_duplicates():
    """Tests that a mail is saved and that duplicates (same message_id) are rejected."""
    sample_email = {
        "message_id": "unique-id-12345",
        "from": "sender@test.com",
        "to": "receiver@test.com",
        "subject": "Test Subject",
        "date": "2026-11-20 12:00:00",
        "body": "This is a simple test.",
        "folder": "Inbox",
        "email_sent": 0,
    }

    # 1. Save the mail the first time -> expect True
    assert database.save_email(sample_email) is True

    # 2. Try saving with the same message_id again -> expect False (duplicate rejected)
    assert database.save_email(sample_email) is False

    # 3. Check that there is only 1 mail in the database
    saved_mails = database.get_saved_emails()
    assert len(saved_mails) == 1
    assert saved_mails[0]["subject"] == "Test Subject"


def test_mark_email_as_read():
    """Tests that an unread mail can be marked as read."""
    sample_email = {
        "message_id": "read-test-id",
        "from": "sender@test.com",
        "to": "receiver@test.com",
        "subject": "Read test",
        "date": "2026-11-20 12:00:00",
        "body": "Content",
        "folder": "Inbox",
        "email_sent": 0,
    }
    database.save_email(sample_email)
    emails = database.get_saved_emails()
    email_id = emails[0]["id"]
    assert emails[0]["mark_read"] == 0

    # Mark as read
    database.mark_read(email_id)

    # Check that mark_read is now 1
    updated_emails = database.get_saved_emails()
    assert updated_emails[0]["mark_read"] == 1


def test_queue_mail_creates_outbox_entry():
    """Tests that queue_mail puts a mail in the Outbox folder."""
    success = queue_mail(
        recipient="recipient@test.dk",
        subject="Outgoing test",
        body="Hello world",
        cc="cc@test.dk",
        in_reply_to="<orig-id@test.dk>",
    )
    assert success is True

    outbox = database.get_outbox_mails()
    assert len(outbox) == 1
    assert outbox[0]["recipient"] == "recipient@test.dk"
    assert outbox[0]["folder"] == "Outbox"
    assert outbox[0]["email_sent"] == 0
    assert outbox[0]["in_reply_to"] == "orig-id@test.dk"


def test_get_latest_email_per_folder():
    """get_latest_email(folder) only looks at that folder."""
    base = {"from": "a@test.com", "to": "b@test.com", "subject": "s", "body": "b", "email_sent": 0}
    database.save_email({**base, "message_id": "inbox-new", "date": "2026-11-25 12:00:00", "folder": "Inbox"})
    database.save_email({**base, "message_id": "sent-old", "date": "2026-11-20 12:00:00", "folder": "Outbox", "email_sent": 1})

    assert database.get_latest_email()["message_id"] == "inbox-new"
    assert database.get_latest_email("Outbox")["message_id"] == "sent-old"
    assert database.get_latest_email("Inbox")["message_id"] == "inbox-new"
