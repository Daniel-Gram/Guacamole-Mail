"""Spam filter actions: the settings dialog, and "Mark as spam" / "Not spam" from the mail menu."""

from PySide6.QtCore import QObject, Signal

from mailFunctions.spam_filter import (
    WORD_FILTER_ENABLED_KEY, WORD_FILTER_THRESHOLD_KEY, classify, sender_address, word_filter_enabled,
    word_filter_threshold,
)
from SQL.database import (
    add_spam_rule, get_filtered_mail, get_spam_rules, move_email, move_sender_mail, refile_email, remove_spam_rule,
    set_setting,
)
from views.spam_settings_dialog import SpamSettingsDialog


class SpamController(QObject):
    status = Signal(str)   # Short message for the status bar
    changed = Signal()     # Mail was moved: reload the list

    def __init__(self, parent_window):
        super().__init__(parent_window)
        self.parent_window = parent_window

    # --- Settings dialog -----------------------------------------------------
    def open_settings(self):
        dialog = SpamSettingsDialog(self.parent_window)
        dialog.add_requested.connect(lambda pattern, name: self._add_rule(dialog, pattern, name))
        dialog.remove_requested.connect(lambda rule_id: self._remove_rule(dialog, rule_id))
        dialog.filter_enabled_changed.connect(lambda on: set_setting(WORD_FILTER_ENABLED_KEY, "1" if on else "0"))
        dialog.threshold_changed.connect(lambda value: set_setting(WORD_FILTER_THRESHOLD_KEY, f"{value:g}"))
        dialog.recheck_requested.connect(self.recheck_mail)
        dialog.set_filter(word_filter_enabled(), word_filter_threshold())
        dialog.show_rules(get_spam_rules())
        dialog.exec()
        dialog.deleteLater()

    def _add_rule(self, dialog, pattern, list_name):
        try:
            clean = add_spam_rule(pattern, list_name)
            moved = self._apply_rule(clean, list_name)
        except ValueError as exc:
            dialog.show_error(str(exc))
            return
        dialog.clear_input(list_name)
        dialog.show_rules(get_spam_rules())
        self._report_rule(clean, list_name, moved)

    def _remove_rule(self, dialog, rule_id):
        remove_spam_rule(rule_id)
        dialog.show_rules(get_spam_rules())

    def _apply_rule(self, pattern, list_name):
        """A new rule also sorts the mail you already have: blocked Inbox mail -> Spam, allowed Spam -> Inbox."""
        if list_name == "block":
            moved = move_sender_mail(pattern, "Inbox", "Spam", "Blocked sender")
        else:
            moved = move_sender_mail(pattern, "Spam", "Inbox")
        if moved:
            self.changed.emit()
        return moved

    def _report_rule(self, pattern, list_name, moved):
        verb = "Blocked" if list_name == "block" else "Allowed"
        extra = ""
        if moved:
            where = "Spam" if list_name == "block" else "Inbox"
            extra = f" ({moved} {'mail' if moved == 1 else 'mails'} moved to {where})"
        self.status.emit(f"{verb} {pattern}{extra}.")

    # --- Re-check -------------------------------------------------------------
    def recheck_mail(self):
        """Runs the filter again on Inbox and Spam (not on mail the user moved by hand) and moves what changed."""
        to_spam = to_inbox = 0
        try:
            for row in get_filtered_mail():
                is_spam, reason = classify({
                    "from": row["sender"], "subject": row["subject"], "body": row["body"],
                    "body_html": row["body_html"], "in_reply_to": row["in_reply_to"],
                })
                if is_spam and (row["folder"] != "Spam" or row["spam_reason"] != reason):
                    refile_email(row["id"], "Spam", reason)
                    to_spam += row["folder"] != "Spam"
                elif not is_spam and row["folder"] == "Spam":
                    refile_email(row["id"], "Inbox")
                    to_inbox += 1
        except Exception as exc:
            self.status.emit(f"Could not re-check mail: {exc}")
            return
        self.changed.emit()
        if to_spam or to_inbox:
            self.status.emit(f"Re-checked: {to_spam} moved to Spam, {to_inbox} moved back to Inbox.")
        else:
            self.status.emit("Re-checked: nothing to move.")

    # --- From the mail menu ---------------------------------------------------
    def mark_as_spam(self, email, choice):
        """choice: "move" (just move it), "sender" or "domain" (also block that)."""
        try:
            move_email(email.id, "Spam")
            pattern = self._pattern(email.sender, choice)
            moved = 0
            if pattern:
                pattern = add_spam_rule(pattern, "block")
                moved = self._apply_rule(pattern, "block")
        except ValueError as exc:
            self.status.emit(f"Could not mark as spam: {exc}")
            return
        self.changed.emit()
        if pattern:
            self._report_rule(pattern, "block", moved)
        else:
            self.status.emit("Moved to Spam.")

    def mark_not_spam(self, email, choice):
        """choice: "move" (just move it back) or "sender" (also always allow that sender)."""
        try:
            move_email(email.id, "Inbox")
            pattern = self._pattern(email.sender, choice)
            moved = 0
            if pattern:
                pattern = add_spam_rule(pattern, "allow")
                moved = self._apply_rule(pattern, "allow")
        except ValueError as exc:
            self.status.emit(f"Could not move the mail: {exc}")
            return
        self.changed.emit()
        if pattern:
            self._report_rule(pattern, "allow", moved)
        else:
            self.status.emit("Moved to Inbox.")

    @staticmethod
    def _pattern(sender, choice):
        addr = sender_address(sender)
        if not addr or "@" not in addr:
            return None
        if choice == "sender":
            return addr
        if choice == "domain":
            return "@" + addr.rpartition("@")[2]
        return None
