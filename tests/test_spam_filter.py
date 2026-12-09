"""Spam filter: block/allow lists, filter order, the AI model (fake and real) and the sync hook."""

from email.message import EmailMessage

import pytest

from SQL import database
from mailFunctions import inbox, spam_filter
from mailFunctions.spam_filter import LocalSpamModel, classify, looks_english, match_sender, server_flagged_spam
from models import account
from models.email import Email
from models.mailbox import Mailbox

ENGLISH_BODY = "Hi, please send me the report from the meeting. It is on your desk and we need it today."


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


class FakeModel:
    def __init__(self, p=0.0, fail=None, available=True):
        self.p, self.fail, self._available, self.calls = p, fail, available, []
        self.load_error = ""

    def available(self):
        return self._available

    def predict(self, subject, body):
        self.calls.append((subject, body))
        if self.fail:
            raise self.fail
        return self.p


def mail(sender="Spammer <bad@spam.com>", subject="Hello", body=ENGLISH_BODY, headers=None):
    return {"from": sender, "subject": subject, "body": body, "body_html": "", "spam_headers": headers or {}}


# --- Matching ------------------------------------------------------------------
def test_match_sender_address_domain_and_case():
    assert match_sender("Anna <Anna@Example.COM>", ["anna@example.com"])
    assert match_sender("anna@example.com", ["@EXAMPLE.com"])
    assert not match_sender("anna@example.com", ["@ample.com"])          # Not a suffix match
    assert not match_sender("anna@sub.example.com", ["@example.com"])    # Only that exact domain
    assert not match_sender("bob@example.com", ["anna@example.com"])
    assert not match_sender("", ["@example.com"])


def test_normalize_spam_pattern():
    assert database.normalize_spam_pattern(" Anna <Anna@X.com> ") == "anna@x.com"
    assert database.normalize_spam_pattern("X.com") == "@x.com"
    assert database.normalize_spam_pattern("@x.com") == "@x.com"
    for bad in ("", "hello", "a b@x.com", "@nodot"):
        with pytest.raises(ValueError):
            database.normalize_spam_pattern(bad)


def test_server_flag_headers():
    assert server_flagged_spam({"X-Spam-Flag": "YES"})
    assert server_flagged_spam({"X-Spam-Status": "Yes, score=9.1 required=5.0"})
    assert not server_flagged_spam({"X-Spam-Status": "No, score=0.1"})
    assert not server_flagged_spam({})


def test_looks_english():
    assert looks_english(ENGLISH_BODY)
    assert not looks_english("Hej! Skal vi spise aftensmad sammen på fredag? Mor laver lasagne.")
    assert not looks_english("Husk at afleveringen er fredag kl. 23:59. Det er vigtigt at alle afleverer til tiden.")
    # "to" is also Danish (two): Danish words must outnumber it
    assert not looks_english("Vi ses om to timer ved biblioteket. Jeg har to bøger med til dig.")
    assert looks_english("Hi Anna, can you send me the notes? Thanks, Mads")
    assert not looks_english("")


# --- Rules in the database -----------------------------------------------------------
def test_add_rule_moves_it_between_lists_and_remove():
    database.add_spam_rule("bad@spam.com", "block")
    database.add_spam_rule("BAD@spam.com", "allow")
    rules = database.get_spam_rules()
    assert [(r["pattern"], r["list"]) for r in rules] == [("bad@spam.com", "allow")]
    database.remove_spam_rule(rules[0]["id"])
    assert database.get_spam_rules() == []
    with pytest.raises(ValueError):
        database.add_spam_rule("x@y.com", "maybe")


def _saved(message_id, folder="Inbox", sender="bad@spam.com"):
    database.save_email({"message_id": message_id, "from": sender, "subject": message_id, "folder": folder,
                         "server_folder": "INBOX"})
    return next(m for m in database.get_saved_emails() if m["message_id"] == message_id)


def test_move_sender_mail_sweeps_existing_mail_and_stays_local():
    _saved("m1")
    _saved("m2", sender="Friend <friend@ok.com>")
    _saved("m3", sender="Other <x@spam.com>")
    assert database.move_sender_mail("@spam.com", "Inbox", "Spam", "Blocked sender") == 2
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert rows["m1"]["folder"] == rows["m3"]["folder"] == "Spam"
    assert rows["m1"]["spam_reason"] == "Blocked sender"
    assert rows["m1"]["server_folder"] == "INBOX"          # Local only: the server copy stays in INBOX
    assert rows["m2"]["folder"] == "Inbox"
    assert database.get_pending_actions() == []           # Nothing to do on the server


def test_leaving_spam_clears_the_reason_and_spam_to_trash_still_trashes_on_server():
    database.save_email({"message_id": "s1", "from": "bad@spam.com", "folder": "Spam", "server_folder": "INBOX",
                         "spam_reason": "AI: 99% spam"})
    row = _saved("s1")
    database.move_email(row["id"], "Trash")
    after = next(m for m in database.get_saved_emails() if m["message_id"] == "s1")
    assert after["spam_reason"] == ""
    assert [(a["kind"], a["source"]) for a in database.get_pending_actions()] == [("trash", "INBOX")]


