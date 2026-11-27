"""Handles the compose window: checks the message and puts it in the outbox."""

from PySide6.QtCore import QObject, Signal

from mailFunctions.outbox import queue_mail
from views.compose_dialog import ComposeDialog


class ComposeController(QObject):
    queued = Signal()     # A message was saved to the outbox
    closed = Signal()     # The window is gone (sent or discarded)

    def __init__(self, parent_window=None, reply_to=None):
        super().__init__(parent_window)
        self.in_reply_to = ""
        self.view = ComposeDialog(parent_window)
        if reply_to:
            self.in_reply_to = reply_to.get("in_reply_to", "")
            self.view.prefill(
                to=reply_to.get("to", ""),
                subject=reply_to.get("subject", ""),
                body=reply_to.get("body", ""),
                cc=reply_to.get("cc", ""),
                title=reply_to.get("title", "Reply"),
            )
        self.view.send_requested.connect(self.send)
        self.view.finished.connect(self._on_finished)

    def show(self):
        self.view.show()
        self.view.raise_()
        self.view.activateWindow()

    def confirm_discard(self):
        return self.view.confirm_discard()

    def close(self):
        """Closes without asking (call confirm_discard first if needed)."""
        self.view.accept()

    def send(self, recipient, subject, body, cc, bcc):
        if not recipient:
            self.view.warn_missing_recipient()
            return
        if not subject and not self.view.ask_send_without_subject():
            return

        self.view.set_busy(True)
        try:
            # Saved to the outbox; the background thread sends it (works offline too)
            if not queue_mail(recipient, subject, body, cc, bcc, in_reply_to=self.in_reply_to):
                raise RuntimeError("The message could not be saved to the outbox.")
        except Exception as exc:
            self.view.show_error(str(exc))
        else:
            self.queued.emit()
            self.view.accept()
        finally:
            self.view.set_busy(False)

    def _on_finished(self, _result):
        self.view.deleteLater()
        self.closed.emit()
