"""Window for writing a new message. Sending is handled by ComposeController."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QDialog, QMessageBox

from views import theme
from views.formatting import set_property
from views.ui_sendWindow import Ui_Dialog


class ComposeDialog(QDialog):
    # recipient, subject, body, cc, bcc
    send_requested = Signal(str, str, str, str, str)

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

        self.send_button = self.ui.pushButton
        self.send_button.setText("Send")
        self.send_button.setIcon(theme.icon("send", "white"))
        self.send_button.setToolTip("Send (Ctrl+Enter)")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.send_button, "primary")
        self.send_button.setAutoDefault(False)
        self.send_button.clicked.connect(self._emit_send)

        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self._emit_send)

        self._prefilled = False
        self._initial_headers = ("", "", "", "")
        self._initial_body = ""

    def prefill(self, to="", subject="", body="", cc="", bcc="", title="Reply"):
        """Pre-populates fields for a reply and places the cursor above the quote."""
        self.setWindowTitle(title)
        self.to_field.setText(to)
        self.cc_field.setText(cc)
        self.bcc_field.setText(bcc)
        self.subject_field.setText(subject)
        self.body_field.setPlainText(body)
        self._prefilled = True
        self._initial_headers = self._current_headers()
        self._initial_body = self.body_field.toPlainText()

        cursor = self.body_field.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.body_field.setTextCursor(cursor)
        if to.strip():
            self.body_field.setFocus()
        else:
            self.to_field.setFocus()

    def _current_headers(self):
        return (
            self.to_field.text().strip(),
            self.cc_field.text().strip(),
            self.bcc_field.text().strip(),
            self.subject_field.text().strip(),
        )

    def _emit_send(self):
        self.send_requested.emit(
            self.to_field.text().strip(),
            self.subject_field.text().strip(),
            self.body_field.toPlainText(),
            self.cc_field.text().strip(),
            self.bcc_field.text().strip(),
        )

    # --- Feedback the controller asks for --------------------------------
    def warn_missing_recipient(self):
        QMessageBox.warning(self, "Missing recipient", "Please enter who the message is for.")
        self.to_field.setFocus()

    def ask_send_without_subject(self):
        return QMessageBox.question(
            self, "No subject", "Send this message without a subject?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def show_error(self, message):
        QMessageBox.critical(self, "Could not send message", message)

    def set_busy(self, busy):
        self.send_button.setEnabled(not busy)

    # --- Draft handling ----------------------------------------------------
    def has_draft(self):
        # True if the user actually wrote or changed something
        if self._prefilled:
            return (
                self._current_headers() != self._initial_headers
                or self.body_field.toPlainText() != self._initial_body
            )
        return any(self._current_headers()) or bool(self.body_field.toPlainText().strip())

    def confirm_discard(self):
        if not self.has_draft():
            return True
        return QMessageBox.question(
            self, "Discard draft?", "Close without sending this message?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Discard

    def reject(self):
        if self.confirm_discard():
            super().reject()
