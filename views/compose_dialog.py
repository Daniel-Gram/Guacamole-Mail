"""Window for writing a new message. Sending is handled by ComposeController."""

import os

from PySide6.QtCore import QEvent, QModelIndex, QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QStandardItem, QStandardItemModel, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QCompleter, QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from models.contacts import current_token, other_addresses, replace_current_token
from views import theme
from views.formatting import format_shortcut, human_size, is_macos, set_property


class RecipientCompleter(QObject):
    """
    Contact dropdown for an address field (To/Cc/Bcc). It suggests contacts for the address being
    typed (after the last comma) and, when one is picked, puts "Name <email>, " in its place.
    search(query, exclude) -> [(label, address)] comes from the controller, best match first.
    """

    def __init__(self, field, search, parent=None):
        super().__init__(parent)
        self.field = field
        self.search = search
        self.model = QStandardItemModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(field)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setMaxVisibleItems(8)
        self.completer.activated[QModelIndex].connect(self._insert)
        popup = self.completer.popup()
        # Styled here so it never takes the system's (possibly dark) colours
        popup.setStyleSheet(
            f"QListView {{ background: {theme.SURFACE}; color: {theme.TEXT}; border: 1px solid {theme.BORDER};"
            f" border-radius: 8px; padding: 4px; outline: none; }}"
            f"QListView::item {{ padding: 6px 8px; border-radius: 6px; color: {theme.TEXT}; }}"
            f"QListView::item:selected {{ background: {theme.FLESH}; color: {theme.TEXT}; }}"
        )
        field.textEdited.connect(self._update)
        field.installEventFilter(self)

    def _update(self, _text=None, show_all=False):
        text, cursor = self.field.text(), self.field.cursorPosition()
        token = current_token(text, cursor)
        if not token and not show_all:
            self.completer.popup().hide()
            return
        results = self.search(token, other_addresses(text, cursor))
        self.model.clear()
        for label, address in results:
            item = QStandardItem(theme.icon("contacts", theme.TEXT_MUTED), label)
            item.setData(address, Qt.ItemDataRole.UserRole)
            item.setToolTip(address)
            self.model.appendRow(item)
        if not results:
            self.completer.popup().hide()
            return
        self.completer.complete()
        popup = self.completer.popup()
        popup.setMinimumWidth(self.field.width())
        # Qt sizes the popup before the row padding above applies; fit it so short lists don't scroll
        rows = min(len(results), self.completer.maxVisibleItems())
        margins = popup.contentsMargins()
        popup.setFixedHeight(rows * popup.sizeHintForRow(0) + margins.top() + margins.bottom() + 10)
        popup.setCurrentIndex(self.model.index(0, 0))  # Enter picks the best match

    def _insert(self, index):
        address = index.data(Qt.ItemDataRole.UserRole)
        if not address:
            return
        text, cursor = replace_current_token(self.field.text(), self.field.cursorPosition(), address)
        self.field.setText(text)
        self.field.setCursorPosition(cursor)

    def eventFilter(self, obj, event):
        # Down arrow when nothing is typed yet lists all contacts
        if (obj is self.field and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down
                and not self.completer.popup().isVisible()):
            self._update(show_all=True)
            return True
        return super().eventFilter(obj, event)
from views.ui_sendWindow import Ui_Dialog


