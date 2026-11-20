from imapclient import IMAPClient
from dotenv import load_dotenv
import email
from email.policy import default
import ssl
import os
from SQL.database import init_db, save_email, get_latest_email
from email.utils import parsedate_to_datetime


load_dotenv()

# Initialize the database to ensure tables exist
init_db()

HOST = os.getenv("HOST_IMAP")
USERNAME = os.getenv("MAIL_USER")
PASSWORD = os.getenv("PASSWORD")

ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE


def check_for_new_email():
  with IMAPClient(HOST, ssl=True, ssl_context=ssl_context, use_uid=True) as client:
    client.login(USERNAME, PASSWORD)
    client.select_folder("INBOX")

    msg_ids = client.search(["ALL"])
    if not msg_ids:
      return


    latest_email = get_latest_email()
    latest_message_id = latest_email.get("message_id") if latest_email else None

    # Henter 50 mails.
    recent_ids = msg_ids[-50:]
    response = client.fetch(recent_ids, ["RFC822"])

    nye_gemt = 0

    for msg_id in reversed(recent_ids):
      raw_bytes = response[msg_id][b"RFC822"]
      msg = email.message_from_bytes(raw_bytes, policy=default)

      current_message_id = msg.get("Message-ID", str(msg_id)).strip("<>")

      # Her stopper vi, når vi ramt den seneste mail.
      if latest_message_id and current_message_id == latest_message_id:
        break

      body = ""
      body_html = ""

      # Hent plain text og HTML hver for sig — vi gemmer begge dele
      plain_part = msg.get_body(preferencelist=("plain",))
      html_part = msg.get_body(preferencelist=("html",))

      if plain_part:
        body = plain_part.get_content()
      if html_part:
        body_html = html_part.get_content()

      # Fallback: hvis kun HTML, lav en simpel plain text version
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
          "from": str(msg.get("From", "Ukendt afsender")),
          "to": str(msg.get("To", "")),
          "subject": str(msg.get("Subject", "(Intet emne)")),
          "date": date_for_db,
          "body": body,
          "body_html": body_html,
          "folder": "Inbox",
          "email_sent": 0
      }

      if save_email(parsed_mail):
        nye_gemt += 1

    print(f"Sync færdig: {nye_gemt} nye mails gemt.")
    
    
