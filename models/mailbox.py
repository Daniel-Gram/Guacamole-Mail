"""In-memory state of the mail list: which folder is open, the search and the selection."""

from typing import Dict, List, Optional

from models.email import Email

# Database folder name -> label shown in the sidebar
FOLDERS = {"Inbox": "Inbox", "Outbox": "Sent", "Spam": "Spam", "Trash": "Trash"}


class Mailbox:
    def __init__(self):
        self.emails: List[Email] = []
        self.folder = "Inbox"
        self.query = ""
        self.selected_id: Optional[int] = None

    def set_emails(self, emails: List[Email]):
        self.emails = list(emails)

    def clear(self):
        self.emails = []
        self.query = ""
        self.selected_id = None

    def open_folder(self, folder: str):
        if folder not in FOLDERS:
            raise ValueError(f"Unknown folder: {folder}")
        if folder != self.folder:
            self.selected_id = None
        self.folder = folder

    def visible(self) -> List[Email]:
        """Mails in the open folder that match the search."""
        return [e for e in self.emails if e.folder == self.folder and e.matches(self.query)]

    def counts(self) -> Dict[str, int]:
        """Badge numbers per folder: unread inbox mail and outbox mail still waiting to be sent."""
        return {
            "Inbox": sum(1 for e in self.emails if e.is_unread),
            "Outbox": sum(1 for e in self.emails if e.folder == "Outbox" and not e.sent),
            "Spam": 0,
            "Trash": 0,
        }

    def empty_message(self) -> tuple[str, str]:
        """Title and subtitle for the reading pane when no mail is open."""
        if self.visible():
            return "Select an email to read", "Pick a message from the list on the left."
        if self.query.strip():
            return "No matches", "Try a different search."
        return "Nothing here yet", f"Your {FOLDERS[self.folder].lower()} folder is empty."
