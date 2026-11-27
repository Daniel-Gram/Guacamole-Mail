"""Starts the Qt application: sign in if needed, then open the main window."""

import sys

from PySide6.QtWidgets import QApplication

from controllers.login_controller import LoginController
from controllers.main_controller import MainController
from models import account
from views import APP_NAME, theme


def run():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(theme.svg_icon(theme.AVOCADO_LOGO))
    app.setStyleSheet(theme.APP_STYLESHEET)

    if not account.is_signed_in() and not LoginController().run():
        sys.exit(0)

    controller = MainController()
    controller.show()
    sys.exit(app.exec())
