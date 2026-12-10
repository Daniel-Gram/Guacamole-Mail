"""Spam filter settings: blocked/allowed senders and the word filter. Saving is done by SpamController."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget,
)

from mailFunctions.spam_filter import MAX_THRESHOLD, MIN_THRESHOLD
from views import theme
from views.formatting import set_property

LIST_TITLES = {"block": "Blocked", "allow": "Allowed"}
LIST_HINTS = {
    "block": "Mail from these addresses or domains always goes to Spam.",
    "allow": "Mail from these addresses or domains never goes to Spam.",
}


def _muted(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {theme.TEXT_MUTED};")
    return label


def _card():
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    return card, layout


class _RuleList(QWidget):
    """One list (blocked or allowed) with an input field, Add and Remove."""

    add_requested = Signal(str)
    remove_requested = Signal(int)  # Rule id

    def __init__(self, list_name, parent=None):
        super().__init__(parent)
        self.setObjectName("tabPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.field = QLineEdit()
        self.field.setPlaceholderText("name@example.com or @example.com")
        self.field.returnPressed.connect(self._add)
        add = QPushButton("Add")
        set_property(add, "primary")
        add.clicked.connect(self._add)

        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setMinimumHeight(110)
        self.empty_label = _muted("Nothing here yet.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setMinimumHeight(110)

        self.remove_button = QPushButton(theme.icon("trash"), "Remove selected")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self._remove)
        self.list.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(bool(self.list.selectedItems())))

        entry = QHBoxLayout()
        entry.setSpacing(8)
        entry.addWidget(self.field, 1)
        entry.addWidget(add)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.remove_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(_muted(LIST_HINTS[list_name]))
        layout.addLayout(entry)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.empty_label, 1)
        layout.addLayout(bottom)

    def _add(self):
        text = self.field.text().strip()
        if text:
            self.add_requested.emit(text)

    def _remove(self):
        for item in self.list.selectedItems():
            self.remove_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def show_rules(self, rules):
        self.list.clear()
        for rule in rules:
            item = QListWidgetItem(rule["pattern"])
            item.setData(Qt.ItemDataRole.UserRole, rule["id"])
            self.list.addItem(item)
        self.list.setVisible(bool(rules))
        self.empty_label.setVisible(not rules)
        self.remove_button.setEnabled(False)


class SpamSettingsDialog(QDialog):
    add_requested = Signal(str, str)      # pattern, "block" / "allow"
    remove_requested = Signal(int)        # rule id
    filter_enabled_changed = Signal(bool)
    threshold_changed = Signal(float)     # Points needed for Spam
    recheck_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spam filter")
        self.setMinimumWidth(520)

        title = QLabel("Spam filter")
        title.setObjectName("dialogTitle")
        subtitle = QLabel("Choose which mail ends up in your Spam folder.")
        subtitle.setObjectName("dialogSubtitle")

        # --- Senders card ---
        senders, senders_layout = _card()
        senders_title = QLabel("Senders")
        senders_title.setObjectName("cardTitle")
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)  # No dark line under the pill tabs
        self.lists = {}
        for name in ("block", "allow"):
            rule_list = _RuleList(name)
            rule_list.add_requested.connect(lambda text, n=name: self.add_requested.emit(text, n))
            rule_list.remove_requested.connect(self.remove_requested)
            self.lists[name] = rule_list
            self.tabs.addTab(rule_list, LIST_TITLES[name])
        senders_layout.addWidget(senders_title)
        senders_layout.addWidget(_muted("Blocked senders always go to Spam. Otherwise, your contacts and people you have written to are allowed."))
        senders_layout.addWidget(self.tabs, 1)

        # --- Word filter card ---
        words, words_layout = _card()
        words_title = QLabel("Word filter")
        words_title.setObjectName("cardTitle")
        self.filter_check = QPushButton("On")
        self.filter_check.setCheckable(True)
        self.filter_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_check.setToolTip("Turn the word filter on or off")
        set_property(self.filter_check, "toggle")
        self.filter_check.toggled.connect(self._on_toggled)
        self.filter_check.toggled.connect(self.filter_enabled_changed)
        header = QHBoxLayout()
        header.addWidget(words_title)
        header.addStretch(1)
        header.addWidget(self.filter_check)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(MIN_THRESHOLD), int(MAX_THRESHOLD))
        self.slider.setSingleStep(1)
        self.slider.setPageStep(1)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.threshold_label = QLabel()
        self.threshold_label.setObjectName("badge")
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(lambda: self.threshold_changed.emit(float(self.slider.value())))
        self.slider.valueChanged.connect(  # Keyboard changes (no drag) are saved right away
            lambda v: None if self.slider.isSliderDown() else self.threshold_changed.emit(float(v)))

        sensitivity = QHBoxLayout()
        sensitivity.addWidget(QLabel("Mail goes to Spam at"))
        sensitivity.addWidget(self.threshold_label)
        sensitivity.addStretch(1)
        slider_row = QHBoxLayout()
        slider_row.setSpacing(10)
        slider_row.addWidget(_muted("Strict"))
        slider_row.addWidget(self.slider, 1)
        slider_row.addWidget(_muted("Relaxed"))

        self.recheck_button = QPushButton(theme.icon("refresh"), "Re-check mail")
        self.recheck_button.setToolTip("Sort Inbox and Spam again with the current settings. "
                                       "Mail you moved yourself stays where you put it.")
        self.recheck_button.clicked.connect(self.recheck_requested)
        recheck_row = QHBoxLayout()
        recheck_row.addWidget(_muted("Only new mail is checked automatically."), 1)
        recheck_row.addWidget(self.recheck_button)

        words_layout.addLayout(header)
        words_layout.addWidget(_muted("Typical spam phrases in English and Danish give points. "
                                      "One ordinary word is never enough on its own."))
        words_layout.addSpacing(4)
        words_layout.addLayout(sensitivity)
        words_layout.addLayout(slider_row)
        words_layout.addSpacing(4)
        words_layout.addLayout(recheck_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)
        heading = QVBoxLayout()
        heading.setSpacing(2)
        heading.addWidget(title)
        heading.addWidget(subtitle)
        layout.addLayout(heading)
        layout.addWidget(senders, 1)
        layout.addWidget(words)
        layout.addWidget(buttons)

    def _on_slider(self, value):
        self.threshold_label.setText(f"{value} points")

    def _on_toggled(self, on):
        self.filter_check.setText("On" if on else "Off")
        self.slider.setEnabled(on)
        self.threshold_label.setEnabled(on)

    def show_rules(self, rules):
        for index, (name, rule_list) in enumerate(self.lists.items()):
            mine = [r for r in rules if r["list"] == name]
            rule_list.show_rules(mine)
            self.tabs.setTabText(index, f"{LIST_TITLES[name]} ({len(mine)})" if mine else LIST_TITLES[name])

    def clear_input(self, list_name):
        self.lists[list_name].field.clear()

    def set_filter(self, enabled, threshold):
        for widget in (self.filter_check, self.slider):
            widget.blockSignals(True)
        self.filter_check.setChecked(enabled)
        self.slider.setValue(round(threshold))
        for widget in (self.filter_check, self.slider):
            widget.blockSignals(False)
        self._on_toggled(enabled)
        self._on_slider(self.slider.value())

    def set_rechecking(self, busy: bool):
        self.recheck_button.setEnabled(not busy)
        self.recheck_button.setText("Re-checking…" if busy else "Re-check mail")

    def show_error(self, message):
        QMessageBox.warning(self, "Spam filter", message)
