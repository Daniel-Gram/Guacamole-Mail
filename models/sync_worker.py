"""Background thread that keeps the local database in sync with the mail server."""

from PySide6.QtCore import QThread, Signal

from mailFunctions.inbox import check_for_new_email
from mailFunctions.outbox import send_email
from mailFunctions.server_actions import process_pending_actions
from models.email import Email
from SQL.database import (
    get_attachments_with_data, get_outbox_mails, get_saved_emails, has_incomplete_backfill, mark_sent_mails,
)


class MailWorker(QThread):
    """Loads saved mail, fetches new mail and sends the outbox, every ~8 seconds."""

    emails = Signal(list)
    error = Signal(str)
    synced = Signal()
    sync_status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._refresh = False

    def refresh_now(self):
        # Skip the rest of the current wait and sync immediately
        self._refresh = True

    def publish_saved_emails(self):
        self.emails.emit([Email.from_row(row) for row in get_saved_emails()])

    def _on_sync_batch(self):
        # Publish every 50-mail chunk as soon as it lands so the list fills in live
        self.publish_saved_emails()
        if has_incomplete_backfill():
            self.sync_status.emit("Syncing older mail…")

    def _should_pause_backfill(self):
        # Yield between 50-mail backfill chunks when the user triggers a send/delete/refresh
        return self._refresh

    def run(self):
        while not self.isInterruptionRequested():
            self._refresh = False
            try:
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not load saved mail: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                # Deletes made in the app, carried out on the server
                for message in process_pending_actions(self.isInterruptionRequested):
                    self.error.emit(f"Could not delete on the server: {message}")
            except Exception as exc:
                self.error.emit(f"Could not delete on the server: {exc}")

            if self.isInterruptionRequested():
                break
            sync_ok = False
            try:
                # Returns False when stopped early (closing / logging out)
                sync_ok = check_for_new_email(
                    self.isInterruptionRequested,
                    self._on_sync_batch,
                    self._should_pause_backfill,
                )
                if sync_ok and not has_incomplete_backfill():
                    self.synced.emit()
            except Exception as exc:
                self.error.emit(f"Could not check for new mail: {exc}")

            if self.isInterruptionRequested():
                break
            try:
                # Send everything waiting in the outbox
                for mail in get_outbox_mails():
                    if self.isInterruptionRequested():
                        break
                    if send_email(
                        mail["recipient"], mail["subject"], mail["body"],
                        mail.get("cc", ""), mail.get("bcc", ""),
                        mail.get("message_id") or "",
                        mail.get("in_reply_to") or "",
                        get_attachments_with_data(mail["id"]),
                    ):
                        mark_sent_mails(mail["id"])
                self.publish_saved_emails()
            except Exception as exc:
                self.error.emit(f"Could not process the outbox: {exc}")

            # If backfill paused cleanly (e.g. to send a mail), resume immediately without waiting 8s
            if sync_ok and has_incomplete_backfill():
                continue

            # Wait ~8 seconds, checking every 100 ms whether to stop or refresh early
            for _ in range(80):
                if self.isInterruptionRequested() or self._refresh:
                    break
                self.msleep(100)
