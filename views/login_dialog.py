"""Sign-in window. Checking and saving the login is handled by LoginController."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSpinBox, QVBoxLayout,
)

from views import APP_NAME, theme
from views.formatting import set_property


class LoginDialog(QDialog):
    # user, password, IMAP host, SMTP host, SMTP port
    login_requested = Signal(str, str, str, str, int)
    address_changed = Signal(str)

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
        self.login_button.clicked.connect(self._emit_login)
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

        self.user_field.textChanged.connect(self._on_address_changed)
        for field in (self.imap_field, self.smtp_field):
            field.textEdited.connect(self._mark_servers_edited)
        self.port_field.lineEdit().textEdited.connect(self._mark_servers_edited)

    def _mark_servers_edited(self, *_):
        self._servers_edited = True

    def _on_address_changed(self, text):
        # Only suggest servers until the user types their own
        if not self._servers_edited:
            self.address_changed.emit(text)

    def _emit_login(self):
        user = self.user_field.text().strip()
        password = self.password_field.text()
        host_imap = self.imap_field.text().strip()
        host_smtp = self.smtp_field.text().strip()

        if not user or not password:
            self.show_error("Please enter your email and password.")
            return
        if not host_imap or not host_smtp:
            self.show_error("Please fill in the server settings.")
            return

        self.error_label.hide()
        self.login_requested.emit(user, password, host_imap, host_smtp, self.port_field.value())

    # --- Called by the controller ---------------------------------------
    def set_servers(self, imap, smtp, port):
        self.imap_field.setText(imap)
        self.smtp_field.setText(smtp)
        self.port_field.setValue(port)

    def show_error(self, message):
        self.error_label.setText(message)
        self.error_label.show()

    def set_busy(self, busy):
        self.login_button.setEnabled(not busy)
        self.login_button.setText("Signing in…" if busy else "Sign in")
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        else:
            QApplication.restoreOverrideCursor()
