"""Spam filter settings: blocked/allowed senders and the offline AI filter. Saving is done by SpamController."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget,
)

from views import theme
from views.formatting import set_property

LIST_TITLES = {"block": "Blocked senders", "allow": "Allowed senders"}
LIST_HINTS = {
    "block": "Mail from these addresses or domains always goes to Spam.",
    "allow": "Mail from these addresses or domains is never treated as spam. Your contacts are always allowed.",
}


class _RuleList(QWidget):
    """One list (blocked or allowed) with an input field, Add and Remove."""

    add_requested = Signal(str)
    remove_requested = Signal(int)  # Rule id

    def __init__(self, list_name, parent=None):
        super().__init__(parent)
        hint = QLabel(LIST_HINTS[list_name])
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.TEXT_MUTED};")

        self.field = QLineEdit()
        self.field.setPlaceholderText("name@example.com or @example.com")
        self.field.returnPressed.connect(self._add)
        add = QPushButton("Add")
        set_property(add, "primary")
        add.clicked.connect(self._add)

        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.remove_button = QPushButton(theme.icon("trash"), "Remove")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self._remove)
        self.list.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(bool(self.list.selectedItems())))

        entry = QHBoxLayout()
        entry.addWidget(self.field, 1)
        entry.addWidget(add)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.remove_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addWidget(hint)
        layout.addLayout(entry)
        layout.addWidget(self.list, 1)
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
        self.remove_button.setEnabled(False)


class SpamSettingsDialog(QDialog):
    add_requested = Signal(str, str)      # pattern, "block" / "allow"
    remove_requested = Signal(int)        # rule id
    ai_enabled_changed = Signal(bool)
    threshold_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spam filter")
        self.setMinimumSize(520, 560)

        heading = QLabel("Spam filter")
        heading.setObjectName("mailSubject")

        self.tabs = QTabWidget()
        self.lists = {}
        for name in ("block", "allow"):
            rule_list = _RuleList(name)
            rule_list.add_requested.connect(lambda text, n=name: self.add_requested.emit(text, n))
            rule_list.remove_requested.connect(self.remove_requested)
            self.lists[name] = rule_list
            self.tabs.addTab(rule_list, LIST_TITLES[name])

        # --- AI filter ---
        ai_box = QGroupBox("Automatic AI filter")
        self.ai_check = QCheckBox("Check new mail with the AI model (runs offline on this computer)")
        self.ai_check.toggled.connect(self.ai_enabled_changed)
        self.ai_check.toggled.connect(lambda on: self.slider.setEnabled(on))

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(50, 99)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(5)
        self.threshold_label = QLabel()
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(lambda: self.threshold_changed.emit(self.slider.value() / 100))
        self.slider.valueChanged.connect(  # Keyboard changes (no drag) are saved right away
            lambda v: None if self.slider.isSliderDown() else self.threshold_changed.emit(v / 100))

        slider_row = QHBoxLayout()
        slider_row.addWidget(QLabel("Sensitivity:"))
        slider_row.addWidget(self.slider, 1)
        slider_row.addWidget(self.threshold_label)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        note = QLabel("A mail goes to Spam when the model is at least this sure. Higher = fewer real mails "
                      "in Spam, but more spam in the Inbox. The model only understands English, so mail "
                      "in other languages is only checked against your lists and your mail server's own "
                      "spam flag. Only new mail is checked.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.TEXT_MUTED};")

        ai_layout = QVBoxLayout(ai_box)
        ai_layout.addWidget(self.ai_check)
        ai_layout.addLayout(slider_row)
        ai_layout.addWidget(self.status_label)
        ai_layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(ai_box)
        layout.addWidget(buttons)

    def _on_slider(self, value):
        self.threshold_label.setText(f"{value}% sure")

    def show_rules(self, rules):
        for name, rule_list in self.lists.items():
            rule_list.show_rules([r for r in rules if r["list"] == name])

    def clear_input(self, list_name):
        self.lists[list_name].field.clear()

    def set_ai(self, enabled, threshold, status, available):
        for widget in (self.ai_check, self.slider):
            widget.blockSignals(True)
        self.ai_check.setChecked(enabled and available)
        self.ai_check.setEnabled(available)
        self.slider.setValue(round(threshold * 100))
        self.slider.setEnabled(enabled and available)
        for widget in (self.ai_check, self.slider):
            widget.blockSignals(False)
        self._on_slider(self.slider.value())
        color = theme.AVOCADO if available else theme.TOMATO
        self.status_label.setText(f'<span style="color:{color};">●</span> Model: {status}')

    def show_error(self, message):
        QMessageBox.warning(self, "Spam filter", message)
