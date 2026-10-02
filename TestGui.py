import sys
from dataclasses import dataclass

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
    subject: str
    date: str
    body: str


EMAILS = [
    Email(
        "Inbox",
        "Mette Jensen",
        "Projektmøde på mandag",
        "02-10-2026",
        "Hej!\n\nKan vi mødes på mandag kl. 14 og gennemgå mailklienten?\n\nVenlig hilsen\nMette",
    ),
    Email(
        "Inbox",
        "Skolen",
        "Frist for aflevering",
        "01-10-2026",
        "Hej\n\nHusk at aflevere projektet senest fredag kl. 23.59.\n\nMed venlig hilsen\nSkolen",
    ),
    Email(
        "Inbox",
        "GitHub",
        "Welcome to GitHub",
        "30-09-2026",
        "Welcome!\n\nYour repository is ready to use.",
    ),
    Email(
        "Sent Mails",
        "Mette Jensen",
        "Re: Projektmøde på mandag",
        "02-10-2026",
        "Hej Mette\n\nMandag kl. 14 passer fint. Vi ses!\n\nHilsen",
    ),
    Email(
        "Spam",
        "Prize Center",
        "You won a prize!",
        "29-09-2026",
        "Congratulations. Click the link to claim your prize.",
    ),
    Email(
        "Trash",
        "Newsletter",
        "September news",
        "20-09-2026",
        "This email has been deleted.",
    ),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)

        self.current_folder = "Inbox"
        self.visible_emails = []

        self.setWindowTitle("Mail Client")
        self.setMinimumSize(760, 450)

        self.configure_resizing()
        self.configure_table()
        self.connect_signals()
        self.load_folder("Inbox")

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
        self.ui.button_inbox.clicked.connect(lambda: self.load_folder("Inbox"))
        self.ui.button_outbox.clicked.connect(lambda: self.load_folder("Sent Mails"))
        self.ui.button_spam.clicked.connect(lambda: self.load_folder("Spam"))
        self.ui.button_trash.clicked.connect(lambda: self.load_folder("Trash"))
        self.ui.tableWidget.itemSelectionChanged.connect(self.show_selected_email)

        self.ui.menuFile.addAction("Exit", self.close)
        self.ui.menuSettings.addAction("About", self.show_about)

    def load_folder(self, folder):
        self.current_folder = folder
        self.visible_emails = [email for email in EMAILS if email.folder == folder]

        table = self.ui.tableWidget
        table.clearContents()
        table.setRowCount(len(self.visible_emails))

        for row, email in enumerate(self.visible_emails):
            table.setItem(row, 0, QTableWidgetItem(email.sender))
            table.setItem(row, 1, QTableWidgetItem(email.subject))
            table.setItem(row, 2, QTableWidgetItem(email.date))

        self.ui.textBrowser.clear()
        self.statusBar().showMessage(f"{folder}: {len(self.visible_emails)} mail(s)")

        if self.visible_emails:
            table.selectRow(0)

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
            "Mail Client\n\nA simple PySide6 mail client prototype.",
        )


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
