import mailFunctions.inbox
from mailFunctions.outbox import send_email
from SQL.database import init_db, get_saved_emails, mark_read
from TestGui import GUI

def main():
    GUI()
    init_db()
    #send_email("mariusulrichvase@gmail.com", "TISSEMAND", "HEJ MARIUS DU HAR EN STOR TISSEMAND :)")
    print("hej")
    test = get_saved_emails()
    test2 = get_saved_emails()
    test3 = get_saved_emails()
    test3 = test[0]["mark_read"]
    test = test[0]["subject"]
    test2 = test2[0]["id"]
    print(test)
    mark_read(test2)
    print(test2)
    print(test3)

if __name__ == "__main__":
    main()