class ComposeDialog(QDialog):
    # recipient, subject, body, cc, bcc
    send_requested = Signal(str, str, str, str, str)
    save_draft_requested = Signal()
    close_requested = Signal()  # Esc or the window's close button; the controller decides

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
        self.send_button.setToolTip(f"Send ({format_shortcut('Ctrl+Enter')})")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.send_button, "primary")
        self.send_button.setAutoDefault(False)
        self.send_button.clicked.connect(self._emit_send)

        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, activated=self._emit_send)

        self.save_draft_button = QPushButton("Save draft")
        self.save_draft_button.setIcon(theme.icon("drafts"))
        self.save_draft_button.setToolTip(f"Save to Drafts and keep writing later ({format_shortcut('Ctrl+S')})")
        self.save_draft_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_draft_button.setAutoDefault(False)
        self.save_draft_button.clicked.connect(self.save_draft_requested)
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save_draft_requested.emit)
        self.ui.gridLayout.addWidget(self.save_draft_button, 3, 1, 1, 1, Qt.AlignmentFlag.AlignBottom)

        self.setup_attachments()
        self.setup_tab_order()

        self._prefilled = False
        self._initial_headers = ("", "", "", "")
        self._initial_body = ""
        self._initial_attachments = 0

    def setup_tab_order(self):
        """
        Tab follows the window top to bottom. Without this Qt uses the order the widgets were
        created in the .ui file, which jumps To -> Bcc -> Subject -> Cc.
        """
        # Tab leaves the message instead of typing a tab character (plain-text mail rarely needs one)
        self.body_field.setTabChangesFocus(True)
        order = [
            self.to_field, self.cc_field, self.bcc_field, self.subject_field, self.body_field,
            self.attachment_list, self.attach_button, self.remove_attachment_button,
            self.save_draft_button, self.send_button,
        ]
        for first, second in zip(order, order[1:]):
            QWidget.setTabOrder(first, second)

    def set_contact_search(self, search):
        """Turns on the contact dropdown for To, Cc and Bcc (search is supplied by the controller)."""
        self.completers = [RecipientCompleter(field, search, self)
                           for field in (self.to_field, self.cc_field, self.bcc_field)]

    # --- Attachments -------------------------------------------------------
    def setup_attachments(self):
        """Attach button, list of attached files and Remove, below the message body."""
        self.attach_button = QPushButton("Attach files…")
        self.attach_button.setIcon(theme.icon("attachment"))
        self.attach_button.setToolTip("Attach files (you can also drop files on the message)")
        self.attach_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.attach_button.setAutoDefault(False)
        self.attach_button.clicked.connect(self.choose_files)

        self.remove_attachment_button = QPushButton("Remove")
        self.remove_attachment_button.setAutoDefault(False)
        self.remove_attachment_button.setEnabled(False)
        self.remove_attachment_button.clicked.connect(self.remove_selected_attachments)

        self.attachment_list = QListWidget()
        self.attachment_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.attachment_list.setMaximumHeight(96)
        self.attachment_list.hide()
        self.attachment_list.itemSelectionChanged.connect(
            lambda: self.remove_attachment_button.setEnabled(bool(self.attachment_list.selectedItems())))
        QShortcut(QKeySequence.StandardKey.Delete, self.attachment_list, activated=self.remove_selected_attachments,
                  context=Qt.ShortcutContext.WidgetShortcut)
        if is_macos():
            QShortcut(QKeySequence(Qt.Key.Key_Backspace), self.attachment_list,
                      activated=self.remove_selected_attachments, context=Qt.ShortcutContext.WidgetShortcut)

        buttons = QVBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.attach_button)
        buttons.addWidget(self.remove_attachment_button)
        buttons.addStretch()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.attachment_list, 1)
        row.addLayout(buttons)
        self.remove_attachment_button.hide()
        self.ui.gridLayout.addLayout(row, 9, 0, 1, 2)

        # Files dropped on the message body are attached instead of pasted as a path
        self.setAcceptDrops(True)
        self.body_field.installEventFilter(self)
        self.body_field.viewport().installEventFilter(self)

    def choose_files(self):
        paths, _filter = QFileDialog.getOpenFileNames(self, "Attach files")
        self.add_attachment_files(paths)

    def add_attachment_files(self, paths):
        """Attaches files from disk; they are read when the message is sent."""
        for path in paths:
            if os.path.isfile(path):
                self._add_attachment_item(os.path.basename(path), os.path.getsize(path), {"path": path})

    def add_attachment_data(self, attachments):
        """Attaches files that are already in memory (e.g. the original's files when forwarding)."""
        for att in attachments:
            payload = {"filename": att["filename"], "data": att["data"], "content_type": att.get("content_type", "")}
            self._add_attachment_item(att["filename"], len(att["data"]), payload)

    def _add_attachment_item(self, name, size, payload):
        item = QListWidgetItem(theme.icon("attachment"), f"{name}   ({human_size(size)})")
        item.setData(Qt.ItemDataRole.UserRole, (payload, size))
        item.setToolTip(payload.get("path", name))
        self.attachment_list.addItem(item)
        self._update_attachment_list()

    def remove_selected_attachments(self):
        for item in self.attachment_list.selectedItems():
            self.attachment_list.takeItem(self.attachment_list.row(item))
        self._update_attachment_list()

    def _update_attachment_list(self):
        has_any = self.attachment_list.count() > 0
        self.attachment_list.setVisible(has_any)
        self.remove_attachment_button.setVisible(has_any)

    def attachments(self):
        """[{'path': ...} or {'filename', 'data', 'content_type'}] in the order shown."""
        return [self.attachment_list.item(i).data(Qt.ItemDataRole.UserRole)[0]
                for i in range(self.attachment_list.count())]

    def attachments_size(self):
        return sum(self.attachment_list.item(i).data(Qt.ItemDataRole.UserRole)[1]
                   for i in range(self.attachment_list.count()))

    @staticmethod
    def _dropped_files(event):
        mime = event.mimeData()
        if not mime.hasUrls():
            return []
        return [url.toLocalFile() for url in mime.urls() if url.isLocalFile() and os.path.isfile(url.toLocalFile())]

    def dragEnterEvent(self, event):
        if self._dropped_files(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        files = self._dropped_files(event)
        if files:
            self.add_attachment_files(files)
            event.acceptProposedAction()

    def eventFilter(self, obj, event):
        if obj in (self.body_field, self.body_field.viewport()) and event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            files = self._dropped_files(event)
            if files:
                if event.type() == QEvent.Type.Drop:
                    self.add_attachment_files(files)
                event.acceptProposedAction()
                return True
        return super().eventFilter(obj, event)

    def prefill(self, to="", subject="", body="", cc="", bcc="", title="Reply"):
        """Pre-populates fields for a reply and places the cursor above the quote."""
        self.setWindowTitle(title)
        self.to_field.setText(to)
        self.cc_field.setText(cc)
        self.bcc_field.setText(bcc)
        self.subject_field.setText(subject)
        self.body_field.setPlainText(body)
        self._prefilled = True
        self._initial_attachments = self.attachment_list.count()
        self._initial_headers = self._current_headers()
        self._initial_body = self.body_field.toPlainText()

        cursor = self.body_field.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.body_field.setTextCursor(cursor)
        if to.strip():
            self.body_field.setFocus()
        else:
            self.to_field.setFocus()

    def prefill_done(self):
        """Call after adding pre-filled attachments, so they don't count as the user's changes."""
        self._initial_attachments = self.attachment_list.count()

    def mark_saved(self):
        """The current content is saved: closing without further changes needs no question."""
        self._prefilled = True
        self._initial_headers = self._current_headers()
        self._initial_body = self.body_field.toPlainText()
        self._initial_attachments = self.attachment_list.count()

    def message_fields(self):
        """(to, subject, body, cc, bcc) as written."""
        return (self.to_field.text().strip(), self.subject_field.text().strip(), self.body_field.toPlainText(),
                self.cc_field.text().strip(), self.bcc_field.text().strip())

    def _current_headers(self):
        return (
            self.to_field.text().strip(),
            self.cc_field.text().strip(),
            self.bcc_field.text().strip(),
            self.subject_field.text().strip(),
        )

    def _emit_send(self):
        self.send_requested.emit(*self.message_fields())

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

    def warn_too_big(self, total, limit):
        QMessageBox.warning(
            self, "Attachments too large",
            f"The attachments add up to {human_size(total)}. Most mail servers only accept up to "
            f"{human_size(limit)} per message. Remove some files and try again.")

    def show_error(self, message, title="Could not send message"):
        QMessageBox.critical(self, title, message)

    def set_busy(self, busy):
        self.send_button.setEnabled(not busy)

    # --- Draft handling ----------------------------------------------------
    def has_draft(self):
        # True if the user actually wrote or changed something
        if self._prefilled:
            return (
                self._current_headers() != self._initial_headers
                or self.body_field.toPlainText() != self._initial_body
                or self.attachment_list.count() != self._initial_attachments
            )
        return (any(self._current_headers()) or bool(self.body_field.toPlainText().strip())
                or self.attachment_list.count() > 0)

    def ask_save_draft(self, allow_save=True):
        """Asks what to do with the unsent message: returns "save", "discard" or "cancel"."""
        Button = QMessageBox.StandardButton
        if not allow_save:
            # E.g. when logging out: drafts are removed with the rest of the local mail anyway
            box = QMessageBox(QMessageBox.Icon.Question, "Discard message?",
                              "Close without sending this message?", Button.Discard | Button.Cancel, self)
            box.button(Button.Discard).setText("Discard")
            box.setDefaultButton(Button.Cancel)
            return "discard" if box.exec() == Button.Discard else "cancel"
        box = QMessageBox(QMessageBox.Icon.Question, "Save draft?",
                          "This message hasn't been sent. Save it as a draft so you can finish it later?",
                          Button.Save | Button.Discard | Button.Cancel, self)
        box.button(Button.Save).setText("Save draft")
        box.button(Button.Discard).setText("Discard")
        box.setDefaultButton(Button.Save)
        box.setEscapeButton(Button.Cancel)
        answer = box.exec()
        if answer == Button.Save:
            return "save"
        return "discard" if answer == Button.Discard else "cancel"

    def reject(self):
        # Esc or the window's close button (QDialog routes both here): the controller decides,
        # asking about saving a draft first. It closes the window with accept().
        self.close_requested.emit()
