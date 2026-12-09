"""Tests for the model layer and the pure view helpers (no Qt widgets needed)."""

import imaplib
from datetime import datetime

import pytest

from SQL import database
from models import account
from models.email import Email
from models.mailbox import Mailbox
from models.providers import suggest_servers
from views.formatting import format_shortcut, friendly_date, full_date


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """Fresh temporary database per test, so SQL/mails.db is not touched."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def make_email(id, folder="Inbox", read=False, sent=False, **fields):
    data = dict(sender="Alice <alice@test.com>", recipient="bob@test.com", cc="", bcc="",
                subject="Hello", date="2026-11-20 12:00:00", body="Body text", body_html="")
    data.update(fields)
    return Email(id=id, folder=folder, read=read, sent=sent, **data)


# --- Email -------------------------------------------------------------------
def test_email_from_row_turns_null_columns_into_empty_strings():
    row = {"id": 7, "folder": "Inbox", "sender": None, "recipient": None, "cc": None, "bcc": None,
           "subject": None, "date_str": None, "body": None, "body_html": None,
           "mark_read": 1, "email_sent": 0}
    email = Email.from_row(row)
    assert email.id == 7
    assert email.sender == "" and email.subject == "" and email.body_html == ""
    assert email.read is True and email.sent is False


def test_email_from_database_row():
    database.save_email({"message_id": "m1", "from": "a@test.com", "to": "b@test.com",
                         "subject": "Hi", "date": "2026-11-20 12:00:00", "body": "x", "folder": "Inbox"})
    email = Email.from_row(database.get_saved_emails()[0])
    assert (email.sender, email.subject, email.date, email.read) == ("a@test.com", "Hi", "2026-11-20 12:00:00", False)


def test_display_name_strips_address():
    assert make_email(1, sender='"Alice Smith" <alice@test.com>').display_name == "Alice Smith"
    assert make_email(2, sender="plain@test.com").display_name == "plain@test.com"
    # Sent mail shows the recipient
    assert make_email(3, folder="Outbox", recipient="Bob <bob@test.com>").display_name == "Bob"


def test_matches_is_case_insensitive_and_searches_body():
    email = make_email(1, subject="Quarterly Report", body="see attached numbers")
    assert email.matches("quarterly")
    assert email.matches("ATTACHED")
    assert email.matches("")
    assert not email.matches("invoice")


def test_reply_draft_prefixes_subject_once_and_quotes_body():
    email = make_email(
        1,
        sender="Alice <alice@test.com>",
        recipient="bob@test.com",
        subject="Project update",
        date="2026-11-11 19:18:00",
        body="Line 1\n\nLine 2",
        message_id="<orig-123@test.com>",
    )
    draft = email.reply_draft()
    assert draft["to"] == "Alice <alice@test.com>"
    assert draft["cc"] == ""
    assert draft["subject"] == "Re: Project update"
    assert draft["in_reply_to"] == "orig-123@test.com"
    assert draft["body"] == (
        "\n\nOn Wed, Nov 11, 2026 at 19:18, Alice <alice@test.com> wrote:\n"
        "> Line 1\n>\n> Line 2"
    )

    re_email = make_email(2, subject="re: Already a reply")
    assert re_email.reply_draft()["subject"] == "re: Already a reply"


def test_reply_draft_outgoing_uses_recipient():
    sent_mail = make_email(
        1,
        folder="Outbox",
        sender="me@test.com",
        recipient="client@test.com",
        subject="Invoice",
    )
    draft = sent_mail.reply_draft()
    assert draft["to"] == "client@test.com"
    assert draft["subject"] == "Re: Invoice"


def test_reply_all_deduplicates_and_excludes_self_and_primary_recipient():
    email = make_email(
        1,
        sender="Alice <alice@test.com>",
        recipient="Bob <bob@test.com>, Carol <carol@test.com>",
        cc="alice@test.com, Dave <dave@test.com>, carol@test.com",
        subject="Team sync",
    )
    draft = email.reply_draft(reply_all=True, current_user="bob@test.com")
    assert draft["to"] == "Alice <alice@test.com>"
    assert draft["cc"] == "Carol <carol@test.com>, Dave <dave@test.com>"


def test_forward_draft_clears_recipients_and_threading_and_formats_header_block():
    email = make_email(
        1,
        sender="Alice <alice@test.com>",
        recipient="Bob <bob@test.com>",
        cc="Carol <carol@test.com>",
        subject="Project update",
        date="2026-11-11 19:18:00",
        body="See attached details.",
        message_id="<orig-123@test.com>",
    )
    draft = email.forward_draft()
    assert draft["to"] == ""
    assert draft["cc"] == ""
    assert draft["in_reply_to"] == ""
    assert draft["subject"] == "Fwd: Project update"
    assert draft["body"] == (
        "\n\n---------- Forwarded message ---------\n"
        "From: Alice <alice@test.com>\n"
        "Date: Wed, Nov 11, 2026 at 19:18\n"
        "Subject: Project update\n"
        "To: Bob <bob@test.com>\n"
        "Cc: Carol <carol@test.com>\n\n"
        "See attached details."
    )

    already_fwd = make_email(2, subject="Fw: Already forwarded", cc="")
    fwd2 = already_fwd.forward_draft()
    assert fwd2["subject"] == "Fw: Already forwarded"
    assert "Cc:" not in fwd2["body"]


# --- Mailbox -----------------------------------------------------------------
def test_mailbox_filters_by_folder_and_query():
    box = Mailbox()
    box.set_emails([
        make_email(1, subject="Lunch"),
        make_email(2, subject="Meeting"),
        make_email(3, folder="Outbox", subject="Lunch reply", sent=True),
    ])
    assert [e.id for e in box.visible()] == [1, 2]

    box.query = "lunch"
    assert [e.id for e in box.visible()] == [1]

    box.open_folder("Outbox")
    assert [e.id for e in box.visible()] == [3]


def test_mailbox_counts_unread_and_pending():
    box = Mailbox()
    box.set_emails([
        make_email(1, read=False),
        make_email(2, read=True),
        make_email(3, folder="Outbox", sent=False),
        make_email(4, folder="Outbox", sent=True),
    ])
    assert box.counts() == {"Inbox": 1, "Drafts": 0, "Outbox": 1, "Spam": 0, "Trash": 0}


def test_unread_counts_only_inbox_but_shows_everywhere():
    box = Mailbox()
    box.set_emails([make_email(1, folder="Trash"), make_email(2, folder="Outbox")])
    assert box.emails[0].is_unread  # Bold in the Trash list...
    assert not box.emails[1].is_unread  # ...but sent mail is never unread
    assert box.counts()["Inbox"] == 0  # ...and only the Inbox has a badge


def test_target_folders_skip_own_folder_and_outbox():
    box = Mailbox()
    assert box.target_folders(make_email(1, folder="Inbox")) == ["Spam", "Trash"]
    assert box.target_folders(make_email(2, folder="Trash")) == ["Inbox", "Spam"]
    assert box.target_folders(make_email(3, folder="Outbox")) == ["Inbox", "Spam", "Trash"]


def test_changing_folder_clears_selection():
    box = Mailbox()
    box.selected_id = 5
    box.open_folder("Inbox")
    assert box.selected_id == 5
    box.open_folder("Outbox")
    assert box.selected_id is None


def test_empty_message_depends_on_state():
    box = Mailbox()
    assert box.empty_message()[0] == "Nothing here yet"
    box.set_emails([make_email(1)])
    assert box.empty_message()[0] == "Select an email to read"
    box.query = "nothing matches this"
    assert box.empty_message()[0] == "No matches"


def test_mailbox_custom_folders_operations():
    box = Mailbox()
    box.set_custom_folders(["Work", "Receipts"])
    assert box.can_modify_folder("Work") is True
    for protected in ("Inbox", "Outbox", "Spam", "Trash", "My Folders"):
        assert box.can_modify_folder(protected) is False

    box.set_emails([
        make_email(1, folder="Inbox", read=False),
        make_email(2, folder="Work", read=False),
        make_email(3, folder="Work", read=True),
    ])
    assert box.counts()["Work"] == 1
    assert box.counts()["Receipts"] == 0
    assert box.folder_email_count("Work") == 2

    box.open_folder("Work")
    assert [e.id for e in box.visible()] == [2, 3]
    assert box.target_folders(make_email(2, folder="Work")) == ["Inbox", "Spam", "Trash", "Receipts"]
    assert "Work" in box.empty_message()[1] or box.visible()

    box.set_custom_folders(["Receipts"])
    assert box.folder == "Inbox"  # Removed folder falls back to Inbox


# --- Providers ---------------------------------------------------------------
def test_suggest_servers():
    assert suggest_servers("me@gmail.com") == ("imap.gmail.com", "smtp.gmail.com", 465)
    assert suggest_servers("me@Foo.dk") == ("imap.foo.dk", "smtp.foo.dk", 465)
    assert suggest_servers("me") is None
    assert suggest_servers("me@") is None


# --- Account -----------------------------------------------------------------
def test_sign_in_wrong_password_gives_friendly_error(monkeypatch):
    def fail(*_args):
        raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
    monkeypatch.setattr(account, "verify_login", fail)

    with pytest.raises(account.LoginError, match="Wrong email or password"):
        account.sign_in("me@test.com", "bad", "imap.test.com", "smtp.test.com", 465)
    assert not account.is_signed_in()


def test_sign_in_saves_credentials_and_sign_out_clears_everything(monkeypatch):
    monkeypatch.setattr(account, "verify_login", lambda *_args: True)

    account.sign_in("me@test.com", "pw", "imap.test.com", "smtp.test.com", 465)
    assert account.current_user() == "me@test.com"

    database.save_email({"message_id": "m1", "subject": "x", "folder": "Inbox"})
    account.sign_out()
    assert account.current_user() is None
    assert database.get_saved_emails() == []


# --- Formatting --------------------------------------------------------------
def test_friendly_date():
    now = datetime.now()
    assert friendly_date(now.strftime("%Y-%m-%d") + " 09:05:00") == "09:05"
    assert friendly_date("2001-03-04 10:00:00") == "2001-03-04"
    assert friendly_date("not a date") == "not a date"
    assert friendly_date(None) == ""


def test_full_date():
    assert full_date("2026-11-11 19:18:00") == "Wed, Nov 11, 2026 at 19:18"


def test_format_shortcut_per_platform():
    # macOS uses Cmd, Option, Return
    assert format_shortcut("Ctrl+F", "darwin") == "Cmd+F"
    assert format_shortcut("Ctrl+Alt+R", "darwin") == "Cmd+Option+R"
    assert format_shortcut("Ctrl+Shift+F", "darwin") == "Cmd+Shift+F"
    assert format_shortcut("Ctrl+Enter", "darwin") == "Cmd+Return"
    # Windows and Linux keep Ctrl, Alt, Enter
    for plat in ("win32", "linux"):
        assert format_shortcut("Ctrl+F", plat) == "Ctrl+F"
        assert format_shortcut("Ctrl+Alt+R", plat) == "Ctrl+Alt+R"
        assert format_shortcut("Ctrl+Shift+F", plat) == "Ctrl+Shift+F"
        assert format_shortcut("Ctrl+Enter", plat) == "Ctrl+Enter"
