import sys
import html as _html
import re
from dataclasses import dataclass

import imaplib
import socket
import ssl

from PySide6.QtCore import QThread, Signal, Qt, QUrl
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFormLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QSpinBox,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings

from mailFunctions.inbox import check_for_new_email, verify_login
from SQL.database import (
    get_saved_emails, get_outbox_mails, mark_sent_mails,
    get_credentials, save_credentials, clear_credentials, clear_emails,
)
from mailFunctions.outbox import send_email, queue_mail
from ui_mainwindow import Ui_MainWindow
from ui_sendWindow import Ui_Dialog


@dataclass
class Email:
    folder: str
    sender: str
    recipient: str
    cc: str
    bcc: str
    subject: str
    date: str
    body: str
    body_html: str


class new_thread(QThread):  # QThread meget smart..
    emails = Signal(list)
    error = Signal(str)

    def publish_saved_emails(self):
        # Henter alle mails fra databasen og sender dem til GUI'en
        rows = get_saved_emails()
        self.emails.emit([
            Email(
                row["folder"], row["sender"], row["recipient"],
                row.get("cc", ""), row.get("bcc", ""),
                row["subject"], row["date_str"], row["body"],
                row.get("body_html", ""),
            )
            for row in rows
        ])

    def run(self):
        while not self.isInterruptionRequested():
            try:
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Kunne ikke hente gemte mails: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                check_for_new_email()  # Denne funktion skal optimeres.
            except Exception as exc:
                self.error.emit(f"Kunne ikke tjekke for nye mails: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                # Sender mails fra outbox
                for mail in get_outbox_mails():
                    if self.isInterruptionRequested():
                        break
                    if send_email(
                        mail["recipient"], mail["subject"], mail["body"],
                        mail.get("cc", ""), mail.get("bcc", ""),
                    ):
                        print("Sender mail afsted")
                        mark_sent_mails(mail["id"])
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Kunne ikke behandle outbox: {exc}")

            # Venter ~8 sekunder, men tjekker hvert 100ms om tråden skal stoppe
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

        self.to_field.setPlaceholderText("modtager@example.com")
        self.cc_field.setPlaceholderText("cc@example.com")
        self.bcc_field.setPlaceholderText("bcc@example.com")
        self.subject_field.setPlaceholderText("Emne")
        self.body_field.setPlaceholderText("Skriv din besked her...")
        self.body_field.setAcceptRichText(False)

        self.ui.pushButton.setAutoDefault(False)
        self.ui.pushButton.clicked.connect(self.queue_message)

    def has_draft(self):
        # Tjekker om der er noget indhold i vinduet
        return any(field.text().strip() for field in (
            self.to_field, self.cc_field, self.bcc_field, self.subject_field
        )) or bool(self.body_field.toPlainText().strip())

    def confirm_discard(self):
        if not self.has_draft():
            return True
        return QMessageBox.question(
            self, "Kassér kladde?", "Luk uden at sende denne kladde?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def queue_message(self):
        recipient = self.to_field.text().strip()
        cc = self.cc_field.text().strip()
        bcc = self.bcc_field.text().strip()
        subject = self.subject_field.text().strip()
        body = self.body_field.toPlainText()

        if not recipient:
            QMessageBox.warning(self, "Mangler modtager", "Indtast en modtager i To-feltet.")
            self.to_field.setFocus()
            return

        if not subject:
            answer = QMessageBox.question(
                self, "Intet emne", "Sæt mailen i kø uden et emne?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        self.ui.pushButton.setEnabled(False)
        try:
            # Gemmer i Outbox — baggrundstråden sender den afsted (virker offline)
            result = queue_mail(recipient, subject, body, cc, bcc)
            if not result:
                raise RuntimeError("Mailen kunne ikke gemmes i outbox.")
        except Exception as exc:
            QMessageBox.critical(self, "Kunne ikke sætte mail i kø", str(exc))
        else:
            self.mail_queued.emit()
            self.accept()
        finally:
            self.ui.pushButton.setEnabled(True)

    def reject(self):
        if self.confirm_discard():
            super().reject()


class LoginDialog(QDialog):
    """Login-vindue. Gemmer kun oplysningerne hvis IMAP-login lykkes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Log in - Guacamole-Mail")
        self.setMinimumWidth(380)

        self.user_field = QLineEdit()
        self.user_field.setPlaceholderText("you@example.com")
        self.password_field = QLineEdit()
        self.password_field.setEchoMode(QLineEdit.EchoMode.Password)
        self.imap_field = QLineEdit()
        self.imap_field.setPlaceholderText("imap.example.com")
        self.smtp_field = QLineEdit()
        self.smtp_field.setPlaceholderText("smtp.example.com")
        self.port_field = QSpinBox()
        self.port_field.setRange(1, 65535)
        self.port_field.setValue(465)

        form = QFormLayout()
        form.addRow("Email:", self.user_field)
        form.addRow("Password:", self.password_field)
        form.addRow("IMAP server:", self.imap_field)
        form.addRow("SMTP server:", self.smtp_field)
        form.addRow("SMTP port (SSL):", self.port_field)

        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #c0392b;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Log in")
        buttons.accepted.connect(self.try_login)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)

    def show_error(self, message):
        self.error_label.setText(message)
        self.error_label.show()

    def try_login(self):
        user = self.user_field.text().strip()
        password = self.password_field.text()
        host_imap = self.imap_field.text().strip()
        host_smtp = self.smtp_field.text().strip()
        port = self.port_field.value()

        if not all((user, password, host_imap, host_smtp)):
            self.show_error("Please fill in all fields.")
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            verify_login(user, password, host_imap)
        except ssl.SSLCertVerificationError:
            self.show_error("The server's certificate could not be verified.")
            return
        except imaplib.IMAP4.error:
            self.show_error("Wrong email or password.")
            return
        except (socket.gaierror, socket.timeout, ConnectionError, OSError) as exc:
            self.show_error(f"Could not connect to {host_imap}: {exc}")
            return
        except Exception as exc:
            self.show_error(f"Login failed: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        save_credentials(user, password, host_imap, host_smtp, port)
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        self.EMAILS = []
        self.visible_emails = []
        self.current_folder = "Inbox"
        self.startup = False  # Loader inbox som standard ved første synkronisering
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
        layout.setStretch(0, 1)  # Mappeknapper
        layout.setStretch(1, 7)  # Mail-liste + preview
        self.ui.groupBox.setMinimumWidth(125)
        self.ui.groupBox.setMaximumWidth(220)

        grid = self.ui.gridLayout
        grid.setColumnStretch(0, 3)  # Mail-liste
        grid.setColumnStretch(1, 4)  # Mail-preview
        grid.setRowStretch(0, 0)
        grid.setRowStretch(1, 1)
        self.ui.tableWidget.setMinimumWidth(230)
        self.ui.textBrowser.setMinimumWidth(240)
        self.ui.searchBar.setClearButtonEnabled(True)

        # Sæt mørk baggrund via palette — virker for både setPlainText og setHtml
        palette = self.ui.textBrowser.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor("#1e1e1e"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#cccccc"))
        self.ui.textBrowser.setPalette(palette)

    def configure_table(self):
        table = self.ui.tableWidget
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Afsender", "Emne", "Dato"])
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
        self.ui.actionLogout.triggered.connect(self.logout)
        self.ui.menuFile.addSeparator()
        self.ui.menuFile.addAction("Exit", self.close)
        self.ui.menuSettings.addAction("About", self.show_about)

    def update_mails(self):
        # Starter baggrundstråden der henter og sender mails
        self.new_thread = new_thread(self)
        self.new_thread.emails.connect(self.update)
        self.new_thread.error.connect(self.show_sync_error)
        self.new_thread.finished.connect(self.worker_finished)
        self.new_thread.start()

    # Hjælpefunktion til update_mails
    def update(self, emails):
        if self._closing:
            return
        self.EMAILS = emails
        if not self.startup:
            self.load_folder("Inbox", False)  # Loader Inbox som STD
            self.startup = True
            return
        self.load_folder(self.current_folder, True)

    def show_sync_error(self, message):
        if not self._closing:
            self.statusBar().showMessage(message, 10000)

    def filter_emails(self, _text):
        self.load_folder(self.current_folder, True)

    def load_folder(self, folder, eksternal_call=False):
        table = self.ui.tableWidget

        # Husker hvilken mail der var åben
        old_row = table.currentRow()
        selected = None
        if eksternal_call and 0 <= old_row < len(self.visible_emails):
            selected = self.visible_emails[old_row]

        self.current_folder = folder
        query = self.ui.searchBar.text().strip().casefold()
        self.visible_emails = [
            email for email in self.EMAILS
            if email.folder == folder and (
                not query or query in "\n".join(str(v) for v in (
                    email.sender, email.recipient, email.subject, email.date, email.body
                )).casefold()
            )
        ]

        # Deaktiver midlertidigt signaler så vi ikke trigger show_selected_email under opdatering
        blocked = table.blockSignals(True)
        try:
            table.clearSelection()
            table.clearContents()
            table.setRowCount(len(self.visible_emails))
            table.setHorizontalHeaderLabels([
                "Modtager" if folder == "Outbox" else "Afsender", "Emne", "Dato"
            ])
            for row, email in enumerate(self.visible_emails):
                correspondent = email.recipient if folder == "Outbox" else email.sender
                for col, value in enumerate((correspondent, email.subject, email.date)):
                    table.setItem(row, col, QTableWidgetItem(str(value)))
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

    def _prepare_email_html(self, body_html, header_fields):
        """Gør HTML-mails flydende og injicerer en mørk header."""

        # Fjern hardcodede pixel-bredder fra tabel-elementer (<table width="600">)
        html = re.sub(
            r'(<(?:table|td|th|center|div)[^>]*?)\s+width="\d+"',
            r'\1', body_html, flags=re.IGNORECASE
        )
        # Fjern width/max-width i inline styles (behold %-værdier)
        html = re.sub(
            r'(?:max-)?width\s*:\s*\d+px\b\s*;?\s*', '', html, flags=re.IGNORECASE
        )

        # CSS der tvinger alt til at bruge tilgængelig bredde
        style_tag = (
            '<style>'
            'table,td,th,center,div,img{max-width:100%!important;}'
            'body{margin:0;padding:0;}'
            '</style>'
        )
        if re.search(r'</head>', html, re.IGNORECASE):
            html = re.sub(r'</head>', style_tag + '</head>', html, count=1, flags=re.IGNORECASE)
        else:
            html = style_tag + html

        # Mørk header-div
        header_div = (
            '<div style="font-family:Arial,sans-serif;font-size:12px;'
            'color:#cccccc;padding:8px 12px;background:#1e1e1e;'
            'border-bottom:1px solid #555;">'
            + "".join(
                f'<b style="color:#9cdcfe;">{_html.escape(k)}:</b>'
                f' {_html.escape(str(v))}<br>'
                for k, v in header_fields
            )
            + '</div>'
        )

        # Injicér header direkte efter <body> tagget
        body_match = re.search(r'<body[^>]*>', html, re.IGNORECASE)
        if body_match:
            pos = body_match.end()
            return html[:pos] + header_div + html[pos:]
        return header_div + html

    def show_selected_email(self):
        rows = self.ui.tableWidget.selectionModel().selectedRows()
        if not rows or not 0 <= rows[0].row() < len(self.visible_emails):
            self.ui.textBrowser.clear()
            return
        email = self.visible_emails[rows[0].row()]

        # Byg header-blok
        header_fields = [("From", email.sender), ("To", email.recipient)]
        if email.cc:
            header_fields.append(("Cc", email.cc))
        if email.bcc:
            header_fields.append(("Bcc", email.bcc))
        header_fields += [("Date", email.date), ("Subject", email.subject)]

        if email.body_html:
            # HTML-mail: strip faste bredder og injicér mørk header
            full_html = self._prepare_email_html(email.body_html, header_fields)
            self.ui.textBrowser.setHtml(full_html)

        else:
            # Plain text: setPlainText + QPalette giver mørk baggrund uden CSS-problemer
            separator = "─" * 48
            lines = [f"{k}: {v}" for k, v in header_fields]
            lines += [separator, email.body]
            self.ui.textBrowser.setPlainText("\n".join(lines))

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
            "Mail sat i kø. Baggrundstråden sender den afsted.", 10000
        )

    def logout(self):
        answer = QMessageBox.question(
            self, "Log out",
            "Log out? Your saved login and locally stored mail will be deleted.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if self.send_window is not None:
            if not self.send_window.confirm_discard():
                return
            self.send_window.accept()

        # Stop baggrundstråden før vi sletter data, den bruger.
        self.new_thread.requestInterruption()
        self.statusBar().showMessage("Logging out...")
        self.new_thread.wait()

        clear_credentials()
        clear_emails()
        self.EMAILS = []
        self.startup = False
        self.ui.searchBar.clear()
        self.load_folder("Inbox", False)

        # Undgå at Qt lukker programmet, mens hovedvinduet er skjult.
        app = QApplication.instance()
        app.setQuitOnLastWindowClosed(False)
        self.hide()
        accepted = LoginDialog(self).exec() == QDialog.DialogCode.Accepted
        app.setQuitOnLastWindowClosed(True)
        if accepted:
            self.show()
            self.update_mails()
        else:
            self.close()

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
            self.statusBar().showMessage("Venter på at mail-tråden afslutter...")
            event.ignore()
        else:
            event.accept()

    def worker_finished(self):
        if self._closing:
            self.close()


def GUI():
    app = QApplication(sys.argv)
    if get_credentials() is None:
        if LoginDialog().exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    GUI()
