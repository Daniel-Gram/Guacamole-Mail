"""Handles the sign-in window: suggests servers and checks the login."""

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QDialog

from models import account, providers
from views.login_dialog import LoginDialog


class LoginController(QObject):
    def __init__(self, parent_window=None):
        super().__init__(parent_window)
        self.view = LoginDialog(parent_window)
        self.view.address_changed.connect(self.suggest_servers)
        self.view.login_requested.connect(self.sign_in)

    def run(self):
        """Shows the dialog modally. True if the user signed in."""
        accepted = self.view.exec() == QDialog.DialogCode.Accepted
        self.view.deleteLater()
        return accepted

    def suggest_servers(self, address):
        servers = providers.suggest_servers(address)
        if servers:
            self.view.set_servers(*servers)

    def sign_in(self, user, password, host_imap, host_smtp, port):
        self.view.set_busy(True)
        try:
            account.sign_in(user, password, host_imap, host_smtp, port)
        except account.LoginError as exc:
            self.view.show_error(str(exc))
            return
        finally:
            self.view.set_busy(False)
        self.view.accept()
