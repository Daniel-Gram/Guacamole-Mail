"""Form for creating or editing a contact. Saving is handled by ContactsController."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout,
)

from views import theme
from views.formatting import set_property


class ContactDialog(QDialog):
    def __init__(self, parent=None, title="New contact"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)

        heading = QLabel(title)
        heading.setObjectName("mailSubject")

        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText("Full name")
        self.email_field = QLineEdit()
        self.email_field.setPlaceholderText("name@example.com")
        self.phone_field = QLineEdit()
        self.phone_field.setPlaceholderText("Optional")
        self.notes_field = QPlainTextEdit()
        self.notes_field.setPlaceholderText("Optional notes…")
        self.notes_field.setTabChangesFocus(True)
        self.notes_field.setFixedHeight(110)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setVerticalSpacing(8)
        form.addRow("Name:", self.name_field)
        form.addRow("Email:", self.email_field)
        form.addRow("Phone:", self.phone_field)
        form.addRow("Notes:", self.notes_field)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setIcon(theme.icon("contacts", "white"))
        set_property(save, "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.name_field.setFocus()

    def prefill(self, name="", email="", phone="", notes=""):
        self.name_field.setText(name)
        self.email_field.setText(email)
        self.phone_field.setText(phone)
        self.notes_field.setPlainText(notes)
        # Start where something is still missing
        (self.email_field if name and not email else self.name_field).setFocus()

    def values(self):
        """(name, email, phone, notes), trimmed."""
        return (self.name_field.text().strip(), self.email_field.text().strip(),
                self.phone_field.text().strip(), self.notes_field.toPlainText().strip())

    def show_error(self, message):
        QMessageBox.warning(self, "Check the contact", message)
