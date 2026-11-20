from mailFunctions.inbox import check_for_new_email
from mailFunctions.outbox import queue_mail
from SQL.database import init_db, get_saved_emails, mark_read, save_email, get_outbox_mails, mark_sent_mails
from TestGui import GUI
import threading

def new_thread():

    print("Background thread started")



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
    #queue_mail("someone@example.com", "Test with time", "Hello, this is a test message")
    
    #check_for_new_email()
    # New thread
    t = threading.Thread(target=new_thread, daemon=True) # daemon=True makes "new_thread" stop when the main thread stops.
    t.start()
    GUI()

if __name__ == "__main__":
    main()

