"""The main window: sidebar, mail list and reading pane.

The window only shows what MainController hands it and reports what the user
does through signals; it never touches the database or the network.
"""

import html as _html
import os
from datetime import date, timedelta
from email.utils import getaddresses

from PySide6.QtCore import (
    QAbstractTableModel, QDate, QEvent, QItemSelectionModel, QModelIndex, QPoint, QSettings, QStandardPaths, Qt,
    QTimer, QUrl, Signal,
)
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QCursor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPushButton,
    QScrollArea, QSplitter, QStackedWidget, QTableView, QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from models.search import DATE_PRESETS, SCOPE_OPTIONS, SORT_OPTIONS, SearchFilter

from views import APP_NAME, APP_VERSION, theme
from views.formatting import format_shortcut, friendly_date, full_date, human_size, is_macos, set_property
from views.mail_html import empty_state_html, inline_images, plain_text_html, too_big_for_html, wrap_mail_html
from views.contacts_page import ContactsPage
from views.send_animation import SendAnimation
from views.ui_mainwindow import Ui_MainWindow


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


class MailTableModel(QAbstractTableModel):
    """Virtual table model for the mail list: Qt only queries cells visible in the viewport."""

    def __init__(self, base_font: QFont, unread_icon, read_icon, attachment_icon, parent=None):
        super().__init__(parent)
        self._emails = []
        self._headers = ["From", "Subject", "Date"]
        self._regular_font = QFont(base_font)
        self._regular_font.setBold(False)
        self._bold_font = QFont(base_font)
        self._bold_font.setBold(True)
        self._text_color = QColor(theme.TEXT)
        self._muted_color = QColor(theme.TEXT_MUTED)
        self._unread_icon = unread_icon
        self._read_icon = read_icon
        self._attachment_icon = attachment_icon

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._emails)

    def columnCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return 3

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(self._headers):
                return self._headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if not 0 <= row < len(self._emails):
            return None
        email = self._emails[row]
        col = index.column()
        unread = email.is_unread

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return email.display_name or ("(no recipient)" if email.is_draft else "")
            if col == 1:
                return email.subject or "(no subject)"
            if col == 2:
                if email.is_outgoing and not email.is_draft and not email.sent:
                    return "Sending…"
                return friendly_date(email.date)
        elif role == Qt.ItemDataRole.FontRole:
            return self._bold_font if unread else self._regular_font
        elif role == Qt.ItemDataRole.DecorationRole:
            if col == 0:
                return self._unread_icon if unread else self._read_icon
            if col == 1 and email.attachment_count:
                return self._attachment_icon
        elif role == Qt.ItemDataRole.ForegroundRole:
            if col == 2:
                return self._text_color if unread else self._muted_color
        elif role == Qt.ItemDataRole.ToolTipRole:
            if col == 0:
                return email.correspondent
            if col == 1:
                subj = email.subject or "(no subject)"
                if email.attachment_count:
                    return f"{subj}  ·  {email.attachment_count} attachment(s)"
                return subj
            if col == 2:
                if email.is_outgoing and not email.is_draft and not email.sent:
                    return "Sending…"
                return friendly_date(email.date)
        return None

    def set_emails(self, emails, folder):
        first_header = "To" if folder in ("Outbox", "Drafts") else "From"
        header_changed = first_header != self._headers[0]
        self.beginResetModel()
        self._emails = list(emails)
        self._headers[0] = first_header
        self.endResetModel()
        if header_changed:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 0)

    def update_row(self, row, email):
        if 0 <= row < len(self._emails):
            self._emails[row] = email
            self.dataChanged.emit(self.index(row, 0), self.index(row, 2))


