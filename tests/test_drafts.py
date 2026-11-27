"""Drafts: saving, updating, sending and where they may be moved."""

import pytest

from SQL import database
from mailFunctions import outbox
from models.email import Email
from models.mailbox import Mailbox


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def drafts():
    return [m for m in database.get_saved_emails() if m["folder"] == "Drafts"]


def test_save_new_draft():
    draft_id = outbox.save_draft(None, "bob@test.dk", "Half done", "Dear Bob,", cc="c@test.dk",
                                 attachments=[{"filename": "a.pdf", "data": b"%PDF"}])
    [row] = drafts()
    assert row["id"] == draft_id
    assert (row["recipient"], row["subject"], row["body"], row["cc"]) == ("bob@test.dk", "Half done", "Dear Bob,", "c@test.dk")
    assert (row["mark_read"], row["email_sent"], row["server_folder"]) == (1, 0, "")
    assert row["attachment_count"] == 1
    assert database.get_outbox_mails() == []  # A draft is never sent by the background thread


def test_saving_again_updates_the_same_draft_and_replaces_attachments():
    draft_id = outbox.save_draft(None, "", "v1", "first", attachments=[{"filename": "a.pdf", "data": b"1"}])
    message_id = drafts()[0]["message_id"]
    assert outbox.save_draft(draft_id, "bob@test.dk", "v2", "second",
                             attachments=[{"filename": "b.txt", "data": b"22"}]) == draft_id
    [row] = drafts()
    assert (row["subject"], row["body"], row["message_id"]) == ("v2", "second", message_id)
    assert [(a["filename"], a["data"]) for a in database.get_attachments_with_data(draft_id)] == [("b.txt", b"22")]


def test_saving_a_draft_that_was_deleted_makes_a_new_one():
    draft_id = outbox.save_draft(None, "", "v1", "x")
    database.move_email(draft_id, "Trash")
    new_id = outbox.save_draft(draft_id, "", "v2", "y")
    assert new_id != draft_id
    assert [d["subject"] for d in drafts()] == ["v2"]


def test_deleting_a_draft_never_touches_the_server():
    draft_id = outbox.save_draft(None, "", "x", "y")
    database.move_email(draft_id, "Trash")
    database.delete_email(draft_id)
    assert database.get_pending_actions() == []


def test_draft_rules_in_the_model():
    outbox.save_draft(None, "Bob <bob@test.dk>", "s", "b")
    draft = Email.from_row(drafts()[0])
    assert draft.is_draft and draft.is_outgoing and not draft.is_unread
    assert draft.display_name == "Bob"  # The list shows the recipient

    box = Mailbox()
    box.set_emails([draft])
    assert box.counts()["Drafts"] == 1
    assert box.target_folders(draft) == ["Trash"]
    inbox_mail = Email(id=9, folder="Inbox", sender="a", recipient="b", cc="", bcc="", subject="",
                       date="", body="", body_html="", read=True, sent=False)
    assert "Drafts" not in box.target_folders(inbox_mail)
    box.open_folder("Drafts")
    assert [e.id for e in box.visible()] == [draft.id]


def test_custom_folder_cannot_be_called_drafts():
    with pytest.raises(ValueError, match="reserved"):
        database.create_folder("Drafts")
    with pytest.raises(ValueError, match="reserved"):
        database.create_folder(" drafts ")


def test_custom_folders_are_targets_but_drafts_still_only_go_to_trash():
    database.create_folder("Work")
    draft_id = outbox.save_draft(None, "", "s", "b")
    box = Mailbox()
    box.set_custom_folders(database.get_folders())
    box.set_emails([Email.from_row(r) for r in database.get_saved_emails()])
    draft = next(e for e in box.emails if e.id == draft_id)
    assert box.target_folders(draft) == ["Trash"]
    inbox_mail = Email(id=9, folder="Inbox", sender="a", recipient="b", cc="", bcc="", subject="",
                       date="", body="", body_html="", read=True, sent=False)
    assert box.target_folders(inbox_mail) == ["Spam", "Trash", "Work"]
