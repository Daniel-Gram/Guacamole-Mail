"""Spam filter: block/allow lists, known correspondents, the word list, re-check and the sync hook."""

from email.message import EmailMessage

import pytest

from SQL import database
from mailFunctions import inbox, spam_filter, spam_words
from mailFunctions.spam_filter import classify, match_sender
from models import account
from models.email import Email
from models.mailbox import Mailbox

NORMAL_BODY = "Hi, please send me the report from the meeting. It is on your desk and we need it today."
SPAM_BODY = "Hey get free unlimited money here"                                   # The user's own test mail
DANISH_SPAM = "Hej få uendelig mange penge hvis du klikker på det her link makker"  # Ditto, in Danish


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test_mails.db"))
    database.init_db()


def mail(sender="Stranger <someone@else.com>", subject="Hello", body=NORMAL_BODY, in_reply_to=""):
    return {"from": sender, "subject": subject, "body": body, "body_html": "", "in_reply_to": in_reply_to}


def _sent(message_id, to, cc=""):
    """A mail we sent, as the Sent-folder sync stores it."""
    database.save_email({"message_id": message_id, "from": "me@test.dk", "to": to, "cc": cc, "subject": "x",
                         "folder": "Outbox", "email_sent": 1, "server_folder": "SENT"})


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


def _saved(message_id, folder="Inbox", sender="bad@spam.com", **fields):
    database.save_email({"message_id": message_id, "from": sender, "subject": message_id, "folder": folder,
                         "server_folder": "INBOX", **fields})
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
    row = _saved("s1", folder="Spam", spam_reason="Spam words: free money")
    database.move_email(row["id"], "Trash")
    after = next(m for m in database.get_saved_emails() if m["message_id"] == "s1")
    assert after["spam_reason"] == ""
    assert [(a["kind"], a["source"]) for a in database.get_pending_actions()] == [("trash", "INBOX")]


def test_sign_out_removes_spam_rules(monkeypatch):
    database.add_spam_rule("bad@spam.com", "block")
    account.sign_out()
    assert database.get_spam_rules() == []


# --- Known correspondents ------------------------------------------------------------
def test_known_correspondents_come_from_sent_mail_and_match_exactly():
    _sent("s1", "Anna <anna@x.dk>, bo@x.dk", cc="carl@x.dk")
    _sent("s2", "dan@x.dk", cc="lukas=")  # A malformed field must not hide the others
    _saved("in1", sender="eve@x.dk", to="me@test.dk")  # Received mail doesn't count
    assert database.known_correspondents() == {"anna@x.dk", "bo@x.dk", "carl@x.dk", "dan@x.dk"}
    assert classify(mail("Anna <ANNA@x.dk>", body=SPAM_BODY)) == (False, "")
    assert classify(mail("hanna@x.dk", body=SPAM_BODY))[0]  # Exact address, not a substring


def test_block_list_has_highest_priority_over_correspondents_contacts_and_own_address():
    database.save_credentials("me@test.dk", "pw", "imap", "smtp", 465)
    _sent("our-id@test", "friend@x.dk")
    database.create_contact("Known", "known@x.dk")
    database.add_spam_rule("friend@x.dk", "block")
    database.add_spam_rule("known@x.dk", "block")
    database.add_spam_rule("me@test.dk", "block")
    assert classify(mail("friend@x.dk", body=NORMAL_BODY, in_reply_to="<our-id@test>")) == (True, "Blocked sender")
    assert classify(mail("known@x.dk", body=NORMAL_BODY)) == (True, "Blocked sender")
    assert classify(mail("Me <me@test.dk>", body=NORMAL_BODY)) == (True, "Blocked sender")


