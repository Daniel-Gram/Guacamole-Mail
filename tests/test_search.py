"""Tests for multi-term search, operators, date filters, structured SearchFilter and sorting."""

from datetime import date

import pytest

from SQL import database
from models.email import Email
from models.mailbox import Mailbox
from models.search import SearchFilter, parse_date_bounds, parse_email_date

TODAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def make_email(id, folder="Inbox", read=False, sent=False, **fields):
    data = dict(
        sender="Alice <alice@test.com>",
        recipient="bob@test.com",
        cc="",
        bcc="",
        subject="Hello",
        date="2026-12-08 10:00:00",
        body="Body text",
        body_html="",
        attachment_count=0,
        attachment_names="",
    )
    data.update(fields)
    return Email(id=id, folder=folder, read=read, sent=sent, **data)


def test_parse_email_date_handles_iso_rfc_and_invalid():
    assert parse_email_date("2026-12-08 14:30:00") == date(2026, 12, 8)
    assert parse_email_date("2026-12-08") == date(2026, 12, 8)
    assert parse_email_date("Mon, 7 Dec 2026 10:00:00 +0000") == date(2026, 12, 7)
    assert parse_email_date("not a date") is None
    assert parse_email_date("") is None


def test_parse_date_bounds_supports_iso_danish_month_year_and_relative():
    assert parse_date_bounds("today", TODAY) == (date(2026, 12, 9), date(2026, 12, 9))
    assert parse_date_bounds("yesterday", TODAY) == (date(2026, 12, 8), date(2026, 12, 8))
    assert parse_date_bounds("7d", TODAY) == (date(2026, 12, 2), date(2026, 12, 9))
    assert parse_date_bounds("2026-11-15", TODAY) == (date(2026, 11, 15), date(2026, 11, 15))
    assert parse_date_bounds("15-11-2026", TODAY) == (date(2026, 11, 15), date(2026, 11, 15))
    assert parse_date_bounds("15/11/2026", TODAY) == (date(2026, 11, 15), date(2026, 11, 15))
    assert parse_date_bounds("2026-02", TODAY) == (date(2026, 2, 1), date(2026, 2, 28))
    assert parse_date_bounds("2026", TODAY) == (date(2026, 1, 1), date(2026, 12, 31))
    assert parse_date_bounds("bad-date", TODAY) is None


def test_multi_word_phrases_exclusions_and_attachments():
    mail = make_email(
        1,
        sender="Alice Smith <alice@company.dk>",
        subject="Q4 Invoice ready",
        body="Please review the security alert before Friday.",
        attachment_count=1,
        attachment_names="faktura_2026.pdf",
    )
    # Multi-word AND across different fields
    assert mail.matches("alice invoice")
    assert mail.matches("faktura_2026.pdf")
    assert not mail.matches("alice newsletter")

    # Quoted exact phrase
    assert mail.matches('"security alert"')
    assert not mail.matches('"alert security"')

    # Exclusion with -
    assert mail.matches("invoice -spam")
    assert not mail.matches("invoice -alice")
    assert not mail.matches('-from:company.dk')


def test_search_operators_from_to_subject_has_is_date():
    mails = [
        make_email(1, sender="Google <no-reply@google.com>", subject="Security alert",
                   date="2026-12-09 09:00:00", read=False, attachment_count=0),
        make_email(2, sender="Alice <alice@work.dk>", recipient="bob@work.dk", cc="carol@work.dk",
                   subject="Invoice #42", date="2026-12-03 14:00:00", read=True,
                   attachment_count=2, attachment_names="invoice.pdf notes.txt"),
        make_email(3, sender="Bob <bob@work.dk>", subject="Old contract",
                   date="2025-05-10 08:00:00", read=True, attachment_count=1, folder="Outbox", sent=True),
    ]

    assert [e.id for e in SearchFilter(query="from:alice").apply(mails, "Inbox", TODAY)] == [2]
    assert [e.id for e in SearchFilter(query="to:carol").apply(mails, "Inbox", TODAY)] == [2]
    assert [e.id for e in SearchFilter(query="subject:alert").apply(mails, "Inbox", TODAY)] == [1]
    assert [e.id for e in SearchFilter(query="has:attachment").apply(mails, "Inbox", TODAY)] == [2]
    assert [e.id for e in SearchFilter(query="is:unread").apply(mails, "Inbox", TODAY)] == [1]
    assert [e.id for e in SearchFilter(query="is:read").apply(mails, "Inbox", TODAY)] == [2]
    assert [e.id for e in SearchFilter(query="after:2026-12-05").apply(mails, "Inbox", TODAY)] == [1]
    assert [e.id for e in SearchFilter(query="before:05-12-2026").apply(mails, "Inbox", TODAY)] == [2]
    assert [e.id for e in SearchFilter(query="date:today").apply(mails, "Inbox", TODAY)] == [1]
    assert [e.id for e in SearchFilter(query="in:all date:2025").apply(mails, "Inbox", TODAY)] == [3]
    assert [e.id for e in SearchFilter(query="in:sent contract").apply(mails, "Inbox", TODAY)] == [3]


