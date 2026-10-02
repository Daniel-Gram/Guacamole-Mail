import mailFunctions.inbox
from mailFunctions.outbox import send_email
from SQL.database import init_db, get_saved_emails

def main():
    init_db()
    send_email("mariusulrichvase@gmail.com", "TISSEMAND", "HEJ MARIUS DU HAR EN STOR TISSEMAND :)")
    print("hej")
    test = get_saved_emails()
    test = test[0]
    print(test)

if __name__ == "__main__":
    main()

