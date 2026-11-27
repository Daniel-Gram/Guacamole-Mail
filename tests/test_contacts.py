"""Contacts: database, validation, ranking for the compose dropdown and recipient-field helpers."""

import pytest

from SQL import database
from models import account
from models.contacts import (
    Contact, current_token, other_addresses, rank, replace_current_token, validate,
)


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def c(id, name="", email="", phone="", notes=""):
    return Contact(id=id, name=name, email=email, phone=phone, notes=notes)


# --- Database ----------------------------------------------------------------
def test_create_read_update_delete():
    cid = database.create_contact(" Anna Berg ", "anna@test.dk", "+45 2012 3456", "Met at school")
    row = database.get_contact(cid)
    assert (row["name"], row["email"], row["phone"], row["notes"]) == ("Anna Berg", "anna@test.dk", "+45 2012 3456", "Met at school")

    database.update_contact(cid, "Anna B.", "anna@new.dk", "", "")
    assert Contact.from_row(database.get_contact(cid)).address == '"Anna B." <anna@new.dk>'  # "." must be quoted

    database.delete_contact(cid)
    assert database.get_contact(cid) is None
    assert database.get_contacts() == []


def test_contacts_are_sorted_by_name_ignoring_case():
    database.create_contact("bo", "bo@test.dk")
    database.create_contact("Anna", "anna@test.dk")
    database.create_contact("", "carl@test.dk")  # No name: sorted by email
    assert [r["email"] for r in database.get_contacts()] == ["anna@test.dk", "bo@test.dk", "carl@test.dk"]


def test_duplicate_email_is_rejected_ignoring_case():
    first = database.create_contact("Anna", "anna@test.dk")
    with pytest.raises(ValueError, match="already exists"):
        database.create_contact("Other", "ANNA@test.dk")
    other = database.create_contact("Bo", "bo@test.dk")
    with pytest.raises(ValueError, match="already exists"):
        database.update_contact(other, "Bo", "Anna@Test.dk")
    database.update_contact(first, "Anna Berg", "anna@test.dk")  # Keeping its own email is fine


def test_several_contacts_without_email_are_allowed():
    database.create_contact("Plumber", phone="12345678")
    database.create_contact("Dentist", phone="87654321")
    assert len(database.get_contacts()) == 2


def test_find_contact_by_email():
    cid = database.create_contact("Anna", "anna@test.dk")
    assert database.find_contact_by_email(" ANNA@test.dk ")["id"] == cid
    assert database.find_contact_by_email("nobody@test.dk") is None
    assert database.find_contact_by_email("") is None


def test_sign_out_removes_contacts():
    database.create_contact("Anna", "anna@test.dk")
    account.sign_out()
    assert database.get_contacts() == []


# --- Validation ----------------------------------------------------------------
def test_validate():
    assert validate("Anna", "", "") is None
    assert validate("", "anna@test.dk", "") is None
    assert validate("Anna", "anna@test.dk", "+45 (20) 12-34.56/7") is None
    assert "name or an email" in validate("  ", "  ", "123")
    assert "email address" in validate("Anna", "anna@", "")
    assert "email address" in validate("Anna", "an na@test.dk", "")
    assert "phone" in validate("Anna", "", "call me")


# --- Contact record --------------------------------------------------------------
def test_address_quotes_names_that_need_it():
    assert c(1, "Anna Berg", "a@test.dk").address == "Anna Berg <a@test.dk>"
    assert c(1, "Berg, Anna", "a@test.dk").address == '"Berg, Anna" <a@test.dk>'
    assert c(1, "", "a@test.dk").address == "a@test.dk"
    assert c(1, "", "", "123").display_name == "123"


def test_contacts_page_search():
    anna = c(1, "Anna Berg", "anna@test.dk", "+45 20 12 34 56", "Football team")
    assert anna.matches("berg") and anna.matches("ANNA@") and anna.matches("football")
    assert anna.matches("2012 34")
    assert not anna.matches("bo") and not anna.matches("9")
    assert anna.matches("")


# --- Ranking for the compose dropdown ------------------------------------------
PEOPLE = [
    c(1, "Anna Berg", "anna@test.dk", "+45 20 12 34 56"),
    c(2, "Jonas Andersen", "jonas@test.dk", "11 22 33 44"),
    c(3, "Bo Hansen", "bo.hansen@firma.dk", ""),
    c(4, "Hanna Lund", "hl@test.dk", ""),
    c(5, "No Email", "", "20 12 34 56"),
]


def names(results):
    return [contact.name for contact, _phone in results]


def test_rank_puts_prefix_matches_first():
    # "Anna Berg" starts with "an" and "Jonas Andersen" has a word starting with it;
    # "Bo Hansen" and "Hanna Lund" only contain it, so they come after
    assert names(rank(PEOPLE, "an")) == ["Anna Berg", "Jonas Andersen", "Bo Hansen", "Hanna Lund"]


def test_rank_matches_email():
    assert names(rank(PEOPLE, "firma")) == ["Bo Hansen"]
    assert names(rank(PEOPLE, "HL@")) == ["Hanna Lund"]


def test_rank_matches_phone_digits_and_flags_it():
    assert rank(PEOPLE, "2012 34") == [(PEOPLE[0], True)]  # "No Email" also matches but can't be mailed
    assert rank(PEOPLE, "1") == []  # A single digit is too vague for phone matching


def test_rank_skips_contacts_without_email_and_excluded_addresses():
    assert "No Email" not in names(rank(PEOPLE, ""))
    assert names(rank(PEOPLE, "an", exclude=["ANNA@test.dk"])) == ["Jonas Andersen", "Bo Hansen", "Hanna Lund"]


def test_rank_empty_query_lists_everyone_alphabetically_and_is_limited():
    assert names(rank(PEOPLE, "")) == ["Anna Berg", "Bo Hansen", "Hanna Lund", "Jonas Andersen"]
    many = [c(i, f"Person {i:02}", f"p{i}@test.dk") for i in range(20)]
    assert len(rank(many, "person")) == 8


# --- Recipient fields --------------------------------------------------------------
def test_current_token():
    assert current_token("an", 2) == "an"
    assert current_token("a@test.dk, bo", 13) == "bo"
    assert current_token('"Berg, Anna" <a@test.dk>, jo', 29) == "jo"
    assert current_token('"Berg, An', 9) == '"Berg, An'  # The comma inside quotes doesn't split


def test_replace_current_token():
    assert replace_current_token("an", 2, "Anna Berg <anna@test.dk>") == ("Anna Berg <anna@test.dk>, ", 26)
    text, cursor = replace_current_token("a@test.dk, jo", 13, "Jonas <jonas@test.dk>")
    assert text == "a@test.dk, Jonas <jonas@test.dk>, " and cursor == len(text)
    # Replacing a token in the middle keeps what comes after it
    text, cursor = replace_current_token("an, bo@test.dk", 2, "Anna <a@test.dk>")
    assert text == "Anna <a@test.dk>, bo@test.dk" and text[:cursor] == "Anna <a@test.dk>, "


def test_other_addresses():
    assert other_addresses('"Berg, Anna" <a@test.dk>, bo@test.dk, jo', 40) == ["a@test.dk", "bo@test.dk"]


def test_other_addresses_with_semicolons_and_cursor_in_the_middle():
    text = "a@test.dk; jo, c@test.dk"
    assert other_addresses(text, 13) == ["a@test.dk", "c@test.dk"]
