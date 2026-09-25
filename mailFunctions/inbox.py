from imapclient import IMAPClient
import ssl
import os
from dotenv import load_dotenv

load_dotenv()

HOST = os.getenv("HOST_IMAP")
USERNAME = os.getenv("USERNAME")
PASSWORD = os.getenv("PASSWORD")

ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE

# Husk at tilføje ssl_context til dit IMAPClient kald
with IMAPClient(HOST, ssl=True, ssl_context=ssl_context, use_uid=True) as client:
    client.login(USERNAME, PASSWORD)
    folder_info = client.select_folder("INBOX")


    print(f"{folder_info[b'EXISTS']} messages in INBOX.")