def test_structured_date_presets_and_custom_range():
    mails = [
        make_email(1, date="2026-12-09 08:00:00"),  # today
        make_email(2, date="2026-12-05 12:00:00"),  # 4 days ago (within 7d)
        make_email(3, date="2026-11-20 12:00:00"),  # 19 days ago (within 30d)
        make_email(4, date="2026-03-10 12:00:00"),  # this year
        make_email(5, date="2025-12-01 12:00:00"),  # last year
    ]

    assert [e.id for e in SearchFilter(date_preset="today").apply(mails, "Inbox", TODAY)] == [1]
    assert [e.id for e in SearchFilter(date_preset="7d").apply(mails, "Inbox", TODAY)] == [1, 2]
    assert [e.id for e in SearchFilter(date_preset="30d").apply(mails, "Inbox", TODAY)] == [1, 2, 3]
    assert [e.id for e in SearchFilter(date_preset="year").apply(mails, "Inbox", TODAY)] == [1, 2, 3, 4]

    # Custom closed and open-ended ranges
    custom = SearchFilter(date_preset="custom", date_from=date(2026, 3, 1), date_to=date(2026, 11, 30))
    assert [e.id for e in custom.apply(mails, "Inbox", TODAY)] == [3, 4]

    only_from = SearchFilter(date_preset="custom", date_from=date(2026, 12, 1), date_to=None)
    assert [e.id for e in only_from.apply(mails, "Inbox", TODAY)] == [1, 2]

    only_to = SearchFilter(date_preset="custom", date_from=None, date_to=date(2026, 3, 10))
    assert [e.id for e in only_to.apply(mails, "Inbox", TODAY)] == [4, 5]


def test_structured_filters_scope_and_sorting():
    mails = [
        make_email(1, sender="Zoe <z@x.dk>", subject="Beta", date="2026-12-09 10:00:00", read=False),
        make_email(2, sender="Anna <a@x.dk>", subject="Gamma", date="2026-12-07 10:00:00", read=True, attachment_count=1),
        make_email(3, sender="Mads <m@x.dk>", subject="Alpha", date="2026-12-08 10:00:00", folder="Outbox", sent=True),
    ]

    assert [e.id for e in SearchFilter(sort="newest").apply(mails, "Inbox", TODAY)] == [1, 2]
    assert [e.id for e in SearchFilter(sort="oldest").apply(mails, "Inbox", TODAY)] == [2, 1]
    assert [e.id for e in SearchFilter(sort="sender").apply(mails, "Inbox", TODAY)] == [2, 1]
    assert [e.id for e in SearchFilter(sort="subject", scope="all").apply(mails, "Inbox", TODAY)] == [3, 1, 2]

    f = SearchFilter(unread_only=True, has_attachment=False, sender="zoe")
    assert [e.id for e in f.apply(mails, "Inbox", TODAY)] == [1]
    assert f.active_filter_count() == 2
    assert "Unread" in f.summary_parts()
    assert "From: zoe" in f.summary_parts()


def test_mailbox_uses_search_filter_and_empty_message():
    box = Mailbox()
    box.set_emails([
        make_email(1, subject="Old", date="2026-01-10 10:00:00", read=True),
        make_email(2, subject="Recent", date="2026-12-08 10:00:00", read=False, attachment_count=1),
    ])
    box.set_filters(SearchFilter(unread_only=True, has_attachment=True))
    assert [e.id for e in box.visible()] == [2]

    box.set_filters(SearchFilter(sender="nobody@nowhere.dk"))
    assert box.visible() == []
    assert box.empty_message()[0] == "No matches"

    box.reset_filters()
    assert len(box.visible()) == 2


def test_database_returns_attachment_names_for_search():
    database.save_email({
        "message_id": "att-search-1",
        "from": "a@test.dk",
        "to": "me@test.dk",
        "subject": "Docs",
        "date": "2026-12-08 10:00:00",
        "body": "See attached",
        "folder": "Inbox",
        "attachments": [
            {"filename": "budget_2026.xlsx", "content_type": "application/octet-stream", "data": b"123", "inline": False},
            {"filename": "logo.png", "content_type": "image/png", "data": b"456", "inline": True},
        ],
    })
    mail = Email.from_row(database.get_saved_emails()[0])
    assert mail.attachment_count == 1
    assert mail.matches("budget_2026.xlsx")
    assert not mail.matches("logo.png")  # Inline images are not listed as file attachments


def test_search_cache_does_not_break_email_equality_or_repeated_queries():
    a = make_email(1, sender="Alice <a@x.dk>", subject="Invoice 42", body="Quarterly budget report", date="2026-12-08 10:00:00")
    b = make_email(1, sender="Alice <a@x.dk>", subject="Invoice 42", body="Quarterly budget report", date="2026-12-08 10:00:00")
    assert a == b
    assert SearchFilter(query="budget").apply([a], "Inbox", TODAY) == [a]
    assert SearchFilter(query="from:alice after:2026-12-01").apply([a], "Inbox", TODAY) == [a]
    assert a == b  # Populated internal search cache must not affect Email equality
