from imapclient import IMAPClient
from imapclient.imapclient import JUNK, SENT
import email
import mimetypes
import re
from email.policy import default
import ssl
import truststore
from SQL.database import save_email, get_credentials, known_message_ids, mark_on_server
from email.utils import parsedate_to_datetime
from models.attachment import safe_filename
from mailFunctions.spam_filter import classify


def _ssl_context():
  # Default context: verifies the certificate and hostname.
  return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def verify_login(user, password, host_imap):
  """Tests the login against the IMAP server. Raises an exception if it fails."""
  with IMAPClient(host_imap, ssl=True, ssl_context=_ssl_context(), timeout=10) as client:
    client.login(user, password)
  return True


def _attachments(msg, body_parts, body_html):
  """
  The files attached to a message: every leaf part except the body we show.
  Walks the whole tree, since inline images usually sit deep inside (mixed > alternative > related).
  Images the HTML shows through "cid:" are marked inline, so they are drawn inside the mail
  instead of being listed as files.
  """
  html_lower = (body_html or "").lower()
  result = []
  for part in msg.walk():
    if part.is_multipart() or any(part is body for body in body_parts):
      continue
    filename = part.get_filename()
    content_type = part.get_content_type()
    if not filename and content_type in ("text/plain", "text/html") and part.get_content_disposition() != "attachment":
      continue  # Another version of the body text, not a file
    data = part.get_payload(decode=True) or b""
    content_id = str(part.get("Content-ID", "")).strip().strip("<>")
    if not filename:
      ext = mimetypes.guess_extension(content_type) or ""
      filename = f"attachment-{len(result) + 1}{ext}"
    inline = bool(content_id) and f"cid:{content_id.lower()}" in html_lower
    result.append({
        "filename": safe_filename(str(filename)),  # Never trust a name from the sender
        "content_type": content_type,
        "content_id": content_id,
        "inline": inline,
        "data": data,
    })
  return result


def _parse_message(raw_bytes, msg_id, db_folder, email_sent):
  """Turns a raw RFC822 message into the dict that save_email() expects."""
  msg = email.message_from_bytes(raw_bytes, policy=default)

  body = ""
  body_html = ""

  # Get plain text and HTML separately; we store both
  plain_part = msg.get_body(preferencelist=("plain",))
  html_part = msg.get_body(preferencelist=("html",))

  if plain_part:
    body = plain_part.get_content()
  if html_part:
    body_html = html_part.get_content()

  # Fallback: if there is only HTML, make a simple plain-text version
  if not body and body_html:
    body = re.sub(r"<[^>]+>", "", body_html).strip()

  raw_date = str(msg.get("Date", ""))
  try:
    date_for_db = parsedate_to_datetime(raw_date).strftime("%Y-%m-%d %H:%M:%S")
  except Exception:
    date_for_db = raw_date

  return {
      "message_id": str(msg.get("Message-ID", str(msg_id))).strip().strip("<>"),
      "from": str(msg.get("From", "Unknown sender")),
      "to": str(msg.get("To", "")),
      "cc": str(msg.get("Cc", "")),
      "bcc": str(msg.get("Bcc", "")),
      "subject": str(msg.get("Subject", "(no subject)")),
      "date": date_for_db,
      "body": body,
      "body_html": body_html,
      "folder": db_folder,
      "email_sent": email_sent,
      "attachments": _attachments(msg, (plain_part, html_part), body_html),
      # The provider's own spam verdict, used by the spam filter
      "spam_headers": {name: str(msg.get(name, "")) for name in ("X-Spam-Flag", "X-Spam-Status")},
  }


HEADER_FETCH = "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]"
DOWNLOAD_BATCH = 10  # Full messages fetched per request, so big attachments don't pile up in memory


def _message_id_from_header(fetched, uid):
  """The Message-ID from a header-only fetch; falls back to the UID like _parse_message does."""
  for key, value in fetched.items():
    if isinstance(key, bytes) and key.startswith(b"BODY[") and isinstance(value, bytes):
      header = email.message_from_bytes(value, policy=default)
      return str(header.get("Message-ID", str(uid))).strip().strip("<>")
  return str(uid)


