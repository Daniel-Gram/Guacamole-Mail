import mailFunctions.inbox
from mailFunctions.outbox import send_email

def main():
    send_email("mariusulrichvase@gmail.com", "TISSEMAND", "HEJ MARIUS DU HAR EN STOR TISSEMAND :)")
    print("hej")

if __name__ == "__main__":
    main()

