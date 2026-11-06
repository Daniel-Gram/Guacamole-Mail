import sys
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QHeaderView, QMainWindow,
    QMessageBox, QTableWidgetItem,
)

from mailFunctions.inbox import check_for_new_email
from SQL.database import get_saved_emails, get_outbox_mails, mark_sent_mails
from mailFunctions.outbox import send_email, queue_mail
from ui_mainwindow import Ui_MainWindow
from ui_sendWindow import Ui_Dialog


@dataclass
class Email:
    folder: str
    sender: str
    recipient: str
    subject: str
    date: str
    body: str


class new_thread(QThread):
    emails = Signal(list)
    error = Signal(str)

    def publish_saved_emails(self):
        rows = get_saved_emails()
        self.emails.emit([
            Email(
                row["folder"], row["sender"], row["recipient"],
                row["subject"], row["date_str"], row["body"],
            )
            for row in rows
        ])

    def run(self):
        while not self.isInterruptionRequested():
            try:
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not load saved emails: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                check_for_new_email()
            except Exception as exc:
                self.error.emit(f"Could not check for new emails: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                for mail in get_outbox_mails():
                    if self.isInterruptionRequested():
                        break
                    if send_email(mail["recipient"], mail["subject"], mail["body"]):
                        mark_sent_mails(mail["id"])
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not process the outbox: {exc}")

            for _ in range(80):
                if self.isInterruptionRequested():
                    break
                self.msleep(100)


class SendWindow(QDialog):
    mail_queued = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_Dialog()
        self.ui.setupUi(self)
        self.setWindowTitle("Compose email")

        self.to_field = self.ui.lineEdit
        self.cc_field = self.ui.lineEdit_2
        self.bcc_field = self.ui.lineEdit_3
        self.subject_field = self.ui.lineEdit_4
        self.body_field = self.ui.textEdit

        self.to_field.setPlaceholderText("recipient@example.com")
        self.subject_field.setPlaceholderText("Subject")
        self.body_field.setPlaceholderText("Write your message...")
        self.body_field.setAcceptRichText(False)
        for field in (self.cc_field, self.bcc_field):
            field.setPlaceholderText("Backend support required")
            field.setToolTip(
                "The supplied sending code only passes To, Subject and Body. "
                "Cc/Bcc require changes to the queue, database and sender."
            )
        self.ui.pushButton.setAutoDefault(False)
        self.ui.pushButton.clicked.connect(self.queue_message)

    def has_draft(self):
        return any(field.text().strip() for field in (
            self.to_field, self.cc_field, self.bcc_field, self.subject_field
        )) or bool(self.body_field.toPlainText().strip())

    def confirm_discard(self):
        if not self.has_draft():
            return True
        return QMessageBox.question(
            self, "Discard draft?", "Close without sending this draft?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def queue_message(self):
        recipient = self.to_field.text().strip()
        subject = self.subject_field.text().strip()
        body = self.body_field.toPlainText()

        if not recipient:
            QMessageBox.warning(self, "Missing recipient", "Enter a recipient in To.")
            self.to_field.setFocus()
            return
        if self.cc_field.text().strip() or self.bcc_field.text().strip():
            QMessageBox.warning(
                self, "Cc/Bcc not connected",
                "Cc/Bcc are present in the UI, but the supplied sending loop "
                "only sends to the To recipient. Update the queue, database "
                "and send_email backend before using Cc/Bcc. "
                "Nothing has been queued.",
            )
            return
        if not subject:
            answer = QMessageBox.question(
                self, "No subject", "Queue this email without a subject?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        self.ui.pushButton.setEnabled(False)
        try:
            # Assumes queue_mail(recipient, subject, body); backend not supplied.
            result = send_email(recipient, subject, body)
            if result is False:
                raise RuntimeError("queue_mail reported that the email was not queued.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not queue email", str(exc))
        else:
            self.mail_queued.emit()
            self.accept()
        finally:
            self.ui.pushButton.setEnabled(True)

    def reject(self):
        if self.confirm_discard():
            super().reject()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        self.EMAILS = []
        self.visible_emails = []
        self.current_folder = "Inbox"
        self.startup = False
        self.send_window = None
        self._closing = False

        self.setWindowTitle("Mail Client")
        self.setMinimumSize(760, 450)
        self.configure_resizing()
        self.configure_table()
        self.connect_signals()
        self.load_folder("Inbox", False)
        self.update_mails()

    def configure_resizing(self):
        layout = self.ui.horizontalLayout
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.setStretch(0, 1)
        layout.setStretch(1, 7)
        self.ui.groupBox.setMinimumWidth(125)
        self.ui.groupBox.setMaximumWidth(220)

        grid = self.ui.gridLayout
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 4)
        grid.setRowStretch(0, 0)
        grid.setRowStretch(1, 1)
        self.ui.tableWidget.setMinimumWidth(230)
        self.ui.textBrowser.setMinimumWidth(240)
        self.ui.searchBar.setClearButtonEnabled(True)

    def configure_table(self):
        table = self.ui.tableWidget
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Sender", "Subject", "Date"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(False)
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
        self.ui.SendMail.clicked.connect(self.open_send_window)
        self.ui.searchBar.textChanged.connect(self.filter_emails)
        self.ui.tableWidget.itemSelectionChanged.connect(self.show_selected_email)
        self.ui.menuFile.addAction(self.ui.actionLogout)
        self.ui.actionLogout.triggered.connect(self.logout_not_configured)
        self.ui.menuFile.addSeparator()
        self.ui.menuFile.addAction("Exit", self.close)
        self.ui.menuSettings.addAction("About", self.show_about)

    def update_mails(self):
        self.new_thread = new_thread(self)
        self.new_thread.emails.connect(self.receive_emails)
        self.new_thread.error.connect(self.show_sync_error)
        self.new_thread.finished.connect(self.worker_finished)
        self.new_thread.start()

    def receive_emails(self, emails):
        if self._closing:
            return
        self.EMAILS = emails
        self.load_folder(self.current_folder, self.startup)
        self.startup = True

    def show_sync_error(self, message):
        if not self._closing:
            self.statusBar().showMessage(message, 10000)

    def filter_emails(self, _text):
        self.load_folder(self.current_folder, True)

    def load_folder(self, folder, eksternal_call=False):
        table = self.ui.tableWidget
        old_row = table.currentRow()
        selected = None
        if eksternal_call and 0 <= old_row < len(self.visible_emails):
            selected = self.visible_emails[old_row]

        self.current_folder = folder
        query = self.ui.searchBar.text().strip().casefold()
        self.visible_emails = [
            email for email in self.EMAILS
            if email.folder == folder and (
                not query or query in "\n".join(str(value) for value in (
                    email.sender, email.recipient, email.subject, email.date, email.body
                )).casefold()
            )
        ]

        blocked = table.blockSignals(True)
        try:
            table.clearSelection()
            table.clearContents()
            table.setRowCount(len(self.visible_emails))
            table.setHorizontalHeaderLabels([
                "Recipient" if folder == "Outbox" else "Sender", "Subject", "Date"
            ])
            for row, email in enumerate(self.visible_emails):
                correspondent = email.recipient if folder == "Outbox" else email.sender
                for column, value in enumerate((correspondent, email.subject, email.date)):
                    table.setItem(row, column, QTableWidgetItem(str(value)))
            if self.visible_emails:
                row = 0
                if selected in self.visible_emails:
                    row = self.visible_emails.index(selected)
                table.setCurrentCell(row, 0)
                table.selectRow(row)
        finally:
            table.blockSignals(blocked)

        self.statusBar().showMessage(f"{folder}: {len(self.visible_emails)} mail(s)")
        self.show_selected_email()

    def show_selected_email(self):
        rows = self.ui.tableWidget.selectionModel().selectedRows()
        if not rows or not 0 <= rows[0].row() < len(self.visible_emails):
            self.ui.textBrowser.clear()
            return
        email = self.visible_emails[rows[0].row()]
        self.ui.textBrowser.setPlainText(
            f"From: {email.sender}\n"
            f"To: {email.recipient}\n"
            f"Date: {email.date}\n"
            f"Subject: {email.subject}\n\n"
            f"{email.body}"
        )

    def open_send_window(self):
        if self.send_window is None:
            self.send_window = SendWindow(self)
            self.send_window.mail_queued.connect(self.on_mail_queued)
            self.send_window.finished.connect(self.compose_finished)
        self.send_window.show()
        self.send_window.raise_()
        self.send_window.activateWindow()

    def compose_finished(self, _result):
        dialog = self.send_window
        self.send_window = None
        if dialog is not None:
            dialog.deleteLater()

    def on_mail_queued(self):
        self.statusBar().showMessage(
            "Email queued. The background worker will attempt delivery.", 10000
        )

    def logout_not_configured(self):
        QMessageBox.information(
            self, "Logout",
            "Logout is not connected yet: no login/session backend was supplied. "
            "Use File > Exit to close the application.",
        )

    def show_about(self):
        QMessageBox.information(
            self, "About",
            "Guacamole-Mail, a simple email client built with love and Python.",
        )

    def closeEvent(self, event):
        if not self._closing:
            if self.send_window is not None and not self.send_window.confirm_discard():
                event.ignore()
                return
            self._closing = True
            if self.send_window is not None:
                self.send_window.accept()
        if self.new_thread.isRunning():
            self.new_thread.requestInterruption()
            self.setEnabled(False)
            self.statusBar().showMessage("Waiting for the mail worker to finish...")
            event.ignore()
        else:
            event.accept()

    def worker_finished(self):
        if self._closing:
            self.close()


def GUI():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    GUI()
