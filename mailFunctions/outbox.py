import smtplib
import uuid
from email.message import EmailMessage
import ssl
from SQL.database import save_email, get_credentials
from datetime import datetime

def send_email(modtager: str, emne: str, tekst: str, cc: str = "", bcc: str = "") -> bool:
    try:
        creds = get_credentials()
        if not creds:
            return False

        msg = EmailMessage()
        msg["Subject"] = emne
        msg["From"] = creds["mail_user"]
        msg["To"] = modtager
        if cc:
            msg["Cc"] = cc
        if bcc:
            msg["Bcc"] = bcc
        msg.set_content(tekst)

        # 2. Forbind og send via SMTP
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(creds["host_smtp"], int(creds["port_smtp"]), context=context, timeout=30) as server:
            server.login(creds["mail_user"], creds["password"])
            server.send_message(msg)
            print("Mail sendt!")
            return True
    except Exception as exc:
        print(f"Kunne ikke sende mail: {type(exc).__name__}: {exc}")
        return False


def queue_mail(recipient: str, subject: str, body: str, cc: str = "", bcc: str = "") -> bool:
    # Gemmer mailen i Outbox — baggrundstråden sender den afsted når der er net.
    parsed_mail = {
        "message_id": str(uuid.uuid4()),  # Unik ID så INSERT OR IGNORE ikke blokerer
        "from": (get_credentials() or {}).get("mail_user", ""),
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