def test_reply_to_our_mail_and_own_address_are_trusted():
    _sent("our-id@test", "someone@x.dk")
    assert classify(mail("new@y.dk", body=SPAM_BODY, in_reply_to="<our-id@test>")) == (False, "")
    assert classify(mail("new@y.dk", body=SPAM_BODY, in_reply_to="other-id@test"))[0]
    database.save_credentials("me@test.dk", "pw", "imap", "smtp", 465)
    assert classify(mail("Me <me@test.dk>", body=SPAM_BODY)) == (False, "")


# --- Filter order ------------------------------------------------------------------
def test_block_list():
    database.add_spam_rule("@spam.com", "block")
    assert classify(mail("bad@spam.com")) == (True, "Blocked sender")


def test_block_list_beats_allow_list_and_contacts_while_allow_beats_words():
    database.add_spam_rule("@spam.com", "block")
    database.add_spam_rule("bad@spam.com", "allow")
    assert classify(mail("bad@spam.com", body=SPAM_BODY)) == (True, "Blocked sender")
    database.create_contact("Known", "known@spam.com")
    assert classify(mail("known@spam.com", body=SPAM_BODY)) == (True, "Blocked sender")
    # Non-blocked allow-listed senders and contacts still beat the word filter
    database.add_spam_rule("vip@ok.com", "allow")
    database.create_contact("Friend", "friend@ok.com")
    assert classify(mail("vip@ok.com", body=SPAM_BODY)) == (False, "")
    assert classify(mail("friend@ok.com", body=SPAM_BODY)) == (False, "")


def test_server_spam_headers_are_ignored():
    m = mail()
    m["spam_headers"] = {"X-Spam-Flag": "YES"}  # The provider's verdict doesn't count any more
    assert classify(m) == (False, "")


# --- Word list ---------------------------------------------------------------------
def test_users_test_mails_are_spam_in_both_languages():
    is_spam, reason = classify(mail(body=SPAM_BODY))
    assert is_spam and reason == "Spam words: free money, unlimited money"
    is_spam, reason = classify(mail(subject="Penge", body=DANISH_SPAM))
    assert is_spam and "uendelig mange penge" in reason and "klik her" in reason


@pytest.mark.parametrize("subject, body", [
    ("Security alert", "Your password was changed. If you didn't change it, you should recover your account. "
                       "You can also see security activity at https://myaccount.google.com/notifications"),
    ("Jaxstyle is live!", "Jaxstyle is streaming now. Click here to watch. Unsubscribe from these emails."),
    ("Middag på fredag?", "Hej! Skal vi spise aftensmad sammen på fredag? Mor laver lasagne."),
    ("Innlevering", "Husk at afleveringen er fredag kl. 23:59. Brug det her link til at aflevere: https://x.dk"),
    ("Free tickets", "Hi, I got two free tickets for Friday, do you want one?"),
])
def test_normal_mail_is_not_spam(subject, body):
    assert classify(mail(subject=subject, body=body)) == (False, "")


def test_score_counts_each_rule_once_and_handles_danish_letters():
    points, labels = spam_words.score("", "toldgebyr toldgebyr TOLDGEBYR")
    assert (points, labels) == (4, ["toldgebyr"])
    assert spam_words.score("", "Din pakke fra GLS afventer betaling af toldgebyr")[0] >= 7
    assert spam_words.score("", "freedom")[0] == 0  # Whole words only


def test_structure_rules():
    assert "subject in CAPITALS" in spam_words.score("YOU WON A PRIZE TODAY", "")[1]
    assert "subject in CAPITALS" not in spam_words.score("OK", "")[1]          # Too short to count
    assert "!!!" in spam_words.score("Wow!!!", "")[1]
    assert "large money amount" in spam_words.score("", "You get $1,000,000")[1]
    assert "large money amount" in spam_words.score("", "Du får 1.000.000 kr")[1]
    assert "shortened link" in spam_words.score("", "see https://bit.ly/abc")[1]


def test_every_rule_compiles_and_scores_points():
    for rule in spam_words.ENGLISH + spam_words.DANISH:
        assert rule.points > 0 and rule.label


