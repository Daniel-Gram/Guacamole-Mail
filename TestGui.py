import sys
import time
from dataclasses import dataclass
from mailFunctions.inbox import check_for_new_email
from SQL.database import get_saved_emails, mark_read, get_outbox_mails, mark_sent_mails
from mailFunctions.outbox import send_email, queue_mail

from PySide6.QtCore import QThread, Signal

from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QMainWindow,
    QMessageBox,
    QTableWidgetItem,

)

from ui_mainwindow import Ui_MainWindow


@dataclass
class Email:
    folder: str
    sender: str
    recipient: str
    subject: str
    date: str
    body: str




class new_thread(QThread): # QThread meget smart..
    emails = Signal(list)

    def run(self):
        while(1):
            print("Henter nye mails på QThread")
            EMAILSTEMP = []
            for i in range(len(get_saved_emails())):
                EMAILSTEMP.append(Email(
                        get_saved_emails()[i]["folder"],
                        get_saved_emails()[i]["sender"],
                        get_saved_emails()[i]["recipient"],
                        get_saved_emails()[i]["subject"],
                        get_saved_emails()[i]["date_str"],
                        get_saved_emails()[i]["body"],
                    ))
            self.emails.emit(EMAILSTEMP)
            check_for_new_email() # Denne funktion skal optimeres.

            # Sender mails
            outbox_mails = get_outbox_mails()
            for mails in outbox_mails:
                if send_email(mails["recipient"], mails["subject"], mails["body"]):
                    print("Sender mail afsted")
                    mark_sent_mails(mails["id"])
            

            time.sleep(8) #Henter nye mails hvert 20 sekund.


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.EMAILS = []
        self.startup = False # Loader inbox folder som start
        self.update_mails()

        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)

        self.current_folder = "Inbox"
        self.visible_emails = []

        self.setWindowTitle("Mail Client")
        self.setMinimumSize(760, 450)

        self.configure_resizing()
        self.configure_table()
        self.connect_signals()
        #self.load_folder("Inbox")

    def update_mails(self):
        self.new_thread = new_thread()
        self.new_thread.emails.connect(self.update)

        self.new_thread.start()

    #Hjælpe funktion til update_mails
    def update(self, emails):
        self.EMAILS = emails
        if self.startup == False:
            self.load_folder("Inbox", False) # Loader Inbox som STD.
            self.startup = True
            return
        self.load_folder(self.current_folder, True)


    def configure_resizing(self):
        """Set sensible proportions for the three widgets in horizontalLayout."""
        layout = self.ui.horizontalLayout
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.setStretch(0, 1)  # Folder buttons
        layout.setStretch(1, 3)  # Mail list
        layout.setStretch(2, 4)  # Mail preview

        self.ui.groupBox.setMinimumWidth(125)
        self.ui.groupBox.setMaximumWidth(220)
        self.ui.tableWidget.setMinimumWidth(260)
        self.ui.textBrowser.setMinimumWidth(280)

    def configure_table(self):
        table = self.ui.tableWidget
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Sender", "Subject", "Date"])
        table.setSelectionBehavior(table.SelectionBehavior.SelectRows)
        table.setSelectionMode(table.SelectionMode.SingleSelection)
        table.setEditTriggers(table.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)

        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

    def connect_signals(self):
        self.ui.button_inbox.clicked.connect(lambda: self.load_folder("Inbox", False))
        self.ui.button_outbox.clicked.connect(lambda: self.load_folder("Outbox", False))
        self.ui.button_spam.clicked.connect(lambda: self.load_folder("Spam", False))
        self.ui.button_trash.clicked.connect(lambda: self.load_folder("Trash", False))
        self.ui.tableWidget.itemSelectionChanged.connect(self.show_selected_email)

        self.ui.menuFile.addAction("Exit", self.close)
        self.ui.menuSettings.addAction("About", self.show_about)

    def load_folder(self, folder, eksternal_call):
        self.current_folder = folder
        self.visible_emails = [
            email for email in self.EMAILS if email.folder == folder
        ]
        table = self.ui.tableWidget
        table.setHorizontalHeaderLabels(["Sender", "Subject", "Date"]) # STD kun skiftet hvis folder == Outbox
        # Husker hvilken mail der var åben.
        current_selected = table.currentRow()

        # Deaktiver midlertidigt signaler..
        table.blockSignals(True)

        table.clearContents()
        table.setRowCount(len(self.visible_emails))
        if folder == "Outbox":
            table.setHorizontalHeaderLabels(["Recipient", "Subject", "Date"])
            for row, email in enumerate(self.visible_emails):
                table.setItem(row, 0, QTableWidgetItem(str(email.recipient)))
                table.setItem(row, 1, QTableWidgetItem(str(email.subject)))
                table.setItem(row, 2, QTableWidgetItem(str(email.date)))
        else:
            for row, email in enumerate(self.visible_emails):
                table.setItem(row, 0, QTableWidgetItem(str(email.sender)))
                table.setItem(row, 1, QTableWidgetItem(str(email.subject)))
                table.setItem(row, 2, QTableWidgetItem(str(email.date)))

        table.blockSignals(False)

        self.statusBar().showMessage(
            f"{folder}: {len(self.visible_emails)} mail(s)"
        )

        if not self.visible_emails:
            self.ui.textBrowser.clear()
            return

        if eksternal_call and current_selected >= 0:
            # Sikrer at vi ikke peger ud over tabellens længde hvis mails er slettet
            row_to_select = min(current_selected, len(self.visible_emails) - 1)
            table.selectRow(row_to_select)
            self.show_selected_email()
        elif not eksternal_call:
            table.selectRow(0)
            self.show_selected_email()


    def show_selected_email(self):
        selected_rows = self.ui.tableWidget.selectionModel().selectedRows()
        if not selected_rows:
            return

        email = self.visible_emails[selected_rows[0].row()]
        self.ui.textBrowser.setPlainText(
            f"From: {email.sender}\n"
            f"Date: {email.date}\n"
            f"Subject: {email.subject}\n"
            "\n"
            f"{email.body}"
        )

    def show_about(self):
        QMessageBox.information(
            self,
            "About",
            "Guacamole-Mail, a simple email client built with love and Python.\n\n",
        )


def GUI():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())



