"""Helpers for attachment files that the controller writes to disk."""

import os
import re

# Characters that are not allowed (or are risky) in filenames on Linux, macOS and Windows
_UNSAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def safe_filename(name: str, fallback: str = "attachment") -> str:
    """
    A filename that is safe to write: no folders (so "../../.bashrc" can't escape the target
    folder), no control or reserved characters, and never empty, "." or "..".
    """
    name = (name or "").replace("\\", "/")
    name = os.path.basename(name)
    name = _UNSAFE.sub("_", name).strip().strip(".")
    return name[:200] or fallback
