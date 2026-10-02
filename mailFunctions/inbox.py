from imapclient import IMAPClient
from dotenv import load_dotenv
import ssl
import os


load_dotenv()

HOST = os.getenv("HOST_IMAP")
USERNAME = os.getenv("MAIL_USER")
PASSWORD = os.getenv("PASSWORD")

ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE


with IMAPClient(HOST, ssl=True, ssl_context=ssl_context, use_uid=True) as client:
    print(f"Brugernavn: {USERNAME}")
    print(f"Password indlæst: {'Ja' if PASSWORD else 'Nej (TOMT)'}")
    client.login(USERNAME, PASSWORD)
    folder_info = client.select_folder("INBOX")


    print(f"{folder_info[b'EXISTS']} messages in INBOX.")

