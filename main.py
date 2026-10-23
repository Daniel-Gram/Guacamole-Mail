import mailFunctions.inbox
from mailFunctions.inbox import check_for_new_email
from mailFunctions.outbox import send_email
from SQL.database import init_db, get_saved_emails, mark_read
from TestGui import GUI
import threading

def new_thread():
    #send_email("mariusulrichvase1293123139102@gmail.com", "TISSEMAND", "HEJ MARIUS DU HAR EN STOR TISSEMAND :)")
    print("hej")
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