def _never_stop():
  return False


def _sync_folder(client, imap_folder, db_folder, email_sent, role, should_stop=_never_stop):
  """
  Fetches the 50 newest mails of an IMAP folder into a local DB folder. Returns how many were new.
  role ('INBOX' or 'SENT') is stored as server_folder, so a delete can find the mail on the server.
  should_stop is checked between mails; each mail is saved on its own, so stopping early is safe.
  """
  client.select_folder(imap_folder, readonly=True)

  msg_ids = client.search(["ALL"])
  if not msg_ids:
    return 0
  recent_ids = msg_ids[-50:]

  # Step 1: only the Message-ID headers (a few bytes each). PEEK so nothing is marked as read.
  headers = client.fetch(recent_ids, [HEADER_FETCH])
  message_ids = {uid: _message_id_from_header(headers.get(uid, {}), uid) for uid in recent_ids}
  known = known_message_ids(message_ids.values())
  if should_stop():
    return 0

  # Step 2: download the full message (with attachments) only for mail we don't have yet
  new_uids = []
  for uid in recent_ids:
    if message_ids[uid] in known:
      # Already stored, e.g. a mail we sent ourselves: link it to its copy on the server
      mark_on_server(message_ids[uid], role)
    else:
      new_uids.append(uid)

  new_saved = 0
  for start in range(0, len(new_uids), DOWNLOAD_BATCH):
    if should_stop():
      break
    batch = new_uids[start:start + DOWNLOAD_BATCH]
    response = client.fetch(batch, ["RFC822"])
    for uid in batch:
      if should_stop():
        return new_saved
      if uid not in response:
        continue  # Deleted on the server in the meantime
      parsed_mail = _parse_message(response[uid][b"RFC822"], uid, db_folder, email_sent)
      parsed_mail["server_folder"] = role
      if role in ("INBOX", "JUNK"):
        # New incoming mail goes through our spam filter, also mail the server put in its own spam
        # folder (we decide ourselves). Only the local folder changes: the server copy stays where it
        # is (server_folder), so Trash/delete still work on it.
        try:
          is_spam, reason = classify(parsed_mail)
        except Exception as exc:
          print(f"Spam filter failed, keeping the mail in Inbox: {exc}")
          is_spam, reason = False, ""
        if is_spam:
          parsed_mail["folder"] = "Spam"
          parsed_mail["spam_reason"] = reason
      if save_email(parsed_mail):
        new_saved += 1
      else:
        mark_on_server(parsed_mail["message_id"], role)

  return new_saved


def check_for_new_email(should_stop=_never_stop):
  """Syncs INBOX, Sent and the server's spam folder. Returns False if should_stop() cut it short."""
  if should_stop():
    return False
  creds = get_credentials()
  if not creds:
    return True

  with IMAPClient(creds["host_imap"], ssl=True, ssl_context=_ssl_context(), use_uid=True, timeout=30) as client:
    client.login(creds["mail_user"], creds["password"])

    new_inbox = _sync_folder(client, "INBOX", "Inbox", 0, "INBOX", should_stop)
    if should_stop():
      return False

    # The Sent folder has different names per provider ("Sent", "[Gmail]/Sent Mail", ...)
    new_sent = 0
    sent_folder = client.find_special_folder(SENT)
    if sent_folder:
      # Stored as "Outbox" (shown as "Sent") with email_sent=1 so it is never re-sent.
      new_sent = _sync_folder(client, sent_folder, "Outbox", 1, "SENT", should_stop)
    if should_stop():
      return False

    # The server's own spam folder ("[Gmail]/Spam", "Junk", ...). We don't trust its verdict: every
    # new mail from it goes through our spam filter and lands in Inbox or Spam like any other mail.
    new_junk = 0
    junk_folder = client.find_special_folder(JUNK)
    if junk_folder:
      new_junk = _sync_folder(client, junk_folder, "Inbox", 0, "JUNK", should_stop)
    if should_stop():
      return False

    print(f"Sync finished: {new_inbox} new inbox mails, {new_junk} new mails from the server's spam folder, "
          f"{new_sent} new sent mails saved.")
    return True
