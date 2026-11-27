"""Small presentation helpers shared by the views."""

from datetime import datetime


def friendly_date(raw):
    """'14:32' for today, 'Nov 12' for this year, otherwise '2024-03-01'."""
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return raw or ""
    now = datetime.now()
    if when.date() == now.date():
        return when.strftime("%H:%M")
    if when.year == now.year:
        return f"{when:%b} {when.day}"
    return when.strftime("%Y-%m-%d")


def full_date(raw):
    """'Wed, Nov 11, 2026 at 19:18' for the reading pane."""
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return raw or ""
    return f"{when:%a, %b} {when.day}, {when:%Y at %H:%M}"


def set_property(widget, name, value=True):
    """Sets a dynamic property and re-applies the stylesheet so it takes effect."""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def human_size(num_bytes):
    """'512 B', '12 KB', '3.4 MB'."""
    num_bytes = int(num_bytes or 0)
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"