class MainWindow(QMainWindow):
    folder_selected = Signal(str)
    create_folder_requested = Signal()
    contacts_requested = Signal()      # The Contacts entry in the sidebar
    new_contact_requested = Signal()   # Its "+" button
    rename_folder_requested = Signal(str)
    delete_folder_requested = Signal(str)
    search_changed = Signal(str)
    filters_changed = Signal(object)  # SearchFilter
    selection_changed = Signal()
    mail_menu_requested = Signal(int, QPoint)  # Row and global position of a right-click
    trash_requested = Signal()  # Delete key in the mail list
    empty_trash_requested = Signal()
    attachment_requested = Signal(int, str)  # Attachment id, "open" or "save"
    edit_draft_requested = Signal()  # "Edit draft" button, or double-click on a draft
    row_activated = Signal(int)  # Double-click / Enter on a row
    compose_requested = Signal()
    reply_requested = Signal(bool)
    forward_requested = Signal()
    refresh_requested = Signal()
    spam_settings_requested = Signal()
    logout_requested = Signal()
    close_requested = Signal()

    def __init__(self, folder_labels):
        super().__init__()
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        self.folder_labels = folder_labels
        self.custom_folder_buttons = {}
        self._my_folders_expanded = True
        self.send_animation = None
        self.settings = QSettings("Guacamole", "Mail")
        self._close_allowed = False
        self._shown_folder = None
        self._shown_ids = []
        self._shown_mail_key = None
        self._updating_table = False

        # Debounces free-text search/filter typing so rapid keystrokes don't re-filter on every character
        self._filter_debounce = QTimer(self)
        self._filter_debounce.setSingleShot(True)
        self._filter_debounce.setInterval(120)
        self._filter_debounce.timeout.connect(self._emit_filters)

        self.setWindowTitle(APP_NAME)
        # Tall enough for the sidebar with My Folders expanded (at least two folders visible)
        self.setMinimumSize(900, 620)
        self.resize(1200, 760)

        self.setup_sidebar()
        self.setup_content()
        self.configure_table()
        self.setup_menus()
        self.setup_status_bar()
        self.connect_signals()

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
        compose.setToolTip(f"Write a new message ({format_shortcut('Ctrl+N')})")
        compose.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(compose, "primary")
        layout.addWidget(compose)
        layout.addSpacing(14)

        # Folder navigation (Drafts has no button in the .ui file, so it is made here)
        self.drafts_button = QPushButton("Drafts")
        self.folder_buttons = {
            "Inbox": (self.ui.button_inbox, "inbox"),
            "Drafts": (self.drafts_button, "drafts"),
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

        # User-created folders live under the "My Folders" root folder
        layout.addSpacing(10)
        my_folders_row = QHBoxLayout()
        my_folders_row.setContentsMargins(0, 0, 0, 0)
        my_folders_row.setSpacing(2)
        self.my_folders_toggle = QPushButton("My Folders")
        self.my_folders_toggle.setIcon(theme.icon("chevron_down", theme.SIDEBAR_MUTED))
        self.my_folders_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.my_folders_toggle.setToolTip("Show or hide My Folders")
        set_property(self.my_folders_toggle, "navRoot")
        self.my_folders_toggle.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.my_folders_toggle.customContextMenuRequested.connect(self._on_my_folders_menu)
        self.my_folders_toggle.clicked.connect(self._toggle_my_folders)

        self.new_folder_button = QPushButton()
        self.new_folder_button.setIcon(theme.icon("plus", theme.SIDEBAR_MUTED))
        self.new_folder_button.setToolTip("Create new folder in My Folders")
        self.new_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.new_folder_button, "navIcon")

        my_folders_row.addWidget(self.my_folders_toggle, 1)
        my_folders_row.addWidget(self.new_folder_button)
        layout.addLayout(my_folders_row)

        self.custom_folders_area = QScrollArea()
        self.custom_folders_area.setObjectName("folderScroll")
        self.custom_folders_area.setWidgetResizable(True)
        self.custom_folders_area.setFrameShape(QFrame.Shape.NoFrame)
        self.custom_folders_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        custom_container = QWidget()
        self.custom_folders_layout = QVBoxLayout(custom_container)
        self.custom_folders_layout.setContentsMargins(0, 0, 0, 0)
        self.custom_folders_layout.setSpacing(2)
        self.custom_folders_layout.addStretch()
        self.custom_folders_area.setWidget(custom_container)
        self.custom_folders_area.setMinimumHeight(68)  # Two folder rows; more scroll
        layout.addWidget(self.custom_folders_area, 1)
        # Takes the spare height while My Folders is collapsed. Without it the hidden folder list
        # leaves nothing that can grow, so Qt spreads the space over the logo, buttons and gaps,
        # and expanding the list again squeezes everything back together.
        layout.addStretch(0)
        self._collapsed_spacer_index = layout.count() - 1

        # Contacts: opens the contacts page in the main area
        contacts_row = QHBoxLayout()
        contacts_row.setContentsMargins(0, 0, 0, 0)
        contacts_row.setSpacing(2)
        self.contacts_button = QPushButton("Contacts")
        self.contacts_button.setCheckable(True)
        self.contacts_button.setIcon(theme.icon("contacts", theme.SIDEBAR_TEXT))
        self.contacts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.contacts_button.setToolTip("Your contacts")
        set_property(self.contacts_button, "nav")
        self.folder_group.addButton(self.contacts_button)  # Selecting it unchecks the folders
        self.new_contact_button = QPushButton()
        self.new_contact_button.setIcon(theme.icon("plus", theme.SIDEBAR_MUTED))
        self.new_contact_button.setToolTip("New contact")
        self.new_contact_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.new_contact_button, "navIcon")
        contacts_row.addWidget(self.contacts_button, 1)
        contacts_row.addWidget(self.new_contact_button)
        layout.addSpacing(4)
        layout.addLayout(contacts_row)
        layout.addSpacing(6)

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

    def setup_content(self):
        content = self.ui.groupBox_2
        content.setObjectName("content")
        grid = self.ui.gridLayout
        for widget in (self.ui.searchBar, self.ui.tableWidget, self.ui.textBrowser):
            grid.removeWidget(widget)
        self.ui.tableWidget.deleteLater()  # Replaced by a virtual QTableView below for 2,000+ mail speed
        self.ui.textBrowser.deleteLater()  # Replaced by a real browser engine below
        self.mail_table = QTableView()
        grid.setContentsMargins(0, 0, 0, 0)

        self.ui.horizontalLayout.setContentsMargins(12, 12, 12, 8)
        self.ui.horizontalLayout.setSpacing(12)

        # Left: search + filters + mail list
        search = self.ui.searchBar
        search.setObjectName("searchBar")
        search.setClearButtonEnabled(True)
        search.setPlaceholderText(f"Search mail…  ({format_shortcut('Ctrl+F')})")
        search.setToolTip(
            "Search sender, subject, body, attachments, or use operators:\n"
            "from:  to:  subject:  after:YYYY-MM-DD  before:  date:  has:attachment  is:unread  in:all  -exclude"
        )
        search.addAction(theme.icon("search", theme.TEXT_MUTED), QLineEdit.ActionPosition.LeadingPosition)
        list_panel = QWidget()
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(8)

        # Collapsible filter toggle right next to the search bar
        self.filter_button = QPushButton("Filters")
        self.filter_button.setObjectName("filterToggle")
        self.filter_button.setCheckable(True)
        self.filter_button.setIcon(theme.icon("filter", theme.TEXT))
        self.filter_button.setToolTip("Filter by date, sender, unread status, attachments, or sort order")
        self.filter_button.setCursor(Qt.CursorShape.PointingHandCursor)

        # "Empty Trash" sits next to the search bar and is only shown in the Trash folder
        self.empty_trash_button = QPushButton("Empty Trash")
        self.empty_trash_button.setIcon(theme.icon("trash", theme.TOMATO))
        self.empty_trash_button.setToolTip("Delete everything in Trash permanently")
        self.empty_trash_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_trash_button.hide()

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        top_row.addWidget(search, 1)
        top_row.addWidget(self.filter_button)
        top_row.addWidget(self.empty_trash_button)
        list_layout.addLayout(top_row)

        # Collapsible filter card (hidden until the user clicks "Filters")
        self._build_filter_panel()
        list_layout.addWidget(self.filter_panel)

        # Slim summary strip shown whenever search text or filters are active
        self.filter_bar = QWidget()
        bar_layout = QHBoxLayout(self.filter_bar)
        bar_layout.setContentsMargins(4, 0, 4, 0)
        bar_layout.setSpacing(8)
        self.filter_summary_label = QLabel()
        self.filter_summary_label.setObjectName("filterSummary")
        self.filter_summary_label.setWordWrap(True)
        self.clear_filters_button = QPushButton("Clear")
        self.clear_filters_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.clear_filters_button, "link")
        bar_layout.addWidget(self.filter_summary_label, 1)
        bar_layout.addWidget(self.clear_filters_button, 0, Qt.AlignmentFlag.AlignRight)
        self.filter_bar.hide()
        list_layout.addWidget(self.filter_bar)

        list_layout.addWidget(self.mail_table, 1)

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

        self.reply_button = QPushButton("Reply")
        self.reply_button.setIcon(theme.icon("reply", theme.TEXT))
        self.reply_button.setToolTip(f"Reply ({format_shortcut('Ctrl+Shift+R')})")
        self.reply_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self.reply_all_button = QPushButton("Reply all")
        self.reply_all_button.setIcon(theme.icon("reply_all", theme.TEXT))
        self.reply_all_button.setToolTip(f"Reply all ({format_shortcut('Ctrl+Alt+R')})")
        self.reply_all_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self.forward_button = QPushButton("Forward")
        self.forward_button.setIcon(theme.icon("forward", theme.TEXT))
        self.forward_button.setToolTip(f"Forward ({format_shortcut('Ctrl+Shift+F')})")
        self.forward_button.setCursor(Qt.CursorShape.PointingHandCursor)

        subject_row = QHBoxLayout()
        subject_row.setContentsMargins(0, 0, 0, 0)
        subject_row.setSpacing(8)
        subject_row.addWidget(self.mail_subject, 1)
        subject_row.addWidget(self.reply_button, 0, Qt.AlignmentFlag.AlignTop)
        subject_row.addWidget(self.reply_all_button, 0, Qt.AlignmentFlag.AlignTop)
        subject_row.addWidget(self.forward_button, 0, Qt.AlignmentFlag.AlignTop)

        # Shown instead of Reply/Forward when a draft is open
        self.edit_draft_button = QPushButton("Edit draft")
        self.edit_draft_button.setIcon(theme.icon("compose", "white"))
        self.edit_draft_button.setToolTip("Continue writing this message (or double-click it in the list)")
        self.edit_draft_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.edit_draft_button, "primary")
        self.edit_draft_button.hide()
        subject_row.addWidget(self.edit_draft_button, 0, Qt.AlignmentFlag.AlignTop)

        self.mail_meta = QLabel()
        self.mail_meta.setObjectName("mailMeta")
        self.mail_meta.setWordWrap(True)
        self.mail_meta.setTextFormat(Qt.TextFormat.RichText)
        self.mail_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # Received files, as links: click one for Open / Save as…
        self.mail_attachments = QLabel()
        self.mail_attachments.setObjectName("mailAttachments")
        self.mail_attachments.setWordWrap(True)
        self.mail_attachments.setTextFormat(Qt.TextFormat.RichText)
        self.mail_attachments.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                                      | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.mail_attachments.linkActivated.connect(self._on_attachment_link)
        self.mail_attachments.hide()
        header_layout.addLayout(subject_row)
        header_layout.addWidget(self.mail_meta)
        header_layout.addWidget(self.mail_attachments)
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
        # Page 0: mail (list + reading pane), page 1: contacts
        self.contacts_page = ContactsPage()
        self.pages = QStackedWidget()
        self.pages.addWidget(splitter)
        self.pages.addWidget(self.contacts_page)
        grid.addWidget(self.pages, 0, 0)

    def configure_table(self):
        table = self.mail_table
        self.unread_icon = theme.dot_icon(theme.AVOCADO)
        self.read_icon = theme.dot_icon("transparent")
        self.attachment_icon = theme.icon("attachment", theme.TEXT_MUTED)
        self.mail_model = MailTableModel(
            table.font(), self.unread_icon, self.read_icon, self.attachment_icon, table
        )
        table.setModel(self.mail_model)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setSortingEnabled(False)
        vheader = table.verticalHeader()
        vheader.setVisible(False)
        # Fixed row height lets Qt calculate scrollbar geometry in O(1) without measuring thousands of rows
        vheader.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vheader.setDefaultSectionSize(40)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(0, 140)
        table.setColumnWidth(2, 82)

        # Right-click menu on mails. The right-click itself must not select (and so open and
        # mark as read) the mail, so the press is swallowed in eventFilter.
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_table_context_menu)
        table.viewport().installEventFilter(self)
        table.installEventFilter(self)
        QShortcut(QKeySequence.StandardKey.Delete, table, activated=self.trash_requested.emit,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        if is_macos():
            # MacBook's Delete key (⌫) sends Backspace rather than Forward Delete
            QShortcut(QKeySequence(Qt.Key.Key_Backspace), table, activated=self.trash_requested.emit,
                      context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def setup_menus(self):
        file_menu = self.ui.menuFile
        self.compose_action = QAction(theme.icon("compose"), "New message", self)
        self.compose_action.setShortcut(QKeySequence.StandardKey.New)
        self.reply_action = QAction(theme.icon("reply"), "Reply", self)
        self.reply_action.setShortcut(QKeySequence("Ctrl+Shift+R"))
        self.reply_action.setEnabled(False)
        self.reply_all_action = QAction(theme.icon("reply_all"), "Reply all", self)
        self.reply_all_action.setShortcut(QKeySequence("Ctrl+Alt+R"))
        self.reply_all_action.setEnabled(False)
        self.forward_action = QAction(theme.icon("forward"), "Forward", self)
        self.forward_action.setShortcut(QKeySequence("Ctrl+Shift+F"))
        self.forward_action.setEnabled(False)
        self.refresh_action = QAction(theme.icon("refresh"), "Check for new mail", self)
        refresh_keys = [QKeySequence("Ctrl+R"), QKeySequence("F5")] if is_macos() else [QKeySequence("F5"), QKeySequence("Ctrl+R")]
        self.refresh_action.setShortcuts(refresh_keys)
        self.new_folder_action = QAction(theme.icon("folder_plus"), "New folder…", self)
        self.new_folder_action.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.spam_settings_action = QAction(theme.icon("spam"), "Spam filter…", self)
        self.spam_settings_action.triggered.connect(self.spam_settings_requested)
        self.ui.actionLogout.setText("Log out")
        self.ui.actionLogout.setIcon(theme.icon("logout"))
        exit_action = QAction("Quit", self)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        exit_action.triggered.connect(self.close)

        # A view preference, remembered between runs
        self.animation_action = QAction("Play send animation", self, checkable=True)
        self.animation_action.setChecked(self.settings.value("play_send_animation", True, type=bool))
        self.animation_action.toggled.connect(
            lambda on: self.settings.setValue("play_send_animation", on)
        )

        file_menu.addAction(self.compose_action)
        file_menu.addAction(self.reply_action)
        file_menu.addAction(self.reply_all_action)
        file_menu.addAction(self.forward_action)
        file_menu.addAction(self.refresh_action)
        file_menu.addAction(self.new_folder_action)
        file_menu.addAction(self.spam_settings_action)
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
            button.clicked.connect(lambda _checked=False, f=folder: self.folder_selected.emit(f))
        self.ui.SendMail.clicked.connect(self.compose_requested)
        self.compose_action.triggered.connect(self.compose_requested)
        self.reply_button.clicked.connect(lambda: self.reply_requested.emit(False))
        self.reply_all_button.clicked.connect(lambda: self.reply_requested.emit(True))
        self.forward_button.clicked.connect(self.forward_requested)
        self.reply_action.triggered.connect(lambda: self.reply_requested.emit(False))
        self.reply_all_action.triggered.connect(lambda: self.reply_requested.emit(True))
        self.forward_action.triggered.connect(self.forward_requested)
        self.refresh_action.triggered.connect(self.refresh_requested)
        self.new_folder_button.clicked.connect(self.create_folder_requested)
        self.new_folder_action.triggered.connect(self.create_folder_requested)
        self.ui.actionLogout.triggered.connect(self.logout_requested)
        self.logout_button.clicked.connect(self.logout_requested)
        self.ui.searchBar.textChanged.connect(self._on_search_bar_changed)
        self.ui.searchBar.returnPressed.connect(self._emit_filters_now)
        self.filter_button.toggled.connect(self.filter_panel.setVisible)
        self.clear_filters_button.clicked.connect(self.clear_search)
        self.filter_reset_button.clicked.connect(self.clear_search)
        self.filter_unread.toggled.connect(self._emit_filters_now)
        self.filter_attachments.toggled.connect(self._emit_filters_now)
        self.filter_date_preset.currentIndexChanged.connect(self._on_date_preset_changed)
        self.filter_from_enabled.toggled.connect(self._on_custom_date_toggled)
        self.filter_to_enabled.toggled.connect(self._on_custom_date_toggled)
        self.filter_date_from.dateChanged.connect(self._emit_filters_now)
        self.filter_date_to.dateChanged.connect(self._emit_filters_now)
        self.filter_sender.textChanged.connect(self._schedule_filters)
        self.filter_sender.returnPressed.connect(self._emit_filters_now)
        self.filter_subject.textChanged.connect(self._schedule_filters)
        self.filter_subject.returnPressed.connect(self._emit_filters_now)
        self.filter_scope.currentIndexChanged.connect(self._emit_filters_now)
        self.filter_sort.currentIndexChanged.connect(self._emit_filters_now)
        self.mail_table.selectionModel().selectionChanged.connect(self._on_table_selection_changed)
        self.empty_trash_button.clicked.connect(self.empty_trash_requested)
        self.edit_draft_button.clicked.connect(self.edit_draft_requested)
        self.contacts_button.clicked.connect(self.contacts_requested)
        self.new_contact_button.clicked.connect(self.new_contact_requested)
        self.mail_table.doubleClicked.connect(lambda index: self.row_activated.emit(index.row()))

    # --- Folders ("My Folders") ------------------------------------------
    def _button_for_folder(self, folder):
        if folder in self.folder_buttons:
            return self.folder_buttons[folder][0]
        return self.custom_folder_buttons.get(folder)

    def _toggle_my_folders(self):
        self._set_my_folders_expanded(not self._my_folders_expanded)

    def _set_my_folders_expanded(self, expanded):
        self._my_folders_expanded = bool(expanded)
        icon_name = "chevron_down" if self._my_folders_expanded else "chevron_right"
        self.my_folders_toggle.setIcon(theme.icon(icon_name, theme.SIDEBAR_MUTED))
        self.custom_folders_area.setVisible(self._my_folders_expanded)
        self.ui.verticalLayout.setStretch(self._collapsed_spacer_index, 0 if self._my_folders_expanded else 1)

    def set_custom_folders(self, folders, current_folder="Inbox"):
        """Rebuilds the user-created folders under the My Folders root folder."""
        for button in self.custom_folder_buttons.values():
            self.folder_group.removeButton(button)
        self.custom_folder_buttons.clear()
        while self.custom_folders_layout.count() > 1:  # Keep the trailing stretch
            item = self.custom_folders_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for folder in folders:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(2)

            btn = QPushButton(folder)
            btn.setCheckable(True)
            btn.setIcon(theme.icon("folder", theme.SIDEBAR_TEXT))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(folder)
            set_property(btn, "navSub")
            self.folder_group.addButton(btn)
            btn.clicked.connect(lambda _checked=False, f=folder: self.folder_selected.emit(f))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda pos, f=folder, b=btn: self._on_custom_folder_menu(f, b.mapToGlobal(pos))
            )

            more_btn = QPushButton()
            more_btn.setIcon(theme.icon("more", theme.SIDEBAR_MUTED))
            more_btn.setToolTip(f"Rename or delete {folder}")
            more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            set_property(more_btn, "navIcon")
            more_btn.clicked.connect(
                lambda _checked=False, f=folder, mb=more_btn: self._on_custom_folder_menu(
                    f, mb.mapToGlobal(QPoint(0, mb.height()))
                )
            )

            row_layout.addWidget(btn, 1)
            row_layout.addWidget(more_btn)
            self.custom_folders_layout.insertWidget(self.custom_folders_layout.count() - 1, row)
            self.custom_folder_buttons[folder] = btn

        active = self._button_for_folder(current_folder)
        if active is not None:
            if current_folder in self.custom_folder_buttons:
                self._set_my_folders_expanded(True)
            active.setChecked(True)

    def _on_my_folders_menu(self, pos):
        menu = QMenu(self)
        new_action = menu.addAction(theme.icon("folder_plus"), "New folder…")
        chosen = menu.exec(self.my_folders_toggle.mapToGlobal(pos))
        menu.deleteLater()
        if chosen is new_action:
            self.create_folder_requested.emit()

    def _on_custom_folder_menu(self, folder, global_pos):
        menu = QMenu(self)
        rename_action = menu.addAction(theme.icon("edit"), "Rename folder…")
        delete_action = menu.addAction(theme.icon("trash", theme.TOMATO), "Delete folder…")
        chosen = menu.exec(global_pos)
        menu.deleteLater()
        if chosen is rename_action:
            self.rename_folder_requested.emit(folder)
        elif chosen is delete_action:
            self.delete_folder_requested.emit(folder)

    def ask_folder_name(self, title, label, initial=""):
        text, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, initial)
        return text if ok else None

    def confirm_delete_folder(self, folder, email_count):
        if email_count:
            noun = "message" if email_count == 1 else "messages"
            detail = f"The {email_count} {noun} inside will be moved to Trash."
        else:
            detail = "This empty folder will be removed."
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "Delete folder",
            f'Delete folder "{folder}"?\n\n{detail}',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            self,
        )
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.button(QMessageBox.StandardButton.Yes).setText("Delete folder")
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def show_folder_error(self, title, message):
        QMessageBox.warning(self, title, message)

    # --- Mail list ---------------------------------------------------------
    # --- Pages -------------------------------------------------------------
    def show_mail_page(self):
        self.pages.setCurrentIndex(0)

    def show_contacts_page(self):
        self.contacts_button.setChecked(True)
        self.pages.setCurrentIndex(1)

    def contacts_page_shown(self):
        return self.pages.currentIndex() == 1

    def _on_table_selection_changed(self, *_args):
        if not self._updating_table:
            self.selection_changed.emit()

    def show_emails(self, emails, folder, selected_id=None):
        """Updates the virtual mail list while preserving vertical scroll position and selection."""
        table = self.mail_table
        btn = self._button_for_folder(folder)
        # The background sync also calls this; don't steal the highlight from Contacts
        if btn is not None and not self.contacts_page_shown():
            if folder in self.custom_folder_buttons:
                self._set_my_folders_expanded(True)
            btn.setChecked(True)

        same_folder = folder == self._shown_folder
        vscroll = table.verticalScrollBar()
        saved_scroll = vscroll.value() if same_folder else 0

        # Remember the top visible email so arriving mail above the viewport doesn't shift what the user is looking at
        anchor_id = None
        anchor_old_row = -1
        if same_folder and saved_scroll > 0 and self._shown_ids:
            top_row = table.rowAt(0)
            if 0 <= top_row < len(self._shown_ids):
                anchor_id = self._shown_ids[top_row]
                anchor_old_row = top_row

        ids = [email.id for email in emails]
        id_to_row = {mail_id: idx for idx, mail_id in enumerate(ids)}

        # Suppress selection signals and intermediate paints so the table updates in one clean frame
        self._updating_table = True
        table.setUpdatesEnabled(False)
        try:
            self.mail_model.set_emails(emails, folder)
            sel = table.selectionModel()
            sel.clearSelection()
            if selected_id in id_to_row:
                row = id_to_row[selected_id]
                idx = self.mail_model.index(row, 0)
                # Set selection without calling scrollTo(), so background refreshes never yank the scrollbar
                sel.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
                sel.select(
                    idx,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
                )
        finally:
            table.setUpdatesEnabled(True)
            self._updating_table = False

        target_scroll = saved_scroll
        if anchor_id is not None and anchor_id in id_to_row:
            delta = id_to_row[anchor_id] - anchor_old_row
            if delta:
                step = (1 if table.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerItem
                        else table.verticalHeader().defaultSectionSize())
                target_scroll = max(0, saved_scroll + delta * step)
        vscroll.setValue(min(target_scroll, vscroll.maximum()))

        self._shown_folder = folder
        self._shown_ids = ids

    def update_row(self, row, email):
        self.mail_model.update_row(row, email)

    def eventFilter(self, obj, event):
        table = self.mail_table
        if (obj is table.viewport() and event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.RightButton):
            return True  # Keep the selection; the context menu still opens
        if (obj is table and event.type() == QEvent.Type.ContextMenu
                and event.reason() == QContextMenuEvent.Reason.Keyboard):
            # Menu key: open the menu for the selected mail, next to its row
            row = self.selected_row()
            if row is not None:
                rect = table.visualRect(self.mail_model.index(row, 1))
                self.mail_menu_requested.emit(row, table.viewport().mapToGlobal(rect.center()))
            return True
        return super().eventFilter(obj, event)

    def _on_table_context_menu(self, pos):
        table = self.mail_table
        index = table.indexAt(pos)
        if index.isValid():
            self.mail_menu_requested.emit(index.row(), table.viewport().mapToGlobal(pos))

    def show_mail_menu(self, global_pos, email, target_folders, can_delete=False, contact_item=None,
                       spam_item=None):
        """
        Shows the right-click menu for one mail and returns what the user picked:
        ("read", bool), ("move", folder), ("copy", folder), ("delete", None), ("contact", None),
        ("spam", None), ("not_spam", None) or None.
        contact_item: ("add", name) or ("edit", name) for the sender/recipient, or None.
        spam_item: "spam" (offer "Mark as spam"), "not_spam" (offer "Not spam") or None.
        """
        menu = QMenu(self)
        if not email.is_outgoing:
            if email.read:
                menu.addAction("Mark as unread").setData(("read", False))
            else:
                menu.addAction("Mark as read").setData(("read", True))
            menu.addSeparator()

        if "Trash" in target_folders:
            trash = menu.addAction(theme.icon("trash"), "Move to Trash")
            trash.setData(("move", "Trash"))
            trash.setShortcut(QKeySequence.StandardKey.Delete)  # Only shown as a hint here
        if can_delete:
            delete = menu.addAction(theme.icon("trash", theme.TOMATO), "Delete permanently…")
            delete.setData(("delete", None))
            delete.setShortcut(QKeySequence.StandardKey.Delete)
        if spam_item == "spam":
            menu.addAction(theme.icon("spam"), "Mark as spam…").setData(("spam", None))
        elif spam_item == "not_spam":
            menu.addAction(theme.icon("inbox"), "Not spam…").setData(("not_spam", None))
        builtin_targets = [f for f in target_folders if f in self.folder_buttons]
        custom_targets = [f for f in target_folders if f not in self.folder_buttons]
        for title, kind in (("Move to", "move"), ("Copy to", "copy")):
            submenu = menu.addMenu(title)
            for folder in builtin_targets:
                icon_name = self.folder_buttons[folder][1]
                submenu.addAction(theme.icon(icon_name), self.folder_labels[folder]).setData((kind, folder))
            if builtin_targets and custom_targets:
                submenu.addSeparator()
            if custom_targets:
                my_folders_menu = submenu.addMenu(theme.icon("folder"), "My Folders")
                for folder in custom_targets:
                    my_folders_menu.addAction(theme.icon("folder"), folder).setData((kind, folder))
            submenu.setEnabled(bool(target_folders))

        if contact_item is not None:
            kind, who = contact_item
            menu.addSeparator()
            text = f"Add “{who}” to contacts…" if kind == "add" else f"Edit contact “{who}”…"
            menu.addAction(theme.icon("contacts"), text).setData(("contact", None))

        chosen = menu.exec(global_pos)
        menu.deleteLater()
        return chosen.data() if chosen is not None else None

    def ask_spam_choice(self, kind, sender_addr):
        """
        After "Mark as spam" (kind "spam") or "Not spam" (kind "not_spam"): also block/allow the sender?
        Returns "move", "sender", "domain" or None (cancelled).
        """
        domain = sender_addr.rpartition("@")[2] if "@" in sender_addr else ""
        if kind == "spam":
            box = QMessageBox(QMessageBox.Icon.Question, "Mark as spam",
                              "Move this mail to Spam?\n\nYou can also block the sender, so their future "
                              "mail (and mail already in your Inbox) goes straight to Spam.", parent=self)
            options = [("move", "Just move it")]
            if sender_addr:
                options.append(("sender", f"Block {sender_addr}"))
            if domain:
                options.append(("domain", f"Block all of @{domain}"))
        else:
            box = QMessageBox(QMessageBox.Icon.Question, "Not spam",
                              "Move this mail back to the Inbox?\n\nYou can also always allow the sender, so "
                              "their mail never goes to Spam.", parent=self)
            options = [("move", "Just move it")]
            if sender_addr:
                options.append(("sender", f"Always allow {sender_addr}"))
        box.setTextFormat(Qt.TextFormat.PlainText)
        buttons = {box.addButton(text, QMessageBox.ButtonRole.AcceptRole): key for key, text in options}
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(next(b for b, k in buttons.items() if k == ("sender" if sender_addr else "move")))
        box.setEscapeButton(cancel)
        box.exec()
        return buttons.get(box.clickedButton())

    def set_empty_trash(self, visible, enabled):
        self.empty_trash_button.setVisible(visible)
        self.empty_trash_button.setEnabled(enabled)

    def confirm_empty_trash(self, count):
        noun = "message" if count == 1 else "messages"
        box = QMessageBox(QMessageBox.Icon.Warning, "Empty Trash",
                          f"Permanently delete all {count} {noun} in Trash?\n\n"
                          "They are also deleted from your mail server and can't be recovered.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.button(QMessageBox.StandardButton.Yes).setText("Empty Trash")
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def confirm_delete(self, subject):
        box = QMessageBox(QMessageBox.Icon.Warning, "Delete permanently",
                          f"Delete \u201c{subject or '(no subject)'}\u201d permanently?\n\n"
                          "This also deletes it from your mail server and can't be undone.",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setTextFormat(Qt.TextFormat.PlainText)  # The subject is not HTML
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def selected_row(self):
        """Index of the selected row, or None."""
        rows = self.mail_table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def set_folder_counts(self, counts):
        for folder, (button, _icon) in self.folder_buttons.items():
            label = self.folder_labels[folder]
            count = counts.get(folder, 0)
            button.setText(f"{label}   {count}" if count else label)
        for folder, button in self.custom_folder_buttons.items():
            count = counts.get(folder, 0)
            button.setText(f"{folder}   {count}" if count else folder)

    def search_text(self):
        return self.ui.searchBar.text()

    def _build_filter_panel(self):
        """Builds the collapsible search-filters card placed under the search bar."""
        self.filter_panel = QFrame()
        self.filter_panel.setObjectName("filterPanel")
        layout = QVBoxLayout(self.filter_panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Row 1: quick toggle chips
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.filter_unread = QPushButton("Unread")
        self.filter_unread.setCheckable(True)
        self.filter_unread.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.filter_unread, "chip")

        self.filter_attachments = QPushButton("Has attachments")
        self.filter_attachments.setCheckable(True)
        self.filter_attachments.setIcon(theme.icon("attachment", theme.TEXT_MUTED))
        self.filter_attachments.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.filter_attachments, "chip")

        self.filter_reset_button = QPushButton("Reset")
        self.filter_reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        set_property(self.filter_reset_button, "link")

        chips.addWidget(self.filter_unread)
        chips.addWidget(self.filter_attachments)
        chips.addStretch()
        chips.addWidget(self.filter_reset_button)
        layout.addLayout(chips)

        # Structured filter fields
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Date row: preset dropdown + optional custom From/To pickers directly below it
        date_box = QWidget()
        date_layout = QVBoxLayout(date_box)
        date_layout.setContentsMargins(0, 0, 0, 0)
        date_layout.setSpacing(6)

        self.filter_date_preset = QComboBox()
        for key, label in DATE_PRESETS:
            self.filter_date_preset.addItem(label, key)
        date_layout.addWidget(self.filter_date_preset)

        self.custom_date_widget = QWidget()
        custom_layout = QVBoxLayout(self.custom_date_widget)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.setSpacing(4)
        today = date.today()
        month_ago = today - timedelta(days=30)

        from_row = QHBoxLayout()
        from_row.setContentsMargins(0, 0, 0, 0)
        from_row.setSpacing(6)
        self.filter_from_enabled = QCheckBox("From")
        self.filter_from_enabled.setChecked(True)
        self.filter_from_enabled.setFixedWidth(54)
        self.filter_date_from = QDateEdit(QDate(month_ago.year, month_ago.month, month_ago.day))
        self.filter_date_from.setCalendarPopup(True)
        self.filter_date_from.setDisplayFormat("yyyy-MM-dd")
        from_row.addWidget(self.filter_from_enabled)
        from_row.addWidget(self.filter_date_from, 1)

        to_row = QHBoxLayout()
        to_row.setContentsMargins(0, 0, 0, 0)
        to_row.setSpacing(6)
        self.filter_to_enabled = QCheckBox("To")
        self.filter_to_enabled.setChecked(True)
        self.filter_to_enabled.setFixedWidth(54)
        self.filter_date_to = QDateEdit(QDate(today.year, today.month, today.day))
        self.filter_date_to.setCalendarPopup(True)
        self.filter_date_to.setDisplayFormat("yyyy-MM-dd")
        to_row.addWidget(self.filter_to_enabled)
        to_row.addWidget(self.filter_date_to, 1)

        custom_layout.addLayout(from_row)
        custom_layout.addLayout(to_row)
        self.custom_date_widget.hide()
        date_layout.addWidget(self.custom_date_widget)
        form.addRow("Date", date_box)

        self.filter_sender = QLineEdit()
        self.filter_sender.setClearButtonEnabled(True)
        self.filter_sender.setPlaceholderText("Name or email address…")
        form.addRow("From", self.filter_sender)

        self.filter_subject = QLineEdit()
        self.filter_subject.setClearButtonEnabled(True)
        self.filter_subject.setPlaceholderText("Words in subject…")
        form.addRow("Subject", self.filter_subject)

        # Scope & Sort on one row
        scope_sort = QWidget()
        ss_layout = QHBoxLayout(scope_sort)
        ss_layout.setContentsMargins(0, 0, 0, 0)
        ss_layout.setSpacing(6)
        self.filter_scope = QComboBox()
        for key, label in SCOPE_OPTIONS:
            self.filter_scope.addItem(label, key)
        self.filter_sort = QComboBox()
        for key, label in SORT_OPTIONS:
            self.filter_sort.addItem(label, key)
        ss_layout.addWidget(self.filter_scope, 1)
        ss_layout.addWidget(self.filter_sort, 1)
        form.addRow("Show", scope_sort)

        layout.addLayout(form)
        self.filter_panel.hide()

    def _on_search_bar_changed(self, text):
        self.search_changed.emit(text)
        self._schedule_filters()

    def _schedule_filters(self, *_args):
        """Debounces rapid typing in search/filter text fields before running a search."""
        self._filter_debounce.start()

    def _emit_filters_now(self, *_args):
        """Applies filter changes immediately (checkboxes, dropdowns, Enter, Clear)."""
        self._filter_debounce.stop()
        self._emit_filters()

    def _on_date_preset_changed(self):
        is_custom = self.filter_date_preset.currentData() == "custom"
        self.custom_date_widget.setVisible(is_custom)
        self._emit_filters_now()

    def _on_custom_date_toggled(self):
        self.filter_date_from.setEnabled(self.filter_from_enabled.isChecked())
        self.filter_date_to.setEnabled(self.filter_to_enabled.isChecked())
        self._emit_filters_now()

    def _emit_filters(self, *_args):
        self.filters_changed.emit(self.current_filters())

    def current_filters(self) -> SearchFilter:
        preset = self.filter_date_preset.currentData() or "any"
        date_from = None
        date_to = None
        if preset == "custom":
            if self.filter_from_enabled.isChecked():
                qf = self.filter_date_from.date()
                date_from = date(qf.year(), qf.month(), qf.day())
            if self.filter_to_enabled.isChecked():
                qt = self.filter_date_to.date()
                date_to = date(qt.year(), qt.month(), qt.day())
        return SearchFilter(
            query=self.ui.searchBar.text(),
            sender=self.filter_sender.text(),
            subject=self.filter_subject.text(),
            unread_only=self.filter_unread.isChecked(),
            has_attachment=self.filter_attachments.isChecked(),
            date_preset=preset,
            date_from=date_from,
            date_to=date_to,
            scope=self.filter_scope.currentData() or "folder",
            sort=self.filter_sort.currentData() or "newest",
        )

    def set_filter_summary(self, match_count: int, total_count: int, filters: SearchFilter):
        active_count = filters.active_filter_count()
        self.filter_button.setText(f"Filters ({active_count})" if active_count else "Filters")
        set_property(self.filter_button, "active", active_count > 0)

        has_any = bool(filters.query.strip()) or active_count > 0
        self.filter_bar.setVisible(has_any)
        if not has_any:
            return
        noun = "match" if match_count == 1 else "matches"
        parts = [f"{match_count} {noun}"]
        parts.extend(filters.summary_parts())
        self.filter_summary_label.setText(" · ".join(parts))

    def clear_search(self):
        widgets = (
            self.ui.searchBar, self.filter_unread, self.filter_attachments, self.filter_date_preset,
            self.filter_from_enabled, self.filter_to_enabled, self.filter_date_from, self.filter_date_to,
            self.filter_sender, self.filter_subject, self.filter_scope, self.filter_sort,
        )
        prev = [w.blockSignals(True) for w in widgets]
        try:
            self.ui.searchBar.clear()
            self.filter_unread.setChecked(False)
            self.filter_attachments.setChecked(False)
            self.filter_date_preset.setCurrentIndex(0)
            self.filter_from_enabled.setChecked(True)
            self.filter_to_enabled.setChecked(True)
            self.filter_date_from.setEnabled(True)
            self.filter_date_to.setEnabled(True)
            self.custom_date_widget.hide()
            self.filter_sender.clear()
            self.filter_subject.clear()
            self.filter_scope.setCurrentIndex(0)
            self.filter_sort.setCurrentIndex(0)
        finally:
            for w, was in zip(widgets, prev):
                w.blockSignals(was)
        self._emit_filters_now()

    def focus_search(self):
        self.ui.searchBar.setFocus()
        self.ui.searchBar.selectAll()

    # --- Reading pane ------------------------------------------------------
    def show_empty_state(self, title, subtitle):
        self.mail_header.hide()
        self._show_attachments([])
        self.reply_action.setEnabled(False)
        self.reply_all_action.setEnabled(False)
        self.forward_action.setEnabled(False)
        key = ("empty", title, subtitle)
        if key != self._shown_mail_key:
            self._shown_mail_key = key
            self.mail_view.setHtml(empty_state_html(title, subtitle), QUrl("about:blank"))

    def _show_attachments(self, attachments):
        files = [a for a in attachments if not a.get("inline")]
        if not files:
            self.mail_attachments.hide()
            self.mail_attachments.clear()
            return
        links = []
        for att in files:
            links.append(
                f'<a href="att:{att["id"]}" style="color:{theme.AVOCADO};text-decoration:none;">'
                f'📎&nbsp;{_html.escape(att["filename"])}</a>'
                f'<span style="color:{theme.TEXT_MUTED};">&nbsp;({human_size(att["size"])})</span>'
            )
        self.mail_attachments.setText("&nbsp;&nbsp;&nbsp; ".join(links))
        self.mail_attachments.show()

    def _on_attachment_link(self, href):
        if not href.startswith("att:"):
            return
        attachment_id = int(href[4:])
        menu = QMenu(self)
        open_action = menu.addAction("Open")
        save_action = menu.addAction("Save as…")
        chosen = menu.exec(QCursor.pos())
        menu.deleteLater()
        if chosen is open_action:
            self.attachment_requested.emit(attachment_id, "open")
        elif chosen is save_action:
            self.attachment_requested.emit(attachment_id, "save")

    def ask_save_path(self, filename):
        """Asks where to save an attachment. Returns the path, or "" if cancelled."""
        start = os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation), filename)
        path, _filter = QFileDialog.getSaveFileName(self, "Save attachment", start)
        return path

    def open_file(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def show_email(self, email, attachments=(), inline=()):
        """attachments: details of the mail's files; inline: images (with data) drawn inside the HTML."""
        def field(label, value):
            return (f'<span style="color:{theme.TEXT_MUTED};">{label}</span>&nbsp; '
                    f'<span style="color:{theme.TEXT};">{_html.escape(value)}</span>')

        meta = [field("From", email.sender), field("To", email.recipient)]
        if email.cc:
            meta.append(field("Cc", email.cc))
        if email.bcc:
            meta.append(field("Bcc", email.bcc))
        meta.append(field("Date", full_date(email.date)))
        if email.is_spam:
            why = f": {_html.escape(email.spam_reason)}" if email.spam_reason else ""
            meta.append(f'<span style="color:{theme.TOMATO};">Marked as spam{why}. '
                        'Right-click the mail and choose “Not spam” if this is wrong.</span>')

        too_big = too_big_for_html(email.body_html)
        if too_big:
            meta.append(f'<span style="color:{theme.PIT};">This message is too large to show '
                        'with formatting, so it is shown as plain text.</span>')

        self.mail_subject.setText(email.subject or "(no subject)")
        self.mail_meta.setText("<br>".join(meta))
        has_target = bool(email.correspondent.strip())
        addrs = {addr.strip().casefold() for _n, addr in getaddresses([email.recipient, email.cc]) if addr.strip()}
        has_extra_recipients = len(addrs) > 1 or bool(email.cc.strip())
        self.reply_button.setEnabled(has_target)
        self.reply_action.setEnabled(has_target)
        self.reply_all_button.setVisible(has_extra_recipients)
        self.reply_all_button.setEnabled(has_target and has_extra_recipients)
        self.reply_all_action.setEnabled(has_target and has_extra_recipients)
        self.forward_button.setEnabled(True)
        self.forward_action.setEnabled(True)
        # A draft is edited, not replied to
        for button in (self.reply_button, self.forward_button):
            button.setVisible(not email.is_draft)
        if email.is_draft:
            self.reply_all_button.setVisible(False)
            for action in (self.reply_action, self.reply_all_action, self.forward_action):
                action.setEnabled(False)
        self.edit_draft_button.setVisible(email.is_draft)
        self.mail_header.show()

        self._show_attachments(attachments)

        body_key = ("mail", email.id, email.body, email.body_html,
                    tuple((a["id"], a["size"]) for a in attachments))
        if body_key != self._shown_mail_key:
            self._shown_mail_key = body_key
            if email.body_html and not too_big:
                page_html = wrap_mail_html(inline_images(email.body_html, inline))
                if too_big_for_html(page_html):
                    page_html = wrap_mail_html(email.body_html)  # Too big with the images: show without
            else:
                page_html = plain_text_html(email.body)
            self.mail_view.setHtml(page_html, QUrl("about:blank"))

    # --- Status and account ------------------------------------------------
    def set_sync_status(self, text):
        self.sync_label.setText(text)

    def show_status(self, message, timeout_ms=0):
        self.statusBar().showMessage(message, timeout_ms)

    def clear_status(self):
        self.statusBar().clearMessage()

    def set_account(self, user):
        self.account_label.setText(f"Signed in as\n{user}" if user else "")

    def confirm_logout(self):
        return QMessageBox.question(
            self, "Log out",
            "Log out? Your saved login and the mail, folders and contacts stored on this computer "
            "will be removed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Yes

    # --- Send animation ----------------------------------------------------
    def animation_enabled(self):
        return self.animation_action.isChecked()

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

    # --- Help --------------------------------------------------------------
    def show_shortcuts(self):
        refresh_label = f"{format_shortcut('Ctrl+R')} / F5" if is_macos() else f"F5 / {format_shortcut('Ctrl+R')}"
        delete_label = "⌫ / Delete" if is_macos() else "Delete"
        rows = [
            (format_shortcut("Ctrl+N"), "New message"),
            (format_shortcut("Ctrl+Shift+R"), "Reply"),
            (format_shortcut("Ctrl+Alt+R"), "Reply all"),
            (format_shortcut("Ctrl+Shift+F"), "Forward"),
            (format_shortcut("Ctrl+Enter"), "Send (in the message window)"),
            (format_shortcut("Ctrl+S"), "Save draft (in the message window)"),
            (refresh_label, "Check for new mail"),
            (format_shortcut("Ctrl+Shift+N"), "New folder"),
            (format_shortcut("Ctrl+F"), "Search"),
            ("↑ / ↓", "Move through the mail list"),
            (delete_label, "Move the selected mail to Trash (in Trash: delete permanently)"),
            ("Right-click", "Mark as unread, move or copy a mail"),
            (format_shortcut("Ctrl+Q"), "Quit"),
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
    def allow_close(self):
        """Called by the controller once it is safe to close (background work stopped)."""
        self._close_allowed = True

    def closeEvent(self, event):
        # The controller decides when it is safe to close
        if self._close_allowed:
            event.accept()
        else:
            event.ignore()
            self.close_requested.emit()
