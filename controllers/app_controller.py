"""Starts the Qt application: sign in if needed, then open the main window."""

import ctypes
import ctypes.util
import os
import stat
import sys

import PySide6
from PySide6.QtWidgets import QApplication

from controllers.login_controller import LoginController
from controllers.main_controller import MainController
from models import account
from views import APP_NAME, theme


def _set_macos_app_name(name: str, *, update_dock: bool = False):
    """
    On macOS, running via python makes the Dock and menu bar show "Python" instead of the app name.
    Setting CFBundleName/CFBundleDisplayName + processName before QApplication sets the menu bar
    and bundle identity; updating LaunchServices after QApplication updates the Dock hover label.
    """
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary(ctypes.util.find_library("AppKit"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]

        def msg0(obj, sel):
            fn = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
            return fn(obj, objc.sel_registerName(sel))

        def msg1(obj, sel, a1, a1_type=ctypes.c_void_p):
            fn = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, a1_type)(("objc_msgSend", objc))
            return fn(obj, objc.sel_registerName(sel), a1)

        def msg2(obj, sel, a1, a2):
            fn = ctypes.CFUNCTYPE(
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
            )(("objc_msgSend", objc))
            return fn(obj, objc.sel_registerName(sel), a1, a2)

        def nsstr(text: str):
            return msg1(objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", text.encode("utf-8"), ctypes.c_char_p)

        ns_name = nsstr(name)
        if not update_dock:
            bundle = msg0(objc.objc_getClass(b"NSBundle"), b"mainBundle")
            info = msg0(bundle, b"infoDictionary")
            if info:
                msg2(info, b"setObject:forKey:", ns_name, nsstr("CFBundleName"))
                msg2(info, b"setObject:forKey:", ns_name, nsstr("CFBundleDisplayName"))
            proc_info = msg0(objc.objc_getClass(b"NSProcessInfo"), b"processInfo")
            if proc_info:
                msg1(proc_info, b"setProcessName:", ns_name)
        else:
            ls = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/LaunchServices"
            )
            ls._LSGetCurrentApplicationASN.restype = ctypes.c_void_p
            ls._LSGetCurrentApplicationASN.argtypes = []
            ls._LSSetApplicationInformationItem.restype = ctypes.c_int
            ls._LSSetApplicationInformationItem.argtypes = [
                ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
            ]
            key = ctypes.c_void_p.in_dll(ls, "_kLSDisplayNameKey").value
            asn = ls._LSGetCurrentApplicationASN()
            if asn and key:
                ls._LSSetApplicationInformationItem(-2, asn, key, ns_name, None)
    except Exception:
        pass  # Cosmetic only; never prevent the app from starting


def _unhide_macos_qt_plugins():
    """
    macOS (e.g. Finder/iCloud/uv on a dot-folder like .venv) can set the UF_HIDDEN flag on files
    inside .venv. Qt's plugin loader skips UF_HIDDEN files, causing:
      'Could not find the Qt platform plugin "cocoa" in ""'
    Clearing UF_HIDDEN on PySide6's Qt/plugins directory before QApplication starts fixes it permanently.
    """
    if sys.platform != "darwin" or getattr(sys, "frozen", False) or not hasattr(os, "chflags") or not hasattr(stat, "UF_HIDDEN"):
        return
    plugins_dir = os.path.join(os.path.dirname(PySide6.__file__), "Qt", "plugins")
    if not os.path.isdir(plugins_dir):
        return
    hidden = stat.UF_HIDDEN

    def _clear(path):
        try:
            st = os.stat(path)
            if st.st_flags & hidden:
                os.chflags(path, st.st_flags & ~hidden)
        except OSError:
            pass

    _clear(plugins_dir)
    for root, dirs, files in os.walk(plugins_dir):
        for name in (*dirs, *files):
            _clear(os.path.join(root, name))


def _set_windows_app_id(app_id: str):
    """Gives the app its own taskbar icon and group on Windows instead of grouping under python.exe."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass  # Cosmetic only; never prevent the app from starting


def run():
    _unhide_macos_qt_plugins()
    _set_windows_app_id("GuacMail.Desktop.App")
    _set_macos_app_name(APP_NAME)
    app = QApplication(sys.argv)
    _set_macos_app_name(APP_NAME, update_dock=True)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(theme.svg_icon(theme.AVOCADO_LOGO))
    app.setStyleSheet(theme.APP_STYLESHEET)

    if not account.is_signed_in() and not LoginController().run():
        sys.exit(0)

    controller = MainController()
    controller.show()
    sys.exit(app.exec())