def test_sign_out_removes_spam_rules(monkeypatch):
    database.add_spam_rule("bad@spam.com", "block")
    account.sign_out()
    assert database.get_spam_rules() == []


# --- Filter order ------------------------------------------------------------------
def test_block_list():
    database.add_spam_rule("@spam.com", "block")
    assert classify(mail(), model=FakeModel(0.0)) == (True, "Blocked sender")


def test_allow_beats_block_and_ai():
    database.add_spam_rule("@spam.com", "block")
    database.add_spam_rule("bad@spam.com", "allow")
    model = FakeModel(0.99)
    assert classify(mail(), model=model, use_ai=True) == (False, "")
    assert model.calls == []


def test_contact_beats_block_list():
    database.add_spam_rule("@spam.com", "block")
    database.create_contact("Bad but known", "bad@spam.com")
    assert classify(mail(), model=FakeModel(0.99)) == (False, "")


def test_server_flag():
    assert classify(mail(headers={"X-Spam-Flag": "YES"}), use_ai=False) == (True, "Flagged by your mail server")


def test_ai_threshold_and_reason():
    assert classify(mail(), model=FakeModel(0.93), use_ai=True, threshold=0.8) == (True, "AI: 93% spam")
    assert classify(mail(), model=FakeModel(0.5), use_ai=True, threshold=0.8) == (False, "")


def test_ai_setting_off_skips_the_model():
    database.set_setting(spam_filter.AI_ENABLED_KEY, "0")
    model = FakeModel(0.99)
    assert classify(mail(), model=model) == (False, "")
    assert model.calls == []


def test_threshold_setting_is_used_and_clamped():
    database.set_setting(spam_filter.AI_THRESHOLD_KEY, "0.95")
    assert classify(mail(), model=FakeModel(0.9)) == (False, "")
    database.set_setting(spam_filter.AI_THRESHOLD_KEY, "0.1")  # Clamped up to 0.5
    assert spam_filter.ai_threshold() == 0.5
    database.set_setting(spam_filter.AI_THRESHOLD_KEY, "nonsense")
    assert spam_filter.ai_threshold() == spam_filter.DEFAULT_THRESHOLD


def test_ai_errors_and_missing_model_keep_mail_in_inbox():
    broken = FakeModel(fail=RuntimeError("boom"))
    assert classify(mail(), model=broken, use_ai=True) == (False, "")
    assert broken.load_error == "boom"
    assert classify(mail(), model=FakeModel(0.99, available=False), use_ai=True) == (False, "")


def test_ai_skips_danish_mail():
    model = FakeModel(0.99)
    dansk = mail(subject="Aftensmad på fredag?", body="Hej! Skal vi spise aftensmad sammen på fredag? Mor laver lasagne.")
    assert classify(dansk, model=model, use_ai=True) == (False, "")
    assert model.calls == []


def test_ai_uses_html_when_there_is_no_plain_body():
    model = FakeModel(0.99)
    m = mail(body="")
    m["body_html"] = f"<p>{ENGLISH_BODY}</p>"
    assert classify(m, model=model, use_ai=True, threshold=0.8)[0]
    assert "<p>" not in model.calls[0][1]


# --- Mailbox ---------------------------------------------------------------------
def _email(id, folder, read=False):
    return Email(id=id, folder=folder, sender="a@b.com", recipient="", cc="", bcc="", subject="", date="",
                 body="", body_html="", read=read, sent=False)


def test_spam_badge_and_menu_action():
    box = Mailbox()
    box.set_emails([_email(1, "Spam"), _email(2, "Spam", read=True), _email(3, "Inbox"), _email(4, "Outbox")])
    assert box.counts()["Spam"] == 1
    assert box.spam_action(box.emails[0]) == "not_spam"
    assert box.spam_action(box.emails[2]) == "spam"
    assert box.spam_action(box.emails[3]) is None
    assert box.spam_action(_email(5, "Trash")) is None


# --- Sync hook ------------------------------------------------------------------------
class FakeSyncClient:
    """Just enough of IMAPClient for inbox._sync_folder: one folder of raw messages."""

    def __init__(self, messages):
        self.messages = {uid: raw for uid, raw in enumerate(messages, start=1)}

    def select_folder(self, name, readonly=False):
        assert readonly

    def search(self, criteria):
        return list(self.messages)

    def fetch(self, uids, items):
        if items == [inbox.HEADER_FETCH]:
            out = {}
            for uid in uids:
                mid = next(line for line in self.messages[uid].split(b"\n") if line.startswith(b"Message-ID"))
                out[uid] = {b"BODY[HEADER.FIELDS (MESSAGE-ID)]": mid + b"\r\n\r\n"}
            return out
        return {uid: {b"RFC822": self.messages[uid]} for uid in uids}


