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


def _save(message_id, folder="Inbox", email_sent=0):
    database.save_email({"message_id": message_id, "from": "a@test.com", "to": "b@test.com",
                         "subject": message_id, "date": "2026-11-20 12:00:00", "body": "b",
                         "folder": folder, "email_sent": email_sent})
    return next(m["id"] for m in database.get_saved_emails() if m["message_id"] == message_id)


def test_set_read_can_mark_unread_again():
    email_id = _save("unread-again")
    database.set_read(email_id, True)
    assert database.get_saved_emails()[0]["mark_read"] == 1
    database.set_read(email_id, False)
    assert database.get_saved_emails()[0]["mark_read"] == 0


def test_move_email_changes_folder_and_survives_resync():
    email_id = _save("move-me")
    database.move_email(email_id, "Trash")
    assert database.get_saved_emails()[0]["folder"] == "Trash"

    # The next sync sees the same message on the server; it must not reappear in the Inbox
    assert database.save_email({"message_id": "move-me", "folder": "Inbox"}) is False
    assert [m["folder"] for m in database.get_saved_emails()] == ["Trash"]


def test_moving_sent_mail_marks_it_read():
    email_id = _save("sent-mail", folder="Outbox", email_sent=1)
    database.move_email(email_id, "Trash")
    row = database.get_saved_emails()[0]
    assert (row["folder"], row["mark_read"]) == ("Trash", 1)


def test_trashing_unsent_mail_takes_it_out_of_the_send_queue():
    email_id = _save("not-sent-yet", folder="Outbox", email_sent=0)
    database.move_email(email_id, "Trash")
    assert database.get_outbox_mails() == []


def test_copy_email_keeps_the_original():
    email_id = _save("copy-me")
    database.set_read(email_id, True)
    copy_id = database.copy_email(email_id, "Spam")

    rows = {m["id"]: m for m in database.get_saved_emails()}
    assert len(rows) == 2
    assert rows[email_id]["folder"] == "Inbox"
    assert rows[copy_id]["folder"] == "Spam"
    assert rows[copy_id]["subject"] == "copy-me" and rows[copy_id]["mark_read"] == 1
    assert rows[copy_id]["message_id"] != "copy-me"

    # Copying twice works too (each copy gets its own message_id)
    assert database.copy_email(email_id, "Spam") is not None
    assert database.copy_email(12345, "Spam") is None


def test_nothing_can_be_put_in_the_outbox():
    email_id = _save("received")
    with pytest.raises(ValueError):
        database.move_email(email_id, "Outbox")
    with pytest.raises(ValueError):
        database.copy_email(email_id, "Outbox")
    assert database.get_outbox_mails() == []


# --- Server deletes (queue) ---------------------------------------------------
def _save_server(message_id, folder="Inbox", email_sent=0, server_folder="INBOX"):
    database.save_email({"message_id": message_id, "subject": message_id, "folder": folder,
                         "email_sent": email_sent, "server_folder": server_folder})
    return next(m["id"] for m in database.get_saved_emails() if m["message_id"] == message_id)


def _queue():
    return [(a["kind"], a["message_id"], a["source"], a["target"]) for a in database.get_pending_actions()]


def test_trashing_server_mail_queues_a_server_trash():
    email_id = _save_server("srv")
    database.move_email(email_id, "Trash")
    assert _queue() == [("trash", "srv", "INBOX", "TRASH")]
    assert database.get_saved_emails()[0]["server_folder"] == "TRASH"


def test_local_only_mail_never_touches_the_server():
    copy_id = database.copy_email(_save_server("orig"), "Spam")
    unsent = _save_server("unsent", folder="Outbox", server_folder="")
    database.move_email(copy_id, "Trash")
    database.move_email(unsent, "Trash")
    database.delete_email(copy_id)
    database.delete_email(unsent)
    assert _queue() == []
    assert [m["message_id"] for m in database.get_saved_emails()] == ["orig"]


def test_moving_to_spam_stays_local():
    database.move_email(_save_server("spammy"), "Spam")
    assert _queue() == []


def test_restoring_from_trash_queues_a_restore():
    inbox = _save_server("in")
    sent = _save_server("out", folder="Outbox", email_sent=1, server_folder="SENT")
    database.move_email(inbox, "Trash")
    database.move_email(sent, "Trash")
    database.move_email(inbox, "Inbox")
    database.move_email(sent, "Spam")
    assert _queue()[2:] == [("restore", "in", "TRASH", "INBOX"), ("restore", "out", "TRASH", "SENT")]
    rows = {m["message_id"]: m["server_folder"] for m in database.get_saved_emails()}
    assert rows == {"in": "INBOX", "out": "SENT"}


def test_delete_permanently_after_trash():
    email_id = _save_server("gone")
    database.move_email(email_id, "Trash")
    database.delete_email(email_id)
    assert database.get_saved_emails() == []
    # The trash runs first, so the delete finds the message in the server's Trash
    assert _queue() == [("trash", "gone", "INBOX", "TRASH"), ("delete", "gone", "TRASH", "")]