def test_html_only_mail_is_scored_without_tags():
    m = mail(body="")
    m["body_html"] = f"<p>{SPAM_BODY}</p>"
    assert classify(m)[0]


def test_threshold_and_off_switch():
    database.set_setting(spam_filter.WORD_FILTER_THRESHOLD_KEY, "6")
    assert classify(mail(body=SPAM_BODY)) == (False, "")    # 5 points < 6
    database.set_setting(spam_filter.WORD_FILTER_THRESHOLD_KEY, "1")
    assert spam_filter.word_filter_threshold() == spam_filter.MIN_THRESHOLD
    database.set_setting(spam_filter.WORD_FILTER_THRESHOLD_KEY, "nonsense")
    assert spam_filter.word_filter_threshold() == spam_filter.DEFAULT_THRESHOLD
    database.set_setting(spam_filter.WORD_FILTER_ENABLED_KEY, "0")
    assert classify(mail(body=SPAM_BODY)) == (False, "")
    database.add_spam_rule("@else.com", "block")
    assert classify(mail(body=SPAM_BODY)) == (True, "Blocked sender")  # The lists still work


# --- Re-check ------------------------------------------------------------------------
def test_filtered_mail_skips_mail_the_user_moved():
    wrong = _saved("old-ai", folder="Spam", sender="no-reply@accounts.google.com", spam_reason="AI: 100% spam")
    rescued = _saved("rescued", folder="Spam", sender="x@y.dk", spam_reason="Spam words: free money")
    database.move_email(rescued["id"], "Inbox")        # "Not spam" by hand
    by_hand = _saved("by-hand", folder="Inbox", sender="z@y.dk")
    database.move_email(by_hand["id"], "Spam")          # "Mark as spam" by hand
    _saved("plain", folder="Inbox", sender="w@y.dk")
    ids = {m["message_id"] for m in database.get_filtered_mail()}
    assert ids == {"old-ai", "plain"}
    database.refile_email(wrong["id"], "Inbox")
    after = next(m for m in database.get_saved_emails() if m["message_id"] == "old-ai")
    assert (after["folder"], after["spam_reason"], after["user_sorted"]) == ("Inbox", "", 0)
    with pytest.raises(ValueError):
        database.refile_email(wrong["id"], "Trash")


