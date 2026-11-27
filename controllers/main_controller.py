"""Connects the main window to the mailbox state and the background sync."""

from datetime import datetime

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from controllers.compose_controller import ComposeController
from controllers.login_controller import LoginController
from models import account
from models.mailbox import FOLDERS, Mailbox
from models.sync_worker import MailWorker
from SQL.database import mark_read
from views.main_window import MainWindow


class MainController(QObject):
    def __init__(self):
        super().__init__()
        self.mailbox = Mailbox()
        self.view = MainWindow(FOLDERS)
        self.worker = None
        self.compose = None
        self._closing = False

        self.view.folder_selected.connect(self.open_folder)
        self.view.search_changed.connect(self.search)
        self.view.selection_changed.connect(self.show_selected_email)
        self.view.compose_requested.connect(self.open_compose)
        self.view.reply_requested.connect(self.open_reply)
        self.view.forward_requested.connect(self.open_forward)
        self.view.refresh_requested.connect(self.refresh_now)
        self.view.logout_requested.connect(self.logout)
        self.view.close_requested.connect(self.request_close)

        self.view.set_account(account.current_user())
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
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.start()

    def stop_worker(self):
        """Stops the sync thread and waits for it (blocks briefly)."""
        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None

    def refresh_now(self):
        if self.worker is not None:
            self.worker.refresh_now()
            self.view.set_sync_status("Checking for new mail…")

    def on_emails_loaded(self, emails):
        if self._closing:
            return
        self.mailbox.set_emails(emails)
        self.refresh_list()

    def on_synced(self):
        self.view.set_sync_status(f"Up to date · last checked {datetime.now():%H:%M}")

    def on_sync_error(self, message):
        if not self._closing:
            self.view.set_sync_status("Offline – will retry")
            self.view.show_status(message, 10000)

    # --- Mail list ---------------------------------------------------------
    def open_folder(self, folder):
        self.mailbox.open_folder(folder)
        self.refresh_list()

    def search(self, text):
        self.mailbox.query = text
        self.refresh_list()

    def refresh_list(self):
        self.view.show_emails(self.mailbox.visible(), self.mailbox.folder, self.mailbox.selected_id)
        self.view.set_folder_counts(self.mailbox.counts())
        self.show_selected_email()

    # --- Reading pane ------------------------------------------------------
    def show_selected_email(self):
        visible = self.mailbox.visible()
        row = self.view.selected_row()
        if row is None or not 0 <= row < len(visible):
            self.mailbox.selected_id = None
            self.view.show_empty_state(*self.mailbox.empty_message())
            return

        email = visible[row]
        self.mailbox.selected_id = email.id

        # Opening a mail marks it as read
        if email.is_unread:
            try:
                mark_read(email.id)
                email.read = True
                self.view.update_row(row, email)
                self.view.set_folder_counts(self.mailbox.counts())
            except Exception as exc:
                self.view.show_status(f"Could not mark as read: {exc}", 5000)

        self.view.show_email(email)

    # --- Compose -----------------------------------------------------------
    def open_compose(self):
        if self.compose is None:
            self.compose = ComposeController(self.view)
            self.compose.queued.connect(self.on_mail_queued)
            self.compose.closed.connect(self.on_compose_closed)
        self.compose.show()

    def _selected_email(self):
        visible = self.mailbox.visible()
        row = self.view.selected_row()
        if row is None or not 0 <= row < len(visible):
            return None
        return visible[row]

    def _open_prefilled_compose(self, draft, prefix, subject):
        if self.compose is not None:
            if not self.compose.confirm_discard():
                return
            self.compose.close()

        draft["title"] = f"{prefix}: {subject}" if subject else prefix
        self.compose = ComposeController(self.view, reply_to=draft)
        self.compose.queued.connect(self.on_mail_queued)
        self.compose.closed.connect(self.on_compose_closed)
        self.compose.show()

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
        self._open_prefilled_compose(email.forward_draft(), "Forward", email.subject)

    def on_compose_closed(self):
        if self.compose is not None:
            self.compose.deleteLater()
            self.compose = None

    def on_mail_queued(self):
        self.view.show_status("Message queued – it will be sent in a moment.", 8000)
        self.refresh_now()
        if self.view.animation_enabled():
            self.view.play_send_animation()

    # --- Account -----------------------------------------------------------
    def logout(self):
        if not self.view.confirm_logout():
            return
        if self.compose is not None:
            if not self.compose.confirm_discard():
                return
            self.compose.close()

        # Stop the background thread before deleting the data it uses
        self.view.show_status("Logging out…")
        self.stop_worker()

        account.sign_out()
        self.mailbox.clear()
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
            if self.compose is not None and not self.compose.confirm_discard():
                return
            self._closing = True
            if self.compose is not None:
                self.compose.close()

        if self.worker is not None and self.worker.isRunning():
            # The window closes once the thread has finished (see on_worker_finished)
            self.worker.requestInterruption()
            self.view.set_finishing()
        else:
            self._close_view()

    def on_worker_finished(self):
        if self._closing:
            self._close_view()

    def _close_view(self):
        self.view.allow_close()
        # Close on the next event-loop turn, not from inside the current closeEvent
        QTimer.singleShot(0, self.view.close)
