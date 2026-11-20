import pytest
from SQL import database
from mailFunctions.outbox import queue_mail


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """
    Opretter en frisk, midlertidig SQLite-database for hver test,
    så den rigtige database (SQL/mails.db) ikke bliver påvirket.
    """
    test_db_file = tmp_path / "test_mails.db"
    monkeypatch.setattr(database, "DB_PATH", str(test_db_file))
    database.init_db()


def test_save_email_and_avoid_duplicates():
    """Tester at en mail gemmes, og at dubletter (samme message_id) afvises."""
    sample_email = {
        "message_id": "unique-id-12345",
        "from": "sender@test.com",
        "to": "receiver@test.com",
        "subject": "Test Emne",
        "date": "2026-11-20 12:00:00",
        "body": "Dette er en simpel test.",
        "folder": "Inbox",
        "email_sent": 0,
    }

    # 1. Gem mailen første gang -> forventer True
    assert database.save_email(sample_email) is True

    # 2. Forsøg at gemme med samme message_id igen -> forventer False (dublet afvises)
    assert database.save_email(sample_email) is False

    # 3. Verificer at der kun er 1 mail i databasen
    saved_mails = database.get_saved_emails()
    assert len(saved_mails) == 1
    assert saved_mails[0]["subject"] == "Test Emne"


def test_mark_email_as_read():
    """Tester at en ulæst mail kan markeres som læst."""
    sample_email = {
        "message_id": "read-test-id",
        "from": "sender@test.com",
        "to": "receiver@test.com",
        "subject": "Læse-test",
        "date": "2026-11-20 12:00:00",
        "body": "Indhold",
        "folder": "Inbox",
        "email_sent": 0,
    }
    database.save_email(sample_email)
    emails = database.get_saved_emails()
    email_id = emails[0]["id"]
    assert emails[0]["mark_read"] == 0

    # Marker som læst
    database.mark_read(email_id)

    # Verificer at mark_read nu er 1
    updated_emails = database.get_saved_emails()
    assert updated_emails[0]["mark_read"] == 1


def test_queue_mail_creates_outbox_entry():
    """Tester at queue_mail lægger en mail i Outbox mappen."""
    success = queue_mail(
        recipient="modtager@test.dk",
        subject="Udgående test",
        body="Hej verden",
        cc="cc@test.dk"
    )
    assert success is True

    outbox = database.get_outbox_mails()
    assert len(outbox) == 1
    assert outbox[0]["recipient"] == "modtager@test.dk"
    assert outbox[0]["folder"] == "Outbox"
    assert outbox[0]["email_sent"] == 0
