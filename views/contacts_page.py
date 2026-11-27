"""The contacts page: a searchable list on the left and the selected contact on the right.

Like the main window it only shows what ContactsController hands it and reports what the user
does through signals; it never touches the database.
"""

import html as _html

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from views import theme
from views.formatting import set_property


class ContactsPage(QWidget):
    search_changed = Signal(str)
    selection_changed = Signal()
    new_requested = Signal()
    edit_requested = Signal()
    delete_requested = Signal()
    compose_requested = Signal()
    menu_requested = Signal(int, QPoint)  # Row and global position of a right-click

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Left: search, New contact and the list
        self.search = QLineEdit()
        self.search.setObjectName("searchBar")
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search contacts…")
        self.search.addAction(theme.icon("search", theme.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition)
        self.new_button = QPushButton("New contact")
        self.new_button.setIcon(theme.icon("plus", "white"))
        self.new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.new_button, "primary")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.search, 1)
        top.addWidget(self.new_button)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Name", "Email", "Phone"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(0, 150)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        list_panel = QWidget()
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(10)
        list_layout.addLayout(top)
        list_layout.addWidget(self.table, 1)

        # Right: details card, or a friendly empty state
        pane = QFrame()
        pane.setObjectName("readingPane")
        pane_layout = QVBoxLayout(pane)
        pane_layout.setContentsMargins(1, 1, 1, 1)
        self.details_stack = QStackedWidget()
        pane_layout.addWidget(self.details_stack)

        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        logo = QLabel()
        logo.setPixmap(theme.svg_pixmap(theme.AVOCADO_LOGO, 88))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title = QLabel()
        self.empty_title.setObjectName("mailSubject")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_subtitle = QLabel()
        self.empty_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_subtitle.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        for w in (logo, self.empty_title, self.empty_subtitle):
            empty_layout.addWidget(w)
        empty_layout.addStretch()

        card = QWidget()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 20, 24, 20)
        card_layout.setSpacing(10)
        self.name_label = QLabel()
        self.name_label.setObjectName("mailSubject")
        self.name_label.setWordWrap(True)
        self.name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fields_label = QLabel()
        self.fields_label.setObjectName("mailMeta")
        self.fields_label.setTextFormat(Qt.TextFormat.RichText)
        self.fields_label.setWordWrap(True)
        self.fields_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.compose_button = QPushButton("New mail")
        self.compose_button.setIcon(theme.icon("compose", "white"))
        set_property(self.compose_button, "primary")
        self.edit_button = QPushButton("Edit")
        self.edit_button.setIcon(theme.icon("compose"))
        self.delete_button = QPushButton("Delete")
        self.delete_button.setIcon(theme.icon("trash", theme.TOMATO))
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for b in (self.compose_button, self.edit_button, self.delete_button):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(b)
        buttons.addStretch()

        card_layout.addWidget(self.name_label)
        card_layout.addWidget(self.fields_label)
        card_layout.addSpacing(6)
        card_layout.addLayout(buttons)
        card_layout.addStretch()

        self.details_stack.addWidget(empty)
        self.details_stack.addWidget(card)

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
        layout.addWidget(splitter)

        self.search.textChanged.connect(self.search_changed)
        self.new_button.clicked.connect(self.new_requested)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(lambda _index: self.edit_requested.emit())
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        self.compose_button.clicked.connect(self.compose_requested)
        self.edit_button.clicked.connect(self.edit_requested)
        self.delete_button.clicked.connect(self.delete_requested)

    # --- List --------------------------------------------------------------
    def show_contacts(self, contacts, selected_id=None):
        """Rebuilds the list and re-selects selected_id if it is still there."""
        blocked = self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            self.table.setRowCount(len(contacts))
            for row, contact in enumerate(contacts):
                values = (contact.display_name, contact.email, contact.phone)
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    if col == 0:
                        item.setIcon(theme.icon("contacts", theme.TEXT_MUTED))
                    else:
                        item.setForeground(QColor(theme.TEXT_MUTED))
                    self.table.setItem(row, col, item)
            ids = [contact.id for contact in contacts]
            if selected_id in ids:
                row = ids.index(selected_id)
                self.table.setCurrentCell(row, 0)
                self.table.selectRow(row)
        finally:
            self.table.blockSignals(blocked)

    def selected_row(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def select_row(self, row):
        self.table.selectRow(row)

    def clear_search(self):
        self.search.clear()

    def focus_search(self):
        self.search.setFocus()

    def _on_context_menu(self, pos):
        index = self.table.indexAt(pos)
        if index.isValid():
            self.table.selectRow(index.row())  # Show which contact the menu is for
            self.menu_requested.emit(index.row(), self.table.viewport().mapToGlobal(pos))

    def show_contact_menu(self, global_pos, contact):
        """Right-click menu for a contact. Returns "compose", "edit", "delete" or None."""
        menu = QMenu(self)
        compose = menu.addAction(theme.icon("compose"), "New mail")
        compose.setEnabled(bool(contact.email))
        menu.addAction(theme.icon("compose"), "Edit…").setData("edit")
        menu.addSeparator()
        menu.addAction(theme.icon("trash", theme.TOMATO), "Delete…").setData("delete")
        compose.setData("compose")
        chosen = menu.exec(global_pos)
        menu.deleteLater()
        return chosen.data() if chosen is not None else None

    # --- Details -----------------------------------------------------------
    def show_details(self, contact):
        dash = f'<span style="color:{theme.TEXT_MUTED};">—</span>'

        def row(label, value_html):
            return (f'<tr><td style="color:{theme.TEXT_MUTED};padding:3px 14px 3px 0;vertical-align:top;">'
                    f'{label}</td><td style="color:{theme.TEXT};padding:3px 0;">{value_html or dash}</td></tr>')

        rows = (row("Email", _html.escape(contact.email))
                + row("Phone", _html.escape(contact.phone))
                + row("Notes", _html.escape(contact.notes).replace("\n", "<br>")))
        self.name_label.setText(contact.display_name)
        self.fields_label.setText(f"<table>{rows}</table>")
        self.compose_button.setEnabled(bool(contact.email))
        self.compose_button.setToolTip("" if contact.email else "This contact has no email address")
        self.details_stack.setCurrentIndex(1)

    def show_empty(self, title, subtitle):
        self.empty_title.setText(title)
        self.empty_subtitle.setText(subtitle)
        self.details_stack.setCurrentIndex(0)

    def confirm_delete(self, contact):
        box = QMessageBox(QMessageBox.Icon.Question, "Delete contact",
                          f"Delete {contact.display_name} from your contacts?",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.button(QMessageBox.StandardButton.Yes).setText("Delete")
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

