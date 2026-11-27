"""Handles the compose window: checks the message and puts it in the outbox."""

import os

from PySide6.QtCore import QObject, Signal

from mailFunctions.outbox import queue_mail, save_draft
from models.contacts import Contact, rank
from SQL.database import delete_email, get_contacts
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
    queued = Signal()       # A message was saved to the outbox
    draft_saved = Signal()  # The message was saved to Drafts
    closed = Signal()       # The window is gone (sent, saved or discarded)

    def __init__(self, parent_window=None, reply_to=None):
        """reply_to: pre-filled fields for a reply, a forward or an opened draft (then with draft_id)."""
        super().__init__(parent_window)
        self.in_reply_to = ""
        self.draft_id = None  # Set once saved as a draft (or when editing one), so saving updates it
        self.view = ComposeDialog(parent_window)
        if reply_to:
            self.in_reply_to = reply_to.get("in_reply_to", "")
            self.draft_id = reply_to.get("draft_id")
            self.view.prefill(
                to=reply_to.get("to", ""),
                subject=reply_to.get("subject", ""),
                body=reply_to.get("body", ""),
                cc=reply_to.get("cc", ""),
                bcc=reply_to.get("bcc", ""),
                title=reply_to.get("title", "Reply"),
            )
            # Forwarding brings the original's files along
            self.view.add_attachment_data(reply_to.get("attachments") or [])
            self.view.prefill_done()
        self.view.set_contact_search(self.search_contacts)
        self.view.send_requested.connect(self.send)
        self.view.save_draft_requested.connect(self.save_draft)
        self.view.close_requested.connect(self.request_close)
        self.view.finished.connect(self._on_finished)

    @staticmethod
    def search_contacts(query, exclude=()):
        """Suggestions for the address fields: [(label, "Name <email>")], best match first."""
        try:
            contacts = [Contact.from_row(row) for row in get_contacts()]
        except Exception:
            return []  # The dropdown is a convenience; typing addresses still works
        results = []
        for contact, on_phone in rank(contacts, query, exclude):
            label = f"{contact.name}  <{contact.email}>" if contact.name else contact.email
            if on_phone:
                label += f"   ·  {contact.phone}"
            results.append((label, contact.address))
        return results

    def show(self):
        self.view.show()
        self.view.raise_()
        self.view.activateWindow()

    def confirm_close(self, allow_save=True):
        """
        Before closing: if there are unsaved changes, asks to save a draft, discard or cancel.
        Returns True if the window may close. allow_save=False only offers discard (e.g. logging out).
        """
        if not self.view.has_draft():
            return True
        choice = self.view.ask_save_draft(allow_save)
        if choice == "save":
            return self.save_draft()
        return choice == "discard"

    def request_close(self):
        if self.confirm_close():
            self.close()

    def save_draft(self):
        """Saves (or updates) the draft. Returns True if it worked."""
        recipient, subject, body, cc, bcc = self.view.message_fields()
        try:
            attachments = read_attachments(self.view.attachments())
            self.draft_id = save_draft(self.draft_id, recipient, subject, body, cc, bcc,
                                       in_reply_to=self.in_reply_to, attachments=attachments)
        except Exception as exc:
            self.view.show_error(str(exc), title="Could not save draft")
            return False
        self.view.mark_saved()
        self.draft_saved.emit()
        return True

    def close(self):
        """Closes without asking (call confirm_close first if needed)."""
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
            if self.draft_id is not None:
                # Sent: the draft is no longer needed (it only exists locally)
                try:
                    delete_email(self.draft_id)
                except Exception:
                    pass  # The message is queued; a leftover draft is harmless
            self.queued.emit()
            self.view.accept()
        finally:
            self.view.set_busy(False)

    def _on_finished(self, _result):
        self.view.deleteLater()
        self.closed.emit()
