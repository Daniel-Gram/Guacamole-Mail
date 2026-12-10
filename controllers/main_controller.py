"""Connects the main window to the mailbox state and the background sync."""

import copy
import os
import tempfile
from datetime import datetime
from email.utils import getaddresses

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from controllers.compose_controller import ComposeController
from controllers.contacts_controller import ContactsController
from controllers.login_controller import LoginController
from controllers.spam_controller import SpamController
from mailFunctions.spam_filter import sender_address
from models import account
from models.background_tasks import BackgroundTaskRunner
from models.email import Email
from models.mailbox import FOLDERS, ROOT_FOLDER, Mailbox
from models.sync_worker import MailWorker
from models.attachment import safe_filename
from SQL.database import find_contact_by_email
from SQL.database import (
    copy_email, create_folder, delete_email, delete_folder, empty_trash, get_attachment_data,
    get_attachments, get_attachments_with_data, get_folders, get_saved_emails, mark_read, move_email,
    rename_folder, set_read,
)
from views.main_window import MainWindow


class MainController(QObject):
    def __init__(self):
        super().__init__()
        self.mailbox = Mailbox()
        self.view = MainWindow(FOLDERS)
        self.worker = None
        self.compose = None
        self._closing = False
        self._displayed_email = None
        self._visible = []
        self._search_seq = 0
        self._reload_seq = 0
        self._search_tasks = BackgroundTaskRunner(self, max_threads=2)
        self._db_tasks = BackgroundTaskRunner(self, max_threads=1)

        self.view.folder_selected.connect(self.open_folder)
        self.view.create_folder_requested.connect(self.create_folder)
        self.view.rename_folder_requested.connect(self.rename_folder)
        self.view.delete_folder_requested.connect(self.delete_folder)
        self.view.filters_changed.connect(self.apply_filters)
        self.view.selection_changed.connect(self.show_selected_email)
        self.view.mail_menu_requested.connect(self.open_mail_menu)
        self.view.trash_requested.connect(self.trash_selected)
        self.view.empty_trash_requested.connect(self.empty_trash)
        self.view.attachment_requested.connect(self.handle_attachment)
        self.view.edit_draft_requested.connect(self.edit_selected_draft)
        self.view.row_activated.connect(self.on_row_activated)
        self._temp_dir = None  # Where opened attachments are written (removed on exit)
        self.view.compose_requested.connect(self.open_compose)
        self.view.reply_requested.connect(self.open_reply)
        self.view.forward_requested.connect(self.open_forward)
        self.view.refresh_requested.connect(self.refresh_now)
        self.view.logout_requested.connect(self.logout)
        self.view.close_requested.connect(self.request_close)

        self.contacts = ContactsController(self.view.contacts_page, self.view)
        self.contacts.compose_to.connect(self.compose_to)
        self.contacts.status.connect(lambda text: self.view.show_status(text, 5000))
        self.view.contacts_requested.connect(self.open_contacts)
        self.view.new_contact_requested.connect(lambda: self.contacts.add_contact())

        self.spam = SpamController(self.view)
        self.spam.status.connect(lambda text: self.view.show_status(text, 5000))
        self.spam.changed.connect(self._reload)
        self.spam.emails_reloaded.connect(self.on_emails_loaded)
        self.view.spam_settings_requested.connect(self.spam.open_settings)

        self.view.set_account(account.current_user())
        self.reload_folders()
        self.refresh_list()
        self.start_worker()

    def show(self):
        self.view.show()

    # --- Background sync ---------------------------------------------------
    def start_worker(self):
        self.worker = MailWorker(self.view)
        self.worker.emails.connect(self.on_emails_loaded)
        self.worker.error.connect(self.on_sync_error)
        self.worker.synced.connect(self.on_synced)
        self.worker.sync_status.connect(self.on_sync_status)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.start()

    def stop_worker(self):
        """Stops the sync thread and waits for it (blocks briefly)."""
        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
        self._search_tasks.wait_all()
        self._db_tasks.wait_all()
        self.spam.wait_for_tasks()

    def refresh_now(self):
        if self.worker is not None:
            self.worker.refresh_now()
            self.view.set_sync_status("Checking for new mail…")

    def on_emails_loaded(self, emails):
        if self._closing:
            return
        if emails == self.mailbox.emails:
            return
        self.mailbox.set_emails(emails)
        self.refresh_list()

    def on_synced(self):
        self.view.set_sync_status(f"Up to date · last checked {datetime.now():%H:%M}")

    def on_sync_status(self, message):
        if not self._closing:
            self.view.set_sync_status(message)

    def on_sync_error(self, message):
        if not self._closing:
            self.view.set_sync_status("Offline – will retry")
            self.view.show_status(message, 10000)

    # --- Folders & mail list -----------------------------------------------
    def reload_folders(self):
        self.mailbox.set_custom_folders(get_folders())
        self.view.set_custom_folders(self.mailbox.custom_folders, self.mailbox.folder)

    def create_folder(self):
        initial = ""
        while True:
            name = self.view.ask_folder_name("New folder", f"Folder name inside {ROOT_FOLDER}:", initial)
            if name is None:
                return
            try:
                created = create_folder(name)
                break
            except ValueError as exc:
                self.view.show_folder_error("Could not create folder", str(exc))
                initial = name.strip()
            except Exception as exc:
                self.view.show_folder_error("Could not create folder", str(exc))
                return
        self.reload_folders()
        self.open_folder(created)
        self.view.show_status(f'Created folder "{created}".', 4000)

    def rename_folder(self, folder):
        if not self.mailbox.can_modify_folder(folder):
            return
        initial = folder
        while True:
            new_name = self.view.ask_folder_name("Rename folder", f'New name for "{folder}":', initial)
            if new_name is None or new_name.strip() == folder:
                return
            try:
                renamed = rename_folder(folder, new_name)
                break
            except ValueError as exc:
                self.view.show_folder_error("Could not rename folder", str(exc))
                initial = new_name.strip()
            except Exception as exc:
                self.view.show_folder_error("Could not rename folder", str(exc))
                return
        was_open = self.mailbox.folder == folder
        self.mailbox.set_custom_folders(get_folders())
        if was_open:
            self.mailbox.folder = renamed
        self.view.set_custom_folders(self.mailbox.custom_folders, self.mailbox.folder)
        self._reload()
        self.view.show_status(f'Renamed "{folder}" to "{renamed}".', 4000)

    def delete_folder(self, folder):
        if not self.mailbox.can_modify_folder(folder):
            return
        email_count = self.mailbox.folder_email_count(folder)
        if not self.view.confirm_delete_folder(folder, email_count):
            return
        was_open = self.mailbox.folder == folder
        self.view.show_status(f'Deleting folder "{folder}"…')

        def work():
            moved = delete_folder(folder)
            folders = get_folders()
            emails = [Email.from_row(row) for row in get_saved_emails()]
            return moved, folders, emails

        def on_done(result):
            if self._closing:
                return
            moved, folders, emails = result
            self.mailbox.set_emails(emails)
            self.mailbox.set_custom_folders(folders)
            if was_open:
                self.mailbox.open_folder("Inbox")
            self.view.set_custom_folders(self.mailbox.custom_folders, self.mailbox.folder)
            self.refresh_list()
            if moved:
                self.view.show_status(f'Deleted folder "{folder}" ({moved} moved to Trash).', 4000)
                self.refresh_now()
            else:
                self.view.show_status(f'Deleted folder "{folder}".', 4000)

        self._db_tasks.run(
            work,
            on_success=on_done,
            on_error=lambda exc: self.view.show_folder_error("Could not delete folder", str(exc)),
        )

    def open_folder(self, folder):
        self.mailbox.open_folder(folder)
        self.view.show_mail_page()
        self.refresh_list()

    # --- Contacts ----------------------------------------------------------
    def open_contacts(self):
        self.contacts.reload()
        self.view.show_contacts_page()

    def compose_to(self, address):
        """New mail to a contact (asks about an open message first)."""
        self._open_prefilled_compose({"to": address}, "New message", "")

    def _mail_contact(self, email):
        """The first address of the other party: (name, address, existing contact row or None)."""
        pairs = [(name, addr) for name, addr in getaddresses([email.correspondent]) if addr]
        if not pairs:
            return None
        name, addr = pairs[0]
        try:
            existing = find_contact_by_email(addr)
        except Exception:
            existing = None
        return name, addr, existing

    def search(self, text):
        self.mailbox.query = text
        self.refresh_list()

    def apply_filters(self, filters):
        self.mailbox.set_filters(filters)
        self.refresh_list()

    def refresh_list(self):
        """Filters and sorts the mail list on a background thread so the UI never freezes."""
        self._search_seq += 1
        seq = self._search_seq
        emails_snapshot = list(self.mailbox.emails)
        folder = self.mailbox.folder
        filters = copy.copy(self.mailbox.filters)
        custom_folders = list(self.mailbox.custom_folders)

        # Empty mailbox needs no background hop (keeps startup/logout immediate)
        if not emails_snapshot:
            counts = {**{k: 0 for k in FOLDERS}, **{f: 0 for f in custom_folders}}
            self._apply_list_result(seq, [], 0, folder, filters, counts, 0)
            return

        def work():
            visible = filters.apply(emails_snapshot, folder)
            counts = {"Inbox": 0, "Drafts": 0, "Outbox": 0, "Spam": 0, "Trash": 0}
            for cf in custom_folders:
                counts[cf] = 0
            folder_total = 0
            trash_total = 0
            for e in emails_snapshot:
                ef = e.folder
                if ef == folder:
                    folder_total += 1
                if ef == "Trash":
                    trash_total += 1
                elif ef == "Drafts":
                    counts["Drafts"] += 1
                elif ef == "Outbox":
                    if not e.sent:
                        counts["Outbox"] += 1
                elif ef in counts and e.is_unread:
                    counts[ef] += 1
            total = len(emails_snapshot) if filters.scope == "all" else folder_total
            return visible, total, counts, trash_total

        def on_done(result):
            visible, total, counts, trash_total = result
            self._apply_list_result(seq, visible, total, folder, filters, counts, trash_total)

        self._search_tasks.run(work, on_success=on_done)

    def _apply_list_result(self, seq, visible, total, folder, filters, counts, trash_total):
        if self._closing or seq != self._search_seq:
            return
        self._visible = visible
        self.view.show_emails(visible, folder, self.mailbox.selected_id)
        self.view.set_filter_summary(len(visible), total, filters)
        self.view.set_folder_counts(counts)
        self.view.set_empty_trash(folder == "Trash", trash_total > 0)
        self.show_selected_email()

    # --- Reading pane ------------------------------------------------------
    def show_selected_email(self):
        visible = self._visible
        row = self.view.selected_row()
        if row is None or not 0 <= row < len(visible):
            self.mailbox.selected_id = None
            self._displayed_email = None
            self.view.show_empty_state(*self.mailbox.empty_message(has_visible=bool(visible)))
            return

        email = visible[row]
        newly_opened = email.id != self.mailbox.selected_id
        self.mailbox.selected_id = email.id

        # Opening a mail marks it as read. Update UI immediately and persist to SQLite off the UI thread.
        if newly_opened and email.is_unread:
            email.read = True
            self.view.update_row(row, email)
            self.view.set_folder_counts(self.mailbox.counts())
            email_id = email.id
            self._db_tasks.run(
                lambda: mark_read(email_id),
                on_error=lambda exc: self.view.show_status(f"Could not mark as read: {exc}", 5000),
            )

        # Avoid re-querying attachments and blinking QWebEngineView when the same unchanged
        # mail is already shown (e.g. during periodic background sync refreshes).
        if not newly_opened and email == self._displayed_email:
            return
        self._displayed_email = email

        try:
            attachments = get_attachments(email.id)
            inline = get_attachments_with_data(email.id) if any(a["inline"] for a in attachments) else []
            inline = [a for a in inline if a["inline"]]
        except Exception as exc:
            attachments, inline = [], []
            self.view.show_status(f"Could not load the attachments: {exc}", 5000)
        self.view.show_email(email, attachments, inline)

    # --- Attachments -------------------------------------------------------
    def handle_attachment(self, attachment_id, action):
        try:
            info = next((a for a in get_attachments(self.mailbox.selected_id) if a["id"] == attachment_id), None)
            data = get_attachment_data(attachment_id) if info else None
            if data is None:
                self.view.show_status("That attachment is no longer available.", 5000)
                return
            filename = safe_filename(info["filename"])
            if action == "save":
                path = self.view.ask_save_path(filename)
                if not path:
                    return
                with open(path, "wb") as f:
                    f.write(data)
                self.view.show_status(f"Saved {os.path.basename(path)}.", 4000)
            elif action == "open":
                if self._temp_dir is None:
                    self._temp_dir = tempfile.TemporaryDirectory(prefix="guacmail-")
                # A folder per attachment, so two files with the same name don't overwrite each other
                folder = os.path.join(self._temp_dir.name, str(attachment_id))
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, filename)
                with open(path, "wb") as f:
                    f.write(data)
                self.view.open_file(path)
        except Exception as exc:
            self.view.show_status(f"Could not {action} the attachment: {exc}", 6000)

    # --- Mail actions (right-click menu) ------------------------------------
    def open_mail_menu(self, row, global_pos):
        visible = self._visible
        if not 0 <= row < len(visible):
            return
        email = visible[row]
        who = self._mail_contact(email)
        contact_item = None
        if who is not None:
            name, addr, existing = who
            contact_item = ("edit", existing["name"] or addr) if existing else ("add", name or addr)
        choice = self.view.show_mail_menu(global_pos, email, self.mailbox.target_folders(email),
                                          self.mailbox.can_delete_permanently(email), contact_item,
                                          self.mailbox.spam_action(email))
        if choice is None:
            return
        kind, value = choice
        if kind == "read":
            self.set_read(email, value)
        elif kind == "move":
            self.move(email, value)
        elif kind == "copy":
            self.copy(email, value)
        elif kind == "delete":
            self.delete(email)
        elif kind in ("spam", "not_spam"):
            how = self.view.ask_spam_choice(kind, sender_address(email.sender))
            if how is None:
                return
            if kind == "spam":
                self.spam.mark_as_spam(email, how)
            else:
                self.spam.mark_not_spam(email, how)
        elif kind == "contact" and who is not None:
            name, addr, existing = who
            if existing:
                self.contacts.edit_contact(existing["id"])
            else:
                self.contacts.add_contact(name=name, email=addr)

    def trash_selected(self):
        visible = self._visible
        row = self.view.selected_row()
        if row is not None and 0 <= row < len(visible):
            email = visible[row]
            if self.mailbox.can_delete_permanently(email):
                self.delete(email)
            elif "Trash" in self.mailbox.target_folders(email):
                self.move(email, "Trash")

    def set_read(self, email, read):
        self._apply(lambda: set_read(email.id, read), "Could not change the read state")

    def move(self, email, folder):
        label = self.mailbox.folder_label(folder)
        self._apply(
            lambda: move_email(email.id, folder),
            "Could not move the mail",
            on_done=lambda: (
                self.view.show_status(f"Moved to {label}.", 4000),
                self.refresh_now(),  # Carry out a server-side trash/restore right away
            ),
        )

    def delete(self, email):
        if not self.view.confirm_delete(email.subject):
            return
        self._apply(
            lambda: delete_email(email.id),
            "Could not delete the mail",
            on_done=lambda: (
                self.view.show_status("Deleted permanently.", 4000),
                self.refresh_now(),
            ),
        )

    def copy(self, email, folder):
        label = self.mailbox.folder_label(folder)
        self._apply(
            lambda: copy_email(email.id, folder),
            "Could not copy the mail",
            on_done=lambda: self.view.show_status(f"Copied to {label}.", 4000),
        )

    def empty_trash(self):
        count = self.mailbox.trash_count()
        if not count or not self.view.confirm_empty_trash(count):
            return
        self.view.show_status(f"Emptying Trash ({count} messages)…")
        self._apply(
            empty_trash,
            "Could not empty Trash",
            on_done=lambda: (
                self.view.show_status(f"Trash emptied ({count} deleted).", 4000),
                self.refresh_now(),
            ),
        )

    def _apply(self, change, error_text, on_done=None):
        """Runs a database change + reload off the UI thread so large mailboxes never freeze."""
        self._reload_seq += 1
        seq = self._reload_seq

        def work():
            change()
            return [Email.from_row(row) for row in get_saved_emails()]

        def on_success(emails):
            if self._closing:
                return
            if seq == self._reload_seq:
                self.mailbox.set_emails(emails)
                self.refresh_list()
            if on_done is not None:
                on_done()

        self._db_tasks.run(
            work,
            on_success=on_success,
            on_error=lambda exc: self.view.show_status(f"{error_text}: {exc}", 5000),
        )

    def _reload(self):
        """Reloads the mail list from SQLite off the UI thread (without waiting for the next sync)."""
        self._reload_seq += 1
        seq = self._reload_seq

        def work():
            return [Email.from_row(row) for row in get_saved_emails()]

        def on_success(emails):
            if self._closing or seq != self._reload_seq:
                return
            self.mailbox.set_emails(emails)
            self.refresh_list()

        self._db_tasks.run(
            work,
            on_success=on_success,
            on_error=lambda exc: self.view.show_status(f"Could not reload the mail list: {exc}", 5000),
        )

    # --- Compose -----------------------------------------------------------
    def open_compose(self):
        if self.compose is None:
            self._start_compose(ComposeController(self.view))
        self.compose.show()

    def _start_compose(self, compose):
        self.compose = compose
        compose.queued.connect(self.on_mail_queued)
        compose.draft_saved.connect(self.on_draft_saved)
        compose.closed.connect(self.on_compose_closed)
        compose.show()

    def _close_current_compose(self):
        """Asks about the open message (save draft / discard). Returns False if the user cancelled."""
        if self.compose is None:
            return True
        if not self.compose.confirm_close():
            return False
        self.compose.close()
        return True

    def _selected_email(self):
        visible = self._visible
        row = self.view.selected_row()
        if row is None or not 0 <= row < len(visible):
            return None
        return visible[row]

    def _open_prefilled_compose(self, draft, prefix, subject):
        if not self._close_current_compose():
            return
        draft["title"] = f"{prefix}: {subject}" if subject else prefix
        self._start_compose(ComposeController(self.view, reply_to=draft))

    # --- Drafts ------------------------------------------------------------
    def edit_selected_draft(self):
        email = self._selected_email()
        if email is not None and email.is_draft:
            self.open_draft(email)

    def on_row_activated(self, row):
        visible = self._visible
        if 0 <= row < len(visible) and visible[row].is_draft:
            self.open_draft(visible[row])

    def open_draft(self, email):
        if self.compose is not None and self.compose.draft_id == email.id:
            self.compose.show()  # Already open
            return
        try:
            attachments = get_attachments_with_data(email.id)
        except Exception as exc:
            self.view.show_status(f"Could not load the draft's attachments: {exc}", 5000)
            return
        draft = {
            "to": email.recipient, "cc": email.cc, "bcc": email.bcc, "subject": email.subject,
            "body": email.body, "in_reply_to": email.in_reply_to,
            "attachments": attachments, "draft_id": email.id,
        }
        self._open_prefilled_compose(draft, "Draft", email.subject)

    def on_draft_saved(self):
        self._reload()
        self.view.show_status("Draft saved.", 4000)

    def open_reply(self, reply_all=False):
        email = self._selected_email()
        if email is None:
            return
        draft = email.reply_draft(reply_all=reply_all, current_user=account.current_user() or "")
        prefix = "Reply all" if reply_all else "Reply"
        self._open_prefilled_compose(draft, prefix, email.subject)

    def open_forward(self):
        email = self._selected_email()
        if email is None:
            return
        draft = email.forward_draft()
        try:
            draft["attachments"] = get_attachments_with_data(email.id, include_inline=False)
        except Exception as exc:
            self.view.show_status(f"Could not load the attachments: {exc}", 5000)
        self._open_prefilled_compose(draft, "Forward", email.subject)

    def on_compose_closed(self):
        if self.compose is not None:
            self.compose.deleteLater()
            self.compose = None

    def on_mail_queued(self):
        self._reload()  # Show it in Sent (and remove a sent draft) right away
        self.view.show_status("Message queued – it will be sent in a moment.", 8000)
        self.refresh_now()
        if self.view.animation_enabled():
            self.view.play_send_animation()

    # --- Account -----------------------------------------------------------
    def logout(self):
        if not self.view.confirm_logout():
            return
        # Logging out removes all local mail, drafts included, so only offer to discard
        if self.compose is not None:
            if not self.compose.confirm_close(allow_save=False):
                return
            self.compose.close()

        # Stop the background thread before deleting the data it uses
        self.view.show_status("Logging out…")
        self.stop_worker()

        account.sign_out()
        self.mailbox.clear()
        self.contacts.clear()
        self.view.set_custom_folders([], "Inbox")
        self.view.clear_search()
        self.open_folder("Inbox")
        self.view.clear_status()
        self.view.set_sync_status("Signed out")

        # Keep Qt from quitting while the main window is hidden
        app = QApplication.instance()
        app.setQuitOnLastWindowClosed(False)
        self.view.hide()
        signed_in = LoginController(self.view).run()
        app.setQuitOnLastWindowClosed(True)
        if signed_in:
            self.view.set_account(account.current_user())
            self.view.set_sync_status("Connecting…")
            self.view.show()
            self.start_worker()
        else:
            self.view.close()

    # --- Closing -----------------------------------------------------------
    def request_close(self):
        """The user wants to quit: check the draft, then stop the sync before closing."""
        if not self._closing:
            if self.compose is not None and not self.compose.confirm_close():
                return
            self._closing = True
            if self.compose is not None:
                self.compose.close()

        if self.worker is not None and self.worker.isRunning():
            # Hide right away so closing feels instant; the app quits once the thread
            # has stopped (see on_worker_finished). It stops at the next mail, not the next sync step.
            self.worker.requestInterruption()
            self.view.hide()
        else:
            self._close_view()

    def on_worker_finished(self):
        if self._closing:
            self._close_view()

    def _close_view(self):
        self._search_tasks.wait_all(3000)
        self._db_tasks.wait_all(3000)
        self.spam.wait_for_tasks(3000)
        self.view.allow_close()
        # Close on the next event-loop turn, not from inside the current closeEvent
        QTimer.singleShot(0, self.view.close)
        # A hidden window closing doesn't always trigger quit-on-last-window-closed, so quit explicitly
        QTimer.singleShot(0, QApplication.quit)
