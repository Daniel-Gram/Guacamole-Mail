from imapclient import IMAPClient
from imapclient.imapclient import SENT
import email
import re
from email.policy import default
import ssl
import truststore
from SQL.database import save_email, get_latest_email, get_credentials, mark_on_server
from email.utils import parsedate_to_datetime


def _ssl_context():
  # Default context: verifies the certificate and hostname.
  return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def verify_login(user, password, host_imap):
  """Tests the login against the IMAP server. Raises an exception if it fails."""
  with IMAPClient(host_imap, ssl=True, ssl_context=_ssl_context(), timeout=10) as client:
    client.login(user, password)
  return True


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
  }


def _sync_folder(client, imap_folder, db_folder, email_sent, role):
  """
  Fetches the 50 newest mails of an IMAP folder into a local DB folder. Returns how many were new.
  role ('INBOX' or 'SENT') is stored as server_folder, so a delete can find the mail on the server.
  """
  client.select_folder(imap_folder, readonly=True)

  msg_ids = client.search(["ALL"])
  if not msg_ids:
    return 0

  latest_email = get_latest_email(db_folder)
  latest_message_id = latest_email.get("message_id") if latest_email else None
  if latest_email and not latest_email.get("server_folder"):
    # The newest local mail is one we sent that isn't linked to the server yet.
    # Go through the whole batch so every such mail gets linked.
    latest_message_id = None

  recent_ids = msg_ids[-50:]
  response = client.fetch(recent_ids, ["RFC822"])

  new_saved = 0
  for msg_id in reversed(recent_ids):
    parsed_mail = _parse_message(response[msg_id][b"RFC822"], msg_id, db_folder, email_sent)
    parsed_mail["server_folder"] = role

    # Stop once we reach the newest mail we already have.
    if latest_message_id and parsed_mail["message_id"] == latest_message_id:
      break

    if save_email(parsed_mail):
      new_saved += 1
    else:
      # Already stored, e.g. a mail we sent ourselves: link it to its copy on the server
      mark_on_server(parsed_mail["message_id"], role)

  return new_saved


def check_for_new_email():
  creds = get_credentials()
  if not creds:
    return

  with IMAPClient(creds["host_imap"], ssl=True, ssl_context=_ssl_context(), use_uid=True, timeout=30) as client:
    client.login(creds["mail_user"], creds["password"])

    new_inbox = _sync_folder(client, "INBOX", "Inbox", 0, "INBOX")

    # The Sent folder has different names per provider ("Sent", "[Gmail]/Sent Mail", ...)
    new_sent = 0
    sent_folder = client.find_special_folder(SENT)
    if sent_folder:
      # Stored as "Outbox" (shown as "Sent") with email_sent=1 so it is never re-sent.
      new_sent = _sync_folder(client, sent_folder, "Outbox", 1, "SENT")

    print(f"Sync finished: {new_inbox} new inbox mails, {new_sent} new sent mails saved.")
