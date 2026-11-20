import smtplib
import uuid
from email.message import EmailMessage
import os
from dotenv import load_dotenv
from SQL.database import save_email
from datetime import datetime

load_dotenv()


def send_email(modtager: str, emne: str, tekst: str, cc: str = "", bcc: str = "") -> bool:
    try:
        msg = EmailMessage()
        msg["Subject"] = emne
        msg["From"] = os.getenv("MAIL_USER")
        msg["To"] = modtager
        if cc:
            msg["Cc"] = cc
        if bcc:
            msg["Bcc"] = bcc
        msg.set_content(tekst)

        host = os.getenv("HOST_SMTP")
        port = os.getenv("PORT")
        user = os.getenv("MAIL_USER")
        password = os.getenv("PASSWORD")

        with smtplib.SMTP_SSL(host, port) as server:
            server.login(user, password)
            server.send_message(msg)
            print("Mail sendt!")
            return True
    except:
        return False


def queue_mail(recipient: str, subject: str, body: str, cc: str = "", bcc: str = "") -> bool:
    # Gemmer mailen i Outbox — baggrundstråden sender den afsted når der er net.
    parsed_mail = {
        "message_id": str(uuid.uuid4()),  # Unik ID så INSERT OR IGNORE ikke blokerer
        "from": os.getenv("MAIL_USER", ""),
        "to": recipient,
        "cc": cc,
        "bcc": bcc,
        "subject": subject,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "body": body,
        "folder": "Outbox",
        "email_sent": 0,
    }
    return save_email(parsed_mail)