def test_upgrade_marks_old_hand_sorted_spam_as_user_sorted(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    monkeypatch.setattr(database, "DB_PATH", str(path))
    with sqlite3.connect(path) as conn:  # A database from before user_sorted existed
        conn.execute("CREATE TABLE emails (id INTEGER PRIMARY KEY, message_id TEXT UNIQUE, folder TEXT, "
                     "spam_reason TEXT DEFAULT '')")
        conn.execute("INSERT INTO emails (message_id, folder, spam_reason) VALUES ('hand', 'Spam', ''), "
                     "('filter', 'Spam', 'Blocked sender'), ('in', 'Inbox', '')")
    database.init_db()
    with sqlite3.connect(path) as conn:
        rows = dict(conn.execute("SELECT message_id, user_sorted FROM emails"))
    assert rows == {"hand": 1, "filter": 0, "in": 0}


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


def test_sync_puts_spam_in_spam_folder_but_keeps_server_folder():
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([
        _raw("a@x", "Bad <bad@spam.com>", "Buy now", NORMAL_BODY),
        _raw("b@x", "Friend <friend@ok.com>", "Hi", NORMAL_BODY),
        _raw("c@x", "Someone <s@else.com>", "Offer", NORMAL_BODY, X_Spam_Flag="YES"),
        _raw("d@x", "Someone <s@else.com>", "Money", SPAM_BODY),
        _raw("e@x", "Someone <s@else.com>", "Re: hi", SPAM_BODY, In_Reply_To="<our@test>"),
    ])
    _sent("our@test", "s@other.dk")
    assert inbox._sync_folder(client, "INBOX", "Inbox", 0, "INBOX") == 5
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert (rows["a@x"]["folder"], rows["a@x"]["spam_reason"]) == ("Spam", "Blocked sender")
    assert rows["a@x"]["server_folder"] == "INBOX"
    assert rows["b@x"]["folder"] == "Inbox"
    assert rows["c@x"]["folder"] == "Inbox"   # The server's X-Spam-Flag is ignored
    assert (rows["d@x"]["folder"], rows["d@x"]["spam_reason"]) == ("Spam", "Spam words: free money, unlimited money")
    assert (rows["e@x"]["folder"], rows["e@x"]["in_reply_to"]) == ("Inbox", "our@test")  # Replies to us are trusted


def test_sync_never_filters_sent_mail():
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([_raw("a@x", "bad@spam.com", "Buy now", SPAM_BODY)])
    inbox._sync_folder(client, "Sent", "Outbox", 1, "SENT")
    assert database.get_saved_emails()[0]["folder"] == "Outbox"


# --- The server's spam folder: every mail is judged by our own filter --------------------
def test_junk_folder_mail_is_sorted_by_our_filter():
    database.add_spam_rule("@spam.com", "block")
    client = FakeSyncClient([
        _raw("ok@x", "Friend <friend@ok.com>", "Hi", NORMAL_BODY),   # Gmail said spam, we don't agree
        _raw("bad@x", "Bad <bad@spam.com>", "Buy now", NORMAL_BODY),
        _raw("words@x", "Someone <s@else.com>", "Penge", DANISH_SPAM),
    ])
    assert inbox._sync_folder(client, "[Gmail]/Spam", "Inbox", 0, "JUNK") == 3
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert (rows["ok@x"]["folder"], rows["ok@x"]["server_folder"]) == ("Inbox", "JUNK")
    assert (rows["bad@x"]["folder"], rows["bad@x"]["server_folder"]) == ("Spam", "JUNK")
    assert rows["bad@x"]["spam_reason"] == "Blocked sender"
    assert rows["words@x"]["folder"] == "Spam"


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


def test_classify_with_preloaded_context_matches_single_call():
    from mailFunctions.spam_filter import load_context

    database.save_credentials("me@test.dk", "pw", "imap.test.dk", "smtp.test.dk", 465)
    database.add_spam_rule("vip@allowed.dk", "allow")
    database.add_spam_rule("@blocked.com", "block")
    database.create_contact("Alice", "alice@friend.dk")
    _sent("sent-1@test", "partner@work.dk")

    ctx = load_context()
    samples = [
        mail("VIP <vip@allowed.dk>", body=SPAM_BODY),
        mail("Alice <alice@friend.dk>", body=SPAM_BODY),
        mail("Partner <partner@work.dk>", body=SPAM_BODY),
        mail("Me <me@test.dk>", body=SPAM_BODY),
        mail("Replier <new@y.dk>", body=SPAM_BODY, in_reply_to="<sent-1@test>"),
        mail("Bad <x@blocked.com>", body=NORMAL_BODY),
        mail("Spammer <s@unknown.com>", body=SPAM_BODY),
        mail("Normal <n@unknown.com>", body=NORMAL_BODY),
    ]
    for sample in samples:
        assert classify(sample, ctx) == classify(sample)


def test_refile_emails_batch_updates_many_in_one_transaction():
    m1 = _saved("b1", folder="Inbox", sender="a@x.dk")
    m2 = _saved("b2", folder="Spam", sender="b@x.dk", spam_reason="Blocked sender")
    database.refile_emails_batch([
        (m1["id"], "Spam", "Blocked sender"),
        (m2["id"], "Inbox", ""),
    ])
    rows = {m["message_id"]: m for m in database.get_saved_emails()}
    assert (rows["b1"]["folder"], rows["b1"]["spam_reason"]) == ("Spam", "Blocked sender")
    assert (rows["b2"]["folder"], rows["b2"]["spam_reason"]) == ("Inbox", "")
