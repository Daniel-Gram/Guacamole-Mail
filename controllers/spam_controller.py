"""Spam filter actions: the settings dialog, and "Mark as spam" / "Not spam" from the mail menu."""

from PySide6.QtCore import QObject, Signal

from mailFunctions.spam_filter import (
    WORD_FILTER_ENABLED_KEY, WORD_FILTER_THRESHOLD_KEY, classify, load_context, sender_address,
    word_filter_enabled, word_filter_threshold,
)
from models.background_tasks import BackgroundTaskRunner
from models.email import Email
from SQL.database import (
    add_spam_rule, get_filtered_mail, get_saved_emails, get_spam_rules, move_email, move_sender_mail,
    normalize_spam_pattern, refile_emails_batch, remove_spam_rule, set_setting,
)
from views.spam_settings_dialog import SpamSettingsDialog


class SpamController(QObject):
    status = Signal(str)           # Short message for the status bar
    changed = Signal()             # Fallback reload signal
    emails_reloaded = Signal(list) # Fresh list[Email] loaded off the UI thread after bulk moves

    def __init__(self, parent_window):
        super().__init__(parent_window)
        self.parent_window = parent_window
        self._tasks = BackgroundTaskRunner(self, max_threads=1)
        self._active_dialog = None
        self._rechecking = False

    def wait_for_tasks(self, timeout_ms: int = 5000):
        self._tasks.wait_all(timeout_ms)

    # --- Settings dialog -----------------------------------------------------
    def open_settings(self):
        dialog = SpamSettingsDialog(self.parent_window)
        self._active_dialog = dialog
        dialog.add_requested.connect(lambda pattern, name: self._add_rule(dialog, pattern, name))
        dialog.remove_requested.connect(lambda rule_id: self._remove_rule(dialog, rule_id))
        dialog.filter_enabled_changed.connect(lambda on: set_setting(WORD_FILTER_ENABLED_KEY, "1" if on else "0"))
        dialog.threshold_changed.connect(lambda value: set_setting(WORD_FILTER_THRESHOLD_KEY, f"{value:g}"))
        dialog.recheck_requested.connect(self.recheck_mail)
        dialog.set_filter(word_filter_enabled(), word_filter_threshold())
        dialog.set_rechecking(self._rechecking)
        dialog.show_rules(get_spam_rules())
        dialog.exec()
        self._active_dialog = None
        dialog.deleteLater()

    def _add_rule(self, dialog, pattern, list_name):
        try:
            clean = normalize_spam_pattern(pattern)
        except ValueError as exc:
            dialog.show_error(str(exc))
            return

        dialog.clear_input(list_name)
        verb = "Blocking" if list_name == "block" else "Allowing"
        self.status.emit(f"{verb} {clean}…")

        def work():
            saved_pattern = add_spam_rule(clean, list_name)
            moved = self._apply_rule_db(saved_pattern, list_name)
            rules = get_spam_rules()
            emails = [Email.from_row(row) for row in get_saved_emails()] if moved else None
            return saved_pattern, moved, rules, emails

        def on_done(result):
            saved_pattern, moved, rules, emails = result
            if self._active_dialog is dialog:
                dialog.show_rules(rules)
            if emails is not None:
                self.emails_reloaded.emit(emails)
            self._report_rule(saved_pattern, list_name, moved)

        def on_err(exc):
            if self._active_dialog is dialog and isinstance(exc, ValueError):
                dialog.show_error(str(exc))
            else:
                self.status.emit(f"Could not save spam rule: {exc}")

        self._tasks.run(work, on_success=on_done, on_error=on_err)

    def _remove_rule(self, dialog, rule_id):
        remove_spam_rule(rule_id)
        dialog.show_rules(get_spam_rules())

    @staticmethod
    def _apply_rule_db(pattern, list_name) -> int:
        """A new rule also sorts the mail you already have: blocked Inbox mail -> Spam, allowed Spam -> Inbox."""
        if list_name == "block":
            return move_sender_mail(pattern, "Inbox", "Spam", "Blocked sender")
        return move_sender_mail(pattern, "Spam", "Inbox")

    def _report_rule(self, pattern, list_name, moved):
        verb = "Blocked" if list_name == "block" else "Allowed"
        extra = ""
        if moved:
            where = "Spam" if list_name == "block" else "Inbox"
            extra = f" ({moved} {'mail' if moved == 1 else 'mails'} moved to {where})"
        self.status.emit(f"{verb} {pattern}{extra}.")

    # --- Re-check -------------------------------------------------------------
    def recheck_mail(self):
        """Runs the filter again on Inbox and Spam on a background thread so the UI stays responsive."""
        if self._rechecking:
            return
        self._rechecking = True
        dialog = self._active_dialog
        if dialog is not None:
            dialog.set_rechecking(True)
        self.status.emit("Re-checking mail…")

        def work():
            context = load_context()
            changes = []
            to_spam = to_inbox = 0
            for row in get_filtered_mail():
                is_spam, reason = classify({
                    "from": row["sender"], "subject": row["subject"], "body": row["body"],
                    "body_html": row["body_html"], "in_reply_to": row["in_reply_to"],
                }, context)
                if is_spam and (row["folder"] != "Spam" or row["spam_reason"] != reason):
                    changes.append((row["id"], "Spam", reason))
                    to_spam += row["folder"] != "Spam"
                elif not is_spam and row["folder"] == "Spam":
                    changes.append((row["id"], "Inbox", ""))
                    to_inbox += 1
            refile_emails_batch(changes)
            emails = [Email.from_row(row) for row in get_saved_emails()] if changes else None
            return to_spam, to_inbox, emails

        def on_done(result):
            self._rechecking = False
            if self._active_dialog is not None:
                self._active_dialog.set_rechecking(False)
            to_spam, to_inbox, emails = result
            if emails is not None:
                self.emails_reloaded.emit(emails)
            if to_spam or to_inbox:
                self.status.emit(f"Re-checked: {to_spam} moved to Spam, {to_inbox} moved back to Inbox.")
            else:
                self.status.emit("Re-checked: nothing to move.")

        def on_err(exc):
            self._rechecking = False
            if self._active_dialog is not None:
                self._active_dialog.set_rechecking(False)
            self.status.emit(f"Could not re-check mail: {exc}")

        self._tasks.run(work, on_success=on_done, on_error=on_err)

    # --- From the mail menu ---------------------------------------------------
    def mark_as_spam(self, email, choice):
        """choice: "move" (just move it), "sender" or "domain" (also block that). Runs off the UI thread."""
        email_id = email.id
        pattern = self._pattern(email.sender, choice)
        if pattern:
            self.status.emit(f"Blocking {pattern}…")
        else:
            self.status.emit("Moving to Spam…")

        def work():
            move_email(email_id, "Spam")
            saved_pattern = None
            moved = 0
            if pattern:
                saved_pattern = add_spam_rule(pattern, "block")
                moved = self._apply_rule_db(saved_pattern, "block")
            emails = [Email.from_row(row) for row in get_saved_emails()]
            return saved_pattern, moved, emails

        def on_done(result):
            saved_pattern, moved, emails = result
            self.emails_reloaded.emit(emails)
            if saved_pattern:
                self._report_rule(saved_pattern, "block", moved)
            else:
                self.status.emit("Moved to Spam.")

        def on_err(exc):
            self.status.emit(f"Could not mark as spam: {exc}")

        self._tasks.run(work, on_success=on_done, on_error=on_err)

    def mark_not_spam(self, email, choice):
        """choice: "move" (just move it back) or "sender" (also always allow that sender). Runs off the UI thread."""
        email_id = email.id
        pattern = self._pattern(email.sender, choice)
        if pattern:
            self.status.emit(f"Allowing {pattern}…")
        else:
            self.status.emit("Moving to Inbox…")

        def work():
            move_email(email_id, "Inbox")
            saved_pattern = None
            moved = 0
            if pattern:
                saved_pattern = add_spam_rule(pattern, "allow")
                moved = self._apply_rule_db(saved_pattern, "allow")
            emails = [Email.from_row(row) for row in get_saved_emails()]
            return saved_pattern, moved, emails

        def on_done(result):
            saved_pattern, moved, emails = result
            self.emails_reloaded.emit(emails)
            if saved_pattern:
                self._report_rule(saved_pattern, "allow", moved)
            else:
                self.status.emit("Moved to Inbox.")

        def on_err(exc):
            self.status.emit(f"Could not move the mail: {exc}")

        self._tasks.run(work, on_success=on_done, on_error=on_err)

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
