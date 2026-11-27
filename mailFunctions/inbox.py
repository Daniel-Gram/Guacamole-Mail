from imapclient import IMAPClient
import email
from email.policy import default
import ssl
import truststore
from SQL.database import init_db, save_email, get_latest_email, get_credentials
from email.utils import parsedate_to_datetime


# Initialize the database to ensure tables exist
init_db()


def _ssl_context():
  # Default context: verifies the certificate and hostname.
  return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def verify_login(user, password, host_imap):
  """Tests the login against the IMAP server. Raises an exception if it fails."""
  with IMAPClient(host_imap, ssl=True, ssl_context=_ssl_context(), timeout=10) as client:
    client.login(user, password)
  return True


def check_for_new_email():
  creds = get_credentials()
  if not creds:
    return

  with IMAPClient(creds["host_imap"], ssl=True, ssl_context=_ssl_context(), use_uid=True, timeout=30) as client:
    client.login(creds["mail_user"], creds["password"])
    client.select_folder("INBOX")

    msg_ids = client.search(["ALL"])
    if not msg_ids:
      return


    latest_email = get_latest_email()
    latest_message_id = latest_email.get("message_id") if latest_email else None

    # Fetch the 50 most recent mails.
    recent_ids = msg_ids[-50:]
    response = client.fetch(recent_ids, ["RFC822"])

    new_saved = 0

    for msg_id in reversed(recent_ids):
      raw_bytes = response[msg_id][b"RFC822"]
      msg = email.message_from_bytes(raw_bytes, policy=default)

      current_message_id = msg.get("Message-ID", str(msg_id)).strip("<>")

      # Stop once we reach the newest mail we already have.
      if latest_message_id and current_message_id == latest_message_id:
        break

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
        import re
        body = re.sub(r"<[^>]+>", "", body_html).strip()


      raw_date = str(msg.get("Date", ""))

      try:
        dt = parsedate_to_datetime(raw_date)

        date_for_db = dt.strftime("%Y-%m-%d %H:%M:%S")
      except Exception:
        date_for_db = raw_date

      parsed_mail = {
          "message_id": current_message_id,
          "from": str(msg.get("From", "Unknown sender")),
          "to": str(msg.get("To", "")),
          "subject": str(msg.get("Subject", "(no subject)")),
          "date": date_for_db,
          "body": body,
          "body_html": body_html,
          "folder": "Inbox",
          "email_sent": 0
      }

      if save_email(parsed_mail):
        new_saved += 1

    print(f"Sync finished: {new_saved} new mails saved.")
    
    
