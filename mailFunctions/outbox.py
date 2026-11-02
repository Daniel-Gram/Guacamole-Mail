import smtplib
from email.message import EmailMessage
import os
from dotenv import load_dotenv
from SQL.database import save_email
from datetime import datetime

load_dotenv()

def send_email(modtager: str, emne: str, tekst: str):
    try:
        msg = EmailMessage()
        msg["Subject"] = emne
        msg["From"] = os.getenv("MAIL_USER")
        msg["To"] = modtager
        msg.set_content(tekst)

        # 2. Forbind og send via SMTP
        host = os.getenv("HOST_SMTP")
        port = os.getenv("PORT") 
        user = os.getenv("MAIL_USER")
        password =os.getenv("PASSWORD") 

        with smtplib.SMTP_SSL(host, port) as server:
            server.login(user, password)
            server.send_message(msg)
            print("Mail sendt!")
            return True
    except:
        return False

def queue_mail(recipient, subject, body):
    parsed_mail = {
        "from": "",
        "to": recipient,
        "subject": subject,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "body": body,
        "folder": "Outbox",
        "email_sent": 0
          }
    save_email(parsed_mail)