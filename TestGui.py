import sys
import html as _html
import re
from dataclasses import dataclass
from datetime import datetime

import imaplib
import socket
import ssl

from PySide6.QtCore import QSettings, QThread, Signal, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QSpinBox, QSplitter, QTableWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings

import theme
from send_animation import SendAnimation
from mailFunctions.inbox import check_for_new_email, verify_login
from SQL.database import (
    get_saved_emails, get_outbox_mails, mark_sent_mails, mark_read,
    get_credentials, save_credentials, clear_credentials, clear_emails,
)
from mailFunctions.outbox import send_email, queue_mail
from ui_mainwindow import Ui_MainWindow
from ui_sendWindow import Ui_Dialog

APP_NAME = "Guacamole Mail"
APP_VERSION = "0.1.0"

# Database folder name -> label shown in the sidebar
FOLDERS = {"Inbox": "Inbox", "Outbox": "Sent", "Spam": "Spam", "Trash": "Trash"}


@dataclass
class Email:
    id: int
    folder: str
    sender: str
    recipient: str
    cc: str
    bcc: str
    subject: str
    date: str
    body: str
    body_html: str
    read: bool
    sent: bool


def friendly_date(raw):
    """'14:32' for today, 'Nov 12' for this year, otherwise '2024-03-01'."""
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return raw or ""
    now = datetime.now()
    if when.date() == now.date():
        return when.strftime("%H:%M")
    if when.year == now.year:
        return f"{when:%b} {when.day}"
    return when.strftime("%Y-%m-%d")


def full_date(raw):
    """'Wed, Nov 11, 2026 at 19:18' for the reading pane."""
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return raw or ""
    return f"{when:%a, %b} {when.day}, {when:%Y at %H:%M}"


def set_property(widget, name, value=True):
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class MailWorker(QThread):
    """Background thread: loads saved mail, fetches new mail and sends the outbox."""

    emails = Signal(list)
    error = Signal(str)
    synced = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._refresh = False

    def refresh_now(self):
        # Skip the rest of the current wait and sync immediately
        self._refresh = True

    def publish_saved_emails(self):
        rows = get_saved_emails()
        self.emails.emit([
            Email(
                row["id"], row["folder"], row["sender"] or "", row["recipient"] or "",
                row.get("cc") or "", row.get("bcc") or "",
                row["subject"] or "", row["date_str"] or "", row["body"] or "",
                row.get("body_html") or "",
                bool(row.get("mark_read")), bool(row.get("email_sent")),
            )
            for row in rows
        ])

    def run(self):
        while not self.isInterruptionRequested():
            self._refresh = False
            try:
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not load saved mail: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                check_for_new_email()
                self.synced.emit()
            except Exception as exc:
                self.error.emit(f"Could not check for new mail: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                # Send everything waiting in the outbox
                for mail in get_outbox_mails():
                    if self.isInterruptionRequested():
                        break
                    if send_email(
                        mail["recipient"], mail["subject"], mail["body"],
                        mail.get("cc", ""), mail.get("bcc", ""),
                        mail.get("message_id") or "",
                    ):
                        mark_sent_mails(mail["id"])
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not process the outbox: {exc}")

            # Wait ~8 seconds, checking every 100 ms whether to stop or refresh early
            for _ in range(80):
                if self.isInterruptionRequested() or self._refresh:
                    break
                self.msleep(100)


class SendWindow(QDialog):
    mail_queued = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_Dialog()
        self.ui.setupUi(self)
        self.setWindowTitle("New message")
        self.resize(640, 540)

        self.to_field = self.ui.lineEdit
        self.cc_field = self.ui.lineEdit_2
        self.bcc_field = self.ui.lineEdit_3
        self.subject_field = self.ui.lineEdit_4
        self.body_field = self.ui.textEdit

        self.to_field.setPlaceholderText("recipient@example.com")
        self.cc_field.setPlaceholderText("Optional")
        self.bcc_field.setPlaceholderText("Optional")
        self.subject_field.setPlaceholderText("What is it about?")
        self.body_field.setPlaceholderText("Write your message…")
        self.body_field.setAcceptRichText(False)
        self.ui.formLayout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.ui.formLayout.setVerticalSpacing(8)

        send_button = self.ui.pushButton
        send_button.setText("Send")
        send_button.setIcon(theme.icon("send", "white"))
        send_button.setToolTip("Send (Ctrl+Enter)")
        send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(send_button, "primary")
        send_button.setAutoDefault(False)
        send_button.clicked.connect(self.queue_message)

        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self.queue_message)

    def has_draft(self):
        # True if anything has been typed into the window
        return any(field.text().strip() for field in (
            self.to_field, self.cc_field, self.bcc_field, self.subject_field
        )) or bool(self.body_field.toPlainText().strip())

    def confirm_discard(self):
        if not self.has_draft():
            return True
        return QMessageBox.question(
            self, "Discard draft?", "Close without sending this message?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Discard

    def queue_message(self):
        recipient = self.to_field.text().strip()
        cc = self.cc_field.text().strip()
        bcc = self.bcc_field.text().strip()
        subject = self.subject_field.text().strip()
        body = self.body_field.toPlainText()

        if not recipient:
            QMessageBox.warning(self, "Missing recipient", "Please enter who the message is for.")
            self.to_field.setFocus()
            return

        if not subject:
            answer = QMessageBox.question(
                self, "No subject", "Send this message without a subject?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        self.ui.pushButton.setEnabled(False)
        try:
            # Saved to the outbox; the background thread sends it (works offline too)
            if not queue_mail(recipient, subject, body, cc, bcc):
                raise RuntimeError("The message could not be saved to the outbox.")
        except Exception as exc:
            QMessageBox.critical(self, "Could not send message", str(exc))
        else:
            self.mail_queued.emit()
            self.accept()
        finally:
            self.ui.pushButton.setEnabled(True)

    def reject(self):
        if self.confirm_discard():
            super().reject()


# Known providers: domain -> (IMAP host, SMTP host, SMTP SSL port)
PROVIDERS = {
    "gmail.com": ("imap.gmail.com", "smtp.gmail.com", 465),
    "googlemail.com": ("imap.gmail.com", "smtp.gmail.com", 465),
    "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465),
}


class LoginDialog(QDialog):
    """Sign-in window. Credentials are only saved if the IMAP login succeeds."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Sign in – {APP_NAME}")
        self.setMinimumWidth(420)
        self._servers_edited = False

        logo = QLabel()
        logo.setPixmap(theme.svg_pixmap(theme.AVOCADO_LOGO, 72))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel(f"Welcome to {APP_NAME}")
        title.setObjectName("dialogTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel("Sign in with your email account to get started.")
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.user_field = QLineEdit()
        self.user_field.setPlaceholderText("you@example.com")
        self.password_field = QLineEdit()
        self.password_field.setPlaceholderText("Password or app password")
        self.password_field.setEchoMode(QLineEdit.EchoMode.Password)

        # Server settings are filled in automatically from the email address
        self.imap_field = QLineEdit()
        self.imap_field.setPlaceholderText("imap.example.com")
        self.smtp_field = QLineEdit()
        self.smtp_field.setPlaceholderText("smtp.example.com")
        self.port_field = QSpinBox()
        self.port_field.setRange(1, 65535)
        self.port_field.setValue(465)
        self.port_field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

        server_heading = QLabel("Server settings (filled in for you)")
        server_heading.setObjectName("hint")

        hint = QLabel("Tip: Gmail and Yahoo need an app password, not your normal password.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)

        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        # Keep the error's space reserved so the window never resizes
        # (resizing a dialog at runtime misbehaves on Wayland)
        policy = self.error_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.error_label.setSizePolicy(policy)
        self.error_label.setText(" \n ")
        self.error_label.hide()

        self.login_button = QPushButton("Sign in")
        set_property(self.login_button, "primary")
        self.login_button.setDefault(True)
        self.login_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_button.clicked.connect(self.try_login)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(cancel_button)
        buttons.addStretch()
        buttons.addWidget(self.login_button)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.addRow("Email", self.user_field)
        form.addRow("Password", self.password_field)
        form.addRow(server_heading)
        form.addRow("IMAP server", self.imap_field)
        form.addRow("SMTP server", self.smtp_field)
        form.addRow("SMTP port (SSL)", self.port_field)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(10)
        layout.addWidget(logo)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addSpacing(12)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self.error_label)
        layout.addSpacing(8)
        layout.addLayout(buttons)

        self.user_field.textChanged.connect(self.suggest_servers)
        for field in (self.imap_field, self.smtp_field):
            field.textEdited.connect(self.mark_servers_edited)
        self.port_field.lineEdit().textEdited.connect(self.mark_servers_edited)

    def mark_servers_edited(self, *_):
        self._servers_edited = True

    def suggest_servers(self, text):
        # Fill in the servers from the email domain, unless the user typed their own
        if self._servers_edited or "@" not in text:
            return
        domain = text.rsplit("@", 1)[1].strip().lower()
        if not domain:
            return
        imap, smtp, port = PROVIDERS.get(domain, (f"imap.{domain}", f"smtp.{domain}", 465))
        self.imap_field.setText(imap)
        self.smtp_field.setText(smtp)
        self.port_field.setValue(port)

    def show_error(self, message):
        self.error_label.setText(message)
        self.error_label.show()

    def try_login(self):
        user = self.user_field.text().strip()
        password = self.password_field.text()
        host_imap = self.imap_field.text().strip()
        host_smtp = self.smtp_field.text().strip()
        port = self.port_field.value()

        if not user or not password:
            self.show_error("Please enter your email and password.")
            return
        if not host_imap or not host_smtp:
            self.show_error("Please fill in the server settings.")
            return

        self.error_label.hide()
        self.login_button.setEnabled(False)
        self.login_button.setText("Signing in…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            verify_login(user, password, host_imap)
        except ssl.SSLCertVerificationError:
            self.show_error("The server's security certificate could not be verified. Check the IMAP server name.")
            return
        except imaplib.IMAP4.error:
            self.show_error("Wrong email or password.")
            return
        except (socket.gaierror, socket.timeout, ConnectionError, OSError):
            self.show_error(f"Could not reach {host_imap}. Check the server name and your internet connection.")
            return
        except Exception as exc:
            self.show_error(f"Sign-in failed: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.login_button.setEnabled(True)
            self.login_button.setText("Sign in")

        save_credentials(user, password, host_imap, host_smtp, port)
        self.accept()


# Qt can't show HTML larger than ~2 MB through setHtml.
MAX_HTML_BYTES = 2_000_000

MAIL_BASE_STYLE = (
    '<meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<style>'
    'html,body{background:#ffffff;}'
    'body{margin:12px;font-family:Arial,Helvetica,sans-serif;word-wrap:break-word;}'
    'img{max-width:100%;height:auto;}'
    'pre{white-space:pre-wrap;font-family:Arial,Helvetica,sans-serif;font-size:14px;'
    'line-height:1.5;color:#2B2B23;margin:0;}'
    '</style>'
)


def wrap_mail_html(body_html):
    """Adds basic styling without changing the mail's own layout."""
    head = re.search(r"<head[^>]*>", body_html, re.IGNORECASE)
    if head:
        return body_html[:head.end()] + MAIL_BASE_STYLE + body_html[head.end():]
    return "<!doctype html><html><head>" + MAIL_BASE_STYLE + "</head><body>" + body_html + "</body></html>"


def plain_text_html(text):
    return wrap_mail_html("<pre>" + _html.escape(text or "") + "</pre>")


def empty_state_html(title, subtitle):
    """Friendly placeholder page with the avocado logo."""
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        f"html,body{{height:100%;margin:0;background:#ffffff;}}"
        "body{display:flex;align-items:center;justify-content:center;"
        "font-family:Arial,Helvetica,sans-serif;text-align:center;}"
        f"h2{{color:{theme.TEXT};font-size:18px;margin:16px 0 6px;}}"
        f"p{{color:{theme.TEXT_MUTED};font-size:13px;margin:0;}}"
        "svg{width:96px;height:96px;opacity:.9;}"
        "</style></head><body><div>"
        f"{theme.AVOCADO_LOGO}<h2>{_html.escape(title)}</h2><p>{_html.escape(subtitle)}</p>"
        "</div></body></html>"
    )


class MailPage(QWebEnginePage):
    """Shows the mail, but opens clicked links in the system browser."""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def javaScriptConsoleMessage(self, *_args):
        # Mail often logs noise (e.g. blocked web fonts); keep it out of the terminal
        pass

    def createWindow(self, _type):
        # target="_blank" links: open in the system browser instead of a new window
        page = QWebEnginePage(self)
        page.urlChanged.connect(lambda url: (QDesktopServices.openUrl(url), page.deleteLater()))
        return page


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        self.EMAILS = []
        self.visible_emails = []
        self.current_folder = "Inbox"
        self.selected_id = None
        self.send_window = None
        self.worker = None
        self.send_animation = None
        self.settings = QSettings("Guacamole", "Mail")
        self._closing = False

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(900, 560)
        self.resize(1200, 760)

        self.setup_sidebar()
        self.setup_content()
        self.configure_table()
        self.setup_menus()
        self.setup_status_bar()
        self.connect_signals()
        self.load_folder("Inbox")
        self.start_worker()

    # --- Layout ------------------------------------------------------------
    def setup_sidebar(self):
        sidebar = self.ui.groupBox
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(230)
        layout = self.ui.verticalLayout
        while layout.count():
            layout.takeAt(0)  # The widgets stay alive; they are re-added below
        layout.setContentsMargins(14, 18, 14, 14)
        layout.setSpacing(4)

        # Logo and app name
        logo = QLabel()
        logo.setPixmap(theme.svg_pixmap(theme.AVOCADO_LOGO, 40))
        title = QLabel("GuacMail")
        title.setObjectName("appTitle")
        subtitle = QLabel("Fresh mail, every day")
        subtitle.setObjectName("appSubtitle")
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(title)
        names.addWidget(subtitle)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.addWidget(logo)
        brand.addLayout(names)
        brand.addStretch()
        layout.addLayout(brand)
        layout.addSpacing(18)

        # Compose button at the top, where it is easy to find
        compose = self.ui.SendMail
        compose.setText("Compose")
        compose.setIcon(theme.icon("compose", "white"))
        compose.setToolTip("Write a new message (Ctrl+N)")
        compose.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(compose, "primary")
        layout.addWidget(compose)
        layout.addSpacing(14)

        # Folder navigation
        self.folder_buttons = {
            "Inbox": (self.ui.button_inbox, "inbox"),
            "Outbox": (self.ui.button_outbox, "sent"),
            "Spam": (self.ui.button_spam, "spam"),
            "Trash": (self.ui.button_trash, "trash"),
        }
        self.folder_group = QButtonGroup(self)
        self.folder_group.setExclusive(True)
        for folder, (button, icon_name) in self.folder_buttons.items():
            button.setCheckable(True)
            button.setIcon(theme.icon(icon_name, theme.SIDEBAR_TEXT))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            set_property(button, "nav")
            self.folder_group.addButton(button)
            layout.addWidget(button)
        layout.addStretch()

        # Account and log out at the bottom
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{theme.SKIN_LIGHT};")
        layout.addWidget(line)
        layout.addSpacing(6)
        self.account_label = QLabel()
        self.account_label.setObjectName("accountLabel")
        self.account_label.setWordWrap(True)
        layout.addWidget(self.account_label)
        self.logout_button = QPushButton("Log out")
        self.logout_button.setIcon(theme.icon("logout", theme.SIDEBAR_TEXT))
        self.logout_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.logout_button, "nav")
        layout.addWidget(self.logout_button)
        self.update_account_label()

    def setup_content(self):
        content = self.ui.groupBox_2
        content.setObjectName("content")
        grid = self.ui.gridLayout
        for widget in (self.ui.searchBar, self.ui.tableWidget, self.ui.textBrowser):
            grid.removeWidget(widget)
        self.ui.textBrowser.deleteLater()  # Replaced by a real browser engine below
        grid.setContentsMargins(0, 0, 0, 0)

        self.ui.horizontalLayout.setContentsMargins(12, 12, 12, 8)
        self.ui.horizontalLayout.setSpacing(12)

        # Left: search + mail list
        search = self.ui.searchBar
        search.setObjectName("searchBar")
        search.setClearButtonEnabled(True)
        search.setPlaceholderText("Search mail…  (Ctrl+F)")
        search.addAction(theme.icon("search", theme.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition)
        list_panel = QWidget()
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(10)
        list_layout.addWidget(search)
        list_layout.addWidget(self.ui.tableWidget, 1)

        # Right: reading pane with header card + mail view
        pane = QFrame()
        pane.setObjectName("readingPane")
        pane_layout = QVBoxLayout(pane)
        pane_layout.setContentsMargins(1, 1, 1, 1)
        pane_layout.setSpacing(0)

        self.mail_header = QFrame()
        self.mail_header.setObjectName("mailHeader")
        header_layout = QVBoxLayout(self.mail_header)
        header_layout.setContentsMargins(20, 16, 20, 14)
        header_layout.setSpacing(6)
        self.mail_subject = QLabel()
        self.mail_subject.setObjectName("mailSubject")
        self.mail_subject.setWordWrap(True)
        self.mail_subject.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.mail_meta = QLabel()
        self.mail_meta.setObjectName("mailMeta")
        self.mail_meta.setWordWrap(True)
        self.mail_meta.setTextFormat(Qt.TextFormat.RichText)
        self.mail_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        header_layout.addWidget(self.mail_subject)
        header_layout.addWidget(self.mail_meta)
        self.mail_header.hide()

        self.mail_view = QWebEngineView()
        self.mail_view.setPage(MailPage(self.mail_view))
        settings = self.mail_view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)

        pane_layout.addWidget(self.mail_header)
        pane_layout.addWidget(self.mail_view, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(12)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(list_panel)
        splitter.addWidget(pane)
        list_panel.setMinimumWidth(300)
        pane.setMinimumWidth(320)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([420, 620])
        grid.addWidget(splitter, 0, 0)

    def configure_table(self):
        table = self.ui.tableWidget
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["From", "Subject", "Date"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setSortingEnabled(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(40)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table.setColumnWidth(0, 140)
        self.unread_icon = theme.dot_icon(theme.AVOCADO)
        self.read_icon = theme.dot_icon("transparent")

    def setup_menus(self):
        file_menu = self.ui.menuFile
        self.compose_action = QAction(theme.icon("compose"), "New message", self)
        self.compose_action.setShortcut(QKeySequence.StandardKey.New)
        self.refresh_action = QAction(theme.icon("refresh"), "Check for new mail", self)
        self.refresh_action.setShortcuts([QKeySequence("F5"), QKeySequence("Ctrl+R")])
        self.ui.actionLogout.setText("Log out")
        self.ui.actionLogout.setIcon(theme.icon("logout"))
        exit_action = QAction("Quit", self)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        exit_action.triggered.connect(self.close)

        self.animation_action = QAction("Play send animation", self, checkable=True)
        self.animation_action.setChecked(self.settings.value("play_send_animation", True, type=bool))
        self.animation_action.toggled.connect(
            lambda on: self.settings.setValue("play_send_animation", on)
        )

        file_menu.addAction(self.compose_action)
        file_menu.addAction(self.refresh_action)
        file_menu.addSeparator()
        file_menu.addAction(self.animation_action)
        file_menu.addSeparator()
        file_menu.addAction(self.ui.actionLogout)
        file_menu.addAction(exit_action)

        help_menu = self.ui.menuSettings
        help_menu.setTitle("Help")
        help_menu.addAction("Keyboard shortcuts", self.show_shortcuts)
        help_menu.addAction(f"About {APP_NAME}", self.show_about)

        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.focus_search)

    def setup_status_bar(self):
        self.sync_label = QLabel("Connecting…")
        self.statusBar().addPermanentWidget(self.sync_label)
        self.statusBar().setSizeGripEnabled(False)

    def connect_signals(self):
        for folder, (button, _icon) in self.folder_buttons.items():
            button.clicked.connect(lambda _checked=False, f=folder: self.load_folder(f))
        self.ui.SendMail.clicked.connect(self.open_send_window)
        self.compose_action.triggered.connect(self.open_send_window)
        self.refresh_action.triggered.connect(self.refresh_now)
        self.ui.actionLogout.triggered.connect(self.logout)
        self.logout_button.clicked.connect(self.logout)
        self.ui.searchBar.textChanged.connect(lambda _text: self.load_folder(self.current_folder))
        self.ui.tableWidget.itemSelectionChanged.connect(self.show_selected_email)

    # --- Background sync ---------------------------------------------------
    def start_worker(self):
        self.worker = MailWorker(self)
        self.worker.emails.connect(self.on_emails_loaded)
        self.worker.error.connect(self.show_sync_error)
        self.worker.synced.connect(self.on_synced)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def refresh_now(self):
        if self.worker is not None:
            self.worker.refresh_now()
            self.sync_label.setText("Checking for new mail…")

    def on_emails_loaded(self, emails):
        if self._closing:
            return
        self.EMAILS = emails
        self.load_folder(self.current_folder)

    def on_synced(self):
        self.sync_label.setText(f"Up to date · last checked {datetime.now():%H:%M}")

    def show_sync_error(self, message):
        if not self._closing:
            self.sync_label.setText("Offline – will retry")
            self.statusBar().showMessage(message, 10000)

    # --- Mail list ---------------------------------------------------------
    def update_folder_counts(self):
        unread = sum(1 for e in self.EMAILS if e.folder == "Inbox" and not e.read)
        pending = sum(1 for e in self.EMAILS if e.folder == "Outbox" and not e.sent)
        for folder, (button, _icon) in self.folder_buttons.items():
            label = FOLDERS[folder]
            count = unread if folder == "Inbox" else pending if folder == "Outbox" else 0
            button.setText(f"{label}   {count}" if count else label)

    def load_folder(self, folder):
        table = self.ui.tableWidget
        if folder != self.current_folder:
            self.selected_id = None
        self.current_folder = folder
        self.folder_buttons[folder][0].setChecked(True)

        query = self.ui.searchBar.text().strip().casefold()
        self.visible_emails = [
            email for email in self.EMAILS
            if email.folder == folder and (
                not query or query in "\n".join((
                    email.sender, email.recipient, email.subject, email.date, email.body
                )).casefold()
            )
        ]

        # Block signals so show_selected_email isn't triggered while rebuilding
        blocked = table.blockSignals(True)
        try:
            table.clearSelection()
            table.clearContents()
            table.setRowCount(len(self.visible_emails))
            table.setHorizontalHeaderLabels(["To" if folder == "Outbox" else "From", "Subject", "Date"])
            for row, email in enumerate(self.visible_emails):
                self.fill_row(row, email)
            ids = [email.id for email in self.visible_emails]
            if self.selected_id in ids:
                row = ids.index(self.selected_id)
                table.setCurrentCell(row, 0)
                table.selectRow(row)
        finally:
            table.blockSignals(blocked)

        self.update_folder_counts()
        self.show_selected_email()

    def fill_row(self, row, email):
        table = self.ui.tableWidget
        outbox = email.folder == "Outbox"
        who = email.recipient if outbox else email.sender
        # Show only the name part of "Name <address>"
        name = re.sub(r"\s*<[^>]*>\s*$", "", who).strip().strip('"') or who
        if outbox:
            date = friendly_date(email.date) if email.sent else "Sending…"
        else:
            date = friendly_date(email.date)
        unread = email.folder == "Inbox" and not email.read

        font = QFont(table.font())
        font.setBold(unread)
        values = (name, email.subject or "(no subject)", date)
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setFont(font)
            item.setToolTip(who if col == 0 else value)
            if col == 0:
                item.setIcon(self.unread_icon if unread else self.read_icon)
            if col == 2:
                item.setForeground(QColor(theme.TEXT if unread else theme.TEXT_MUTED))
            table.setItem(row, col, item)

    # --- Reading pane ------------------------------------------------------
    def show_empty_state(self):
        self.mail_header.hide()
        if self.visible_emails:
            title, subtitle = "Select an email to read", "Pick a message from the list on the left."
        elif self.ui.searchBar.text().strip():
            title, subtitle = "No matches", "Try a different search."
        else:
            title, subtitle = "Nothing here yet", f"Your {FOLDERS[self.current_folder].lower()} folder is empty."
        self.mail_view.setHtml(empty_state_html(title, subtitle), QUrl("about:blank"))

    def show_selected_email(self):
        rows = self.ui.tableWidget.selectionModel().selectedRows()
        if not rows or not 0 <= rows[0].row() < len(self.visible_emails):
            self.selected_id = None
            self.show_empty_state()
            return
        row = rows[0].row()
        email = self.visible_emails[row]
        self.selected_id = email.id

        # Opening a mail marks it as read
        if email.folder == "Inbox" and not email.read:
            try:
                mark_read(email.id)
                email.read = True
                self.fill_row(row, email)
                self.update_folder_counts()
            except Exception as exc:
                self.statusBar().showMessage(f"Could not mark as read: {exc}", 5000)

        def field(label, value):
            return (f'<span style="color:{theme.TEXT_MUTED};">{label}</span>&nbsp; '
                    f'<span style="color:{theme.TEXT};">{_html.escape(value)}</span>')

        meta = [field("From", email.sender), field("To", email.recipient)]
        if email.cc:
            meta.append(field("Cc", email.cc))
        if email.bcc:
            meta.append(field("Bcc", email.bcc))
        meta.append(field("Date", full_date(email.date)))

        body_html = email.body_html or ""
        too_big = len(body_html.encode("utf-8", "ignore")) > MAX_HTML_BYTES
        if too_big:
            meta.append(f'<span style="color:{theme.PIT};">This message is too large to show '
                        'with formatting, so it is shown as plain text.</span>')

        self.mail_subject.setText(email.subject or "(no subject)")
        self.mail_meta.setText("<br>".join(meta))
        self.mail_header.show()

        if body_html and not too_big:
            page_html = wrap_mail_html(body_html)
        else:
            page_html = plain_text_html(email.body)
        self.mail_view.setHtml(page_html, QUrl("about:blank"))

    def focus_search(self):
        self.ui.searchBar.setFocus()
        self.ui.searchBar.selectAll()

    # --- Compose -----------------------------------------------------------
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
        self.statusBar().showMessage("Message queued – it will be sent in a moment.", 8000)
        self.refresh_now()
        if self.animation_action.isChecked():
            self.play_send_animation()

    def play_send_animation(self):
        # Guac folds the mail and bats it away with a tortilla chip
        if self.send_animation is not None:
            try:
                self.send_animation.finish()
            except RuntimeError:
                pass  # Already deleted by Qt
        anim = SendAnimation(self)
        anim.destroyed.connect(lambda _obj=None, a=anim: self._forget_animation(a))
        self.send_animation = anim
        anim.start()

    def _forget_animation(self, anim):
        if self.send_animation is anim:
            self.send_animation = None

    # --- Account -----------------------------------------------------------
    def update_account_label(self):
        creds = get_credentials()
        self.account_label.setText(f"Signed in as\n{creds['mail_user']}" if creds else "")

    def logout(self):
        answer = QMessageBox.question(
            self, "Log out",
            "Log out? Your saved login and the mail stored on this computer will be removed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if self.send_window is not None:
            if not self.send_window.confirm_discard():
                return
            self.send_window.accept()

        # Stop the background thread before deleting the data it uses
        self.worker.requestInterruption()
        self.statusBar().showMessage("Logging out…")
        self.worker.wait()

        clear_credentials()
        clear_emails()
        self.EMAILS = []
        self.selected_id = None
        self.ui.searchBar.clear()
        self.load_folder("Inbox")
        self.statusBar().clearMessage()
        self.sync_label.setText("Signed out")

        # Keep Qt from quitting while the main window is hidden
        app = QApplication.instance()
        app.setQuitOnLastWindowClosed(False)
        self.hide()
        accepted = LoginDialog(self).exec() == QDialog.DialogCode.Accepted
        app.setQuitOnLastWindowClosed(True)
        if accepted:
            self.update_account_label()
            self.sync_label.setText("Connecting…")
            self.show()
            self.start_worker()
        else:
            self.close()

    # --- Help --------------------------------------------------------------
    def show_shortcuts(self):
        rows = [
            ("Ctrl+N", "New message"),
            ("Ctrl+Enter", "Send (in the message window)"),
            ("F5 / Ctrl+R", "Check for new mail"),
            ("Ctrl+F", "Search"),
            ("↑ / ↓", "Move through the mail list"),
            ("Ctrl+Q", "Quit"),
        ]
        table = "".join(f"<tr><td><b>{k}</b></td><td style='padding-left:16px'>{v}</td></tr>" for k, v in rows)
        QMessageBox.information(self, "Keyboard shortcuts", f"<table>{table}</table>")

    def show_about(self):
        box = QMessageBox(self)
        box.setWindowTitle(f"About {APP_NAME}")
        box.setIconPixmap(theme.svg_pixmap(theme.AVOCADO_LOGO, 64))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"<h3 style='margin:0'>{APP_NAME}</h3>"
            f"<p style='color:{theme.TEXT_MUTED}'>Version {APP_VERSION}</p>"
            "<p>A simple, fresh email client built with love and Python. 🥑</p>"
        )
        box.exec()

    # --- Closing -----------------------------------------------------------
    def closeEvent(self, event):
        if not self._closing:
            if self.send_window is not None and not self.send_window.confirm_discard():
                event.ignore()
                return
            self._closing = True
            if self.send_window is not None:
                self.send_window.accept()
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            self.setEnabled(False)
            self.statusBar().showMessage("Finishing up…")
            event.ignore()
        else:
            event.accept()

    def worker_finished(self):
        if self._closing:
            self.close()


def GUI():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(theme.svg_icon(theme.AVOCADO_LOGO))
    app.setStyleSheet(theme.APP_STYLESHEET)
    if get_credentials() is None:
        if LoginDialog().exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    GUI()