def _raw(message_id, sender, subject, body, **headers):
    msg = EmailMessage()
    msg["Message-ID"] = f"<{message_id}>"
    msg["From"] = sender
    msg["To"] = "me@test.dk"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 08 Dec 2026 10:00:00 +0100"
    for name, value in headers.items():
        msg[name.replace("_", "-")] = value
    msg.set_content(body)
    return msg.as_bytes()


def test_sync_puts_spam_in_spam_folder_but_keeps_server_folder(monkeypatch):
    monkeypatch.setattr(spam_filter, "_shared_model", FakeModel(0.0))
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([
        _raw("a@x", "Bad <bad@spam.com>", "Buy now", ENGLISH_BODY),
        _raw("b@x", "Friend <friend@ok.com>", "Hi", ENGLISH_BODY),
        _raw("c@x", "Someone <s@else.com>", "Offer", ENGLISH_BODY, X_Spam_Flag="YES"),
    ])
    assert inbox._sync_folder(client, "INBOX", "Inbox", 0, "INBOX") == 3
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert (rows["a@x"]["folder"], rows["a@x"]["spam_reason"]) == ("Spam", "Blocked sender")
    assert rows["a@x"]["server_folder"] == "INBOX"
    assert rows["b@x"]["folder"] == "Inbox"
    assert (rows["c@x"]["folder"], rows["c@x"]["spam_reason"]) == ("Spam", "Flagged by your mail server")


def test_sync_never_filters_sent_mail(monkeypatch):
    monkeypatch.setattr(spam_filter, "_shared_model", FakeModel(0.99))
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([_raw("a@x", "bad@spam.com", "Buy now", ENGLISH_BODY)])
    inbox._sync_folder(client, "Sent", "Outbox", 1, "SENT")
    assert database.get_saved_emails()[0]["folder"] == "Outbox"


# --- The real model (only when it has been exported) --------------------------------------
@pytest.mark.skipif(not LocalSpamModel().available(), reason="Run scripts/export_spam_model.py first")
def test_real_model_separates_obvious_spam_from_normal_mail():
    model = LocalSpamModel()
    spam = model.predict("You have WON $1,000,000!!!",
                         "Congratulations! Click here now to claim your prize. Send your bank details today.")
    ham = model.predict("Group project meeting",
                        "Hi, can we meet on Thursday at 14:00 in the library to finish the report?")
    assert spam > 0.8
    assert ham < 0.5


# --- The server's spam folder: every mail is judged by our own filter --------------------
def test_junk_folder_mail_is_sorted_by_our_filter(monkeypatch):
    monkeypatch.setattr(spam_filter, "_shared_model", FakeModel(0.1))
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([
        _raw("ok@x", "Friend <friend@ok.com>", "Hi", ENGLISH_BODY),   # Gmail said spam, we don't agree
        _raw("bad@x", "Bad <bad@spam.com>", "Buy now", ENGLISH_BODY),
    ])
    assert inbox._sync_folder(client, "[Gmail]/Spam", "Inbox", 0, "JUNK") == 2
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert (rows["ok@x"]["folder"], rows["ok@x"]["server_folder"]) == ("Inbox", "JUNK")
    assert (rows["bad@x"]["folder"], rows["bad@x"]["server_folder"]) == ("Spam", "JUNK")
    assert rows["bad@x"]["spam_reason"] == "Blocked sender"


def test_junk_folder_mail_goes_to_the_ai_too(monkeypatch):
    monkeypatch.setattr(spam_filter, "_shared_model", FakeModel(0.95))
    client = FakeSyncClient([_raw("ai@x", "Someone <s@else.com>", "Offer", ENGLISH_BODY)])
    inbox._sync_folder(client, "[Gmail]/Spam", "Inbox", 0, "JUNK")
    row = database.get_saved_emails()[0]
    assert (row["folder"], row["spam_reason"]) == ("Spam", "AI: 95% spam")


class FakeServer:
    """For check_for_new_email: records which folders were synced."""

    def __init__(self, junk):
        self.junk, self.synced = junk, []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, *_args):
        pass

    def find_special_folder(self, flag):
        return {b"\\Sent": "[Gmail]/Sent Mail", b"\\Junk": self.junk}.get(flag)


@pytest.mark.parametrize("junk", ["[Gmail]/Spam", None])
def test_check_for_new_email_syncs_the_spam_folder_when_there_is_one(monkeypatch, junk):
    database.save_credentials("me@test.dk", "pw", "imap.test.dk", "smtp.test.dk", 465)
    server = FakeServer(junk)
    monkeypatch.setattr(inbox, "IMAPClient", lambda *_a, **_k: server)
    monkeypatch.setattr(inbox, "_sync_folder",
                        lambda _c, folder, db_folder, sent, role, *_rest: server.synced.append((folder, db_folder, role)) or 0)
    inbox.check_for_new_email()
    expected = [("INBOX", "Inbox", "INBOX"), ("[Gmail]/Sent Mail", "Outbox", "SENT")]
    if junk:
        expected.append(("[Gmail]/Spam", "Inbox", "JUNK"))
    assert server.synced == expected
