"""Handles the compose window: checks the message and puts it in the outbox."""

import os

from PySide6.QtCore import QObject, Signal

from mailFunctions.outbox import queue_mail
from views.compose_dialog import ComposeDialog


# Most providers (Gmail, Outlook, Yahoo) refuse messages over about 25 MB
MAX_ATTACHMENTS_BYTES = 25 * 1024 * 1024


def read_attachments(items):
    """Turns the dialog's attachment list into filename/data dicts, reading files from disk."""
    result = []
    for item in items:
        if "path" in item:
            with open(item["path"], "rb") as f:
                data = f.read()
            result.append({"filename": os.path.basename(item["path"]), "data": data})
        else:
            result.append(dict(item))
    return result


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
            # Forwarding brings the original's files along
            self.view.add_attachment_data(reply_to.get("attachments") or [])
            self.view.prefill_done()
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

        total = self.view.attachments_size()
        if total > MAX_ATTACHMENTS_BYTES:
            self.view.warn_too_big(total, MAX_ATTACHMENTS_BYTES)
            return

        self.view.set_busy(True)
        try:
            try:
                attachments = read_attachments(self.view.attachments())
            except OSError as exc:
                raise RuntimeError(f"Could not read an attached file: {exc}") from exc
            # Saved to the outbox; the background thread sends it (works offline too)
            if not queue_mail(recipient, subject, body, cc, bcc, in_reply_to=self.in_reply_to,
                              attachments=attachments):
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
