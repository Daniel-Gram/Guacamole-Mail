import mailFunctions.inbox
from mailFunctions.inbox import check_for_new_email
from mailFunctions.outbox import send_email
from SQL.database import init_db, get_saved_emails, mark_read, save_email, get_outbox_mails, mark_sent_mails
from TestGui import GUI
import threading

def new_thread():
    #send_email("mariusulrichvase1293123139102@gmail.com", "TISSEMAND", "HEJ MARIUS DU HAR EN STOR TISSEMAND :)")
    print("hej")

    # MARIUS KIG HER DIN FAG
    parsed_mail = {

        "from": "",
        "to": "nielschristianthorsen@gmail.com",
        "subject": "subject",
        "date": "",
        "body": "blahblh-niels-du er den bedste",
        "folder": "Outbox",
        "email_sent": 0
          }
    save_email(parsed_mail)
    outbox_mails = get_outbox_mails() 
    for mails in outbox_mails: 
        print(mails["id"])

   # test = get_saved_emails()
   # test2 = get_saved_emails()
   # test3 = get_saved_emails()
   # test3 = test[0]["mark_read"]
   # test = test[0]["subject"]
   # test2 = test2[0]["id"]
   # print(test)
   # mark_read(test2)
   # print(test2)
   # print(test3)

def main():
    init_db()
    #check_for_new_email()
    # Ny tråd
    t = threading.Thread(target=new_thread, daemon=True) #daemon=Ture, gør så at "new_thread" også lukkes når "hoved thread" lukkes.
    t.start()
    GUI()

if __name__ == "__main__":
    main()

