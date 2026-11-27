import mimetypes
import smtplib
from email.message import EmailMessage
import ssl
import truststore
from SQL import database
from SQL.database import save_email, get_credentials
from datetime import datetime
from email.utils import make_msgid

def guess_content_type(filename: str) -> str:
    content_type, _encoding = mimetypes.guess_type(filename)
    return content_type or "application/octet-stream"


def add_attachments(msg: EmailMessage, attachments):
    """attachments: dicts with filename, data (bytes) and optionally content_type."""
    for att in attachments:
        content_type = att.get("content_type") or guess_content_type(att["filename"])
        maintype, _slash, subtype = content_type.partition("/")
        if not subtype:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(bytes(att["data"]), maintype=maintype, subtype=subtype, filename=att["filename"])


def send_email(recipient: str, subject: str, body: str, cc: str = "", bcc: str = "", message_id: str = "", in_reply_to: str = "", attachments=()) -> bool:
    try:
        creds = get_credentials()
        if not creds:
            return False

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = creds["mail_user"]
        msg["To"] = recipient
        if cc:
            msg["Cc"] = cc
        if bcc:
            msg["Bcc"] = bcc
        if message_id:
            # Same ID as the local row, so the copy synced back from the server's Sent folder is not a duplicate
            msg["Message-ID"] = f"<{message_id}>"
        if in_reply_to:
            ref = f"<{in_reply_to.strip('<>')}>"
            msg["In-Reply-To"] = ref
            msg["References"] = ref
        msg.set_content(body)
        add_attachments(msg, attachments)  # Turns it into a multipart message if there are any

        # Connect and send over SMTP with a verified TLS connection
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with smtplib.SMTP_SSL(creds["host_smtp"], int(creds["port_smtp"]), context=context, timeout=30) as server:
            server.login(creds["mail_user"], creds["password"])
            server.send_message(msg)
            print("Mail sent!")
            return True
    except Exception as exc:
        print(f"Could not send mail: {type(exc).__name__}: {exc}")
        return False


def save_draft(draft_id, recipient: str, subject: str, body: str, cc: str = "", bcc: str = "",
               in_reply_to: str = "", attachments=()) -> int:
    """Saves an unfinished message to Drafts (updates draft_id if given). Returns the draft's id."""
    return database.save_draft(draft_id, {
        "message_id": make_msgid().strip("<>"),  # Only used when a new draft is created
        "in_reply_to": in_reply_to.strip("<>"),
        "from": (get_credentials() or {}).get("mail_user", ""),
        "to": recipient,
        "cc": cc,
        "bcc": bcc,
        "subject": subject,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),  # Last saved
        "body": body,
        "attachments": _attachment_rows(attachments),
    })


def _attachment_rows(attachments):
    return [
        {"filename": a["filename"], "data": a["data"],
         "content_type": a.get("content_type") or guess_content_type(a["filename"])}
        for a in attachments
    ]


def queue_mail(recipient: str, subject: str, body: str, cc: str = "", bcc: str = "", in_reply_to: str = "", attachments=()) -> bool:
    # Saves the mail to the Outbox; the background thread sends it when online.
    parsed_mail = {
        "message_id": make_msgid().strip("<>"),  # Unique ID; also used as the sent Message-ID header
        "in_reply_to": in_reply_to.strip("<>"),
        "from": (get_credentials() or {}).get("mail_user", ""),
        "to": recipient,
        "cc": cc,
        "bcc": bcc,
        "subject": subject,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "body": body,
        "folder": "Outbox",
        "email_sent": 0,
        "attachments": _attachment_rows(attachments),
    }
    return save_email(parsed_mail)