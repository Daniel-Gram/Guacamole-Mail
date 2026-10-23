from imapclient import IMAPClient
from dotenv import load_dotenv
import email
from email.policy import default
import ssl
import os
from SQL.database import init_db, save_email, get_saved_emails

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
        print(f"Brugernavn: {USERNAME}")
        print(f"Password indlæst: {'Ja' if PASSWORD else 'Nej (TOMT)'}")
        client.login(USERNAME, PASSWORD)
        folder_info = client.select_folder("INBOX")


        print(f"{folder_info[b'EXISTS']} messages in INBOX.")

        msg_ids = client.search(["ALL"])
        print(f"Fandt {len(msg_ids)} mails på serveren.")

        # (For store indbakker kan du tage f.eks. de 50 nyeste: msg_ids[-50:])
        response = client.fetch(msg_ids[-50:], ["RFC822"])

        nye_gemt = 0
        for msg_id, data in response.items():
            raw_bytes = data[b"RFC822"]
            msg = email.message_from_bytes(raw_bytes, policy=default)

            # Udtræk tekst (plain text først, fallback til html)
            body = ""
            body_part = msg.get_body(preferencelist=("plain", "html"))
            if body_part:
                body = body_part.get_content()

            parsed_mail = {
                "message_id": msg.get("Message-ID", str(msg_id)),
                "from": msg.get("From", "Ukendt afsender"),
                "to": msg.get("To", ""),
                "subject": msg.get("Subject", "(Intet emne)"),
                "date": str(msg.get("Date", "")),
                "body": body
            }

            # 3. Gem i SQLite
            if save_email(parsed_mail):
                nye_gemt += 1

            print(f"Synkronisering færdig: {nye_gemt} nye mails gemt i databasen.")
    
    
    