def test_queue_helpers():
    database.delete_email(_save_server("x"))
    action = database.get_pending_actions()[0]
    database.fail_action(action["id"], "boom")
    action = database.get_pending_actions()[0]
    assert (action["attempts"], action["last_error"]) == (1, "boom")
    database.finish_action(action["id"])
    assert database.get_pending_actions() == []


def test_mark_on_server_links_sent_mail_once():
    queue_mail("r@test.dk", "Hi", "Body")
    message_id = database.get_saved_emails()[0]["message_id"]
    database.mark_on_server(message_id, "SENT")
    assert database.get_saved_emails()[0]["server_folder"] == "SENT"
    database.mark_on_server(message_id, "INBOX")  # Already linked: unchanged
    assert database.get_saved_emails()[0]["server_folder"] == "SENT"


def test_sign_out_clears_the_queue():
    database.delete_email(_save_server("y"))
    database.clear_emails()
    assert database.get_pending_actions() == []


def test_migration_backfills_server_folder(tmp_path, monkeypatch):
    import sqlite3
    old_db = tmp_path / "old.db"
    with sqlite3.connect(old_db) as conn:
        conn.execute("""CREATE TABLE emails (id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE,
                        sender TEXT, recipient TEXT, subject TEXT, date_str TEXT, body TEXT,
                        folder TEXT, mark_read BOOL, email_sent BOOL)""")
        conn.executemany("INSERT INTO emails (message_id, folder, email_sent) VALUES (?, ?, ?)",
                         [("a", "Inbox", 0), ("b", "Outbox", 1), ("c", "Outbox", 0), ("d", "Trash", 0)])
    monkeypatch.setattr(database, "DB_PATH", str(old_db))
    database.init_db()
    database.init_db()  # Running again changes nothing
    rows = {m["message_id"]: m["server_folder"] for m in database.get_saved_emails()}
    assert rows == {"a": "INBOX", "b": "SENT", "c": "", "d": ""}


def test_empty_trash_deletes_only_trash_and_queues_server_deletes():
    on_server = _save_server("t1")
    local_copy = database.copy_email(_save_server("keep"), "Trash")
    database.move_email(on_server, "Trash")
    database.get_saved_emails()  # sanity: three rows
    assert database.empty_trash() == 2
    assert [m["message_id"] for m in database.get_saved_emails()] == ["keep"]
    # Only the server mail is deleted on the server; the local copy just disappears
    assert _queue() == [("trash", "t1", "INBOX", "TRASH"), ("delete", "t1", "TRASH", "")]
    assert database.empty_trash() == 0


# --- Custom folders ("My Folders") -------------------------------------------
def test_create_and_list_custom_folders():
    assert database.create_folder("  Work  ") == "Work"
    assert database.create_folder("Archive") == "Archive"
    assert database.get_folders() == ["Archive", "Work"]

    with pytest.raises(ValueError):
        database.create_folder("   ")
    with pytest.raises(ValueError):
        database.create_folder("work")  # case-insensitive duplicate
    for reserved in ("Inbox", "Outbox", "Sent", "Spam", "Trash", "My Folders", "my folders"):
        with pytest.raises(ValueError):
            database.create_folder(reserved)


def test_rename_custom_folder_updates_emails_and_rejects_reserved():
    database.create_folder("projects")
    email_id = _save("proj-1")
    database.move_email(email_id, "projects")

    # Case-only rename works
    assert database.rename_folder("projects", "Projects") == "Projects"
    assert database.get_folders() == ["Projects"]
    assert database.get_saved_emails()[0]["folder"] == "Projects"

    # Full rename moves emails along
    assert database.rename_folder("Projects", "Clients") == "Clients"
    assert database.get_folders() == ["Clients"]
    assert database.get_saved_emails()[0]["folder"] == "Clients"

    database.create_folder("Personal")
    with pytest.raises(ValueError):
        database.rename_folder("Clients", "personal")
    for reserved in ("Inbox", "Outbox", "Sent", "Spam", "Trash", "My Folders"):
        with pytest.raises(ValueError):
            database.rename_folder("Clients", reserved)
        with pytest.raises(ValueError):
            database.rename_folder(reserved, "Other")


def test_delete_custom_folder_moves_emails_to_trash_and_protects_builtins():
    database.create_folder("Receipts")
    srv_id = _save_server("srv-r")
    local_id = database.copy_email(srv_id, "Receipts")
    database.move_email(srv_id, "Receipts")

    moved = database.delete_folder("Receipts")
    assert moved == 2
    assert database.get_folders() == []
    rows = {m["id"]: m for m in database.get_saved_emails()}
    assert rows[srv_id]["folder"] == "Trash"
    assert rows[local_id]["folder"] == "Trash"
    assert _queue() == [("trash", "srv-r", "INBOX", "TRASH")]

    for reserved in ("Inbox", "Outbox", "Sent", "Spam", "Trash", "My Folders", "my folders"):
        with pytest.raises(ValueError):
            database.delete_folder(reserved)
    with pytest.raises(ValueError):
        database.delete_folder("Missing")


def test_clear_emails_clears_custom_folders():
    database.create_folder("Temp")
    database.clear_emails()
    assert database.get_folders() == []
