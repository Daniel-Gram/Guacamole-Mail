"""In-memory state of the mail list: which folder is open, the search and the selection."""

from typing import Dict, List, Optional

from models.email import Email
from models.search import SearchFilter

# Database folder name -> label shown in the sidebar
FOLDERS = {"Inbox": "Inbox", "Drafts": "Drafts", "Outbox": "Sent", "Spam": "Spam", "Trash": "Trash"}
ROOT_FOLDER = "My Folders"


class Mailbox:
    def __init__(self):
        self.emails: List[Email] = []
        self.custom_folders: List[str] = []
        self.folder = "Inbox"
        self.filters = SearchFilter()
        self.selected_id: Optional[int] = None

    @property
    def query(self) -> str:
        return self.filters.query

    @query.setter
    def query(self, value: str):
        self.filters.query = value or ""

    def set_filters(self, filters: SearchFilter):
        self.filters = filters

    def reset_filters(self):
        self.filters = SearchFilter()

    def set_emails(self, emails: List[Email]):
        self.emails = list(emails)

    def set_custom_folders(self, folders: List[str]):
        self.custom_folders = list(folders)
        if self.folder not in FOLDERS and self.folder not in self.custom_folders:
            self.folder = "Inbox"
            self.selected_id = None

    def clear(self):
        self.emails = []
        self.custom_folders = []
        self.filters = SearchFilter()
        self.selected_id = None

    def all_folders(self) -> Dict[str, str]:
        """All folder keys mapped to their sidebar display labels."""
        return {**FOLDERS, **{f: f for f in self.custom_folders}}

    def folder_label(self, folder: str) -> str:
        return FOLDERS.get(folder, folder)

    def is_custom_folder(self, folder: str) -> bool:
        return folder in self.custom_folders

    def can_modify_folder(self, folder: str) -> bool:
        """Only user-created folders inside My Folders can be renamed or deleted."""
        return folder in self.custom_folders

    def open_folder(self, folder: str):
        if folder not in FOLDERS and folder not in self.custom_folders:
            raise ValueError(f"Unknown folder: {folder}")
        if folder != self.folder:
            self.selected_id = None
        self.folder = folder

    def visible(self) -> List[Email]:
        """Mails matching the open folder (or all folders) and active search/filters, sorted."""
        return self.filters.apply(self.emails, self.folder)

    def counts(self) -> Dict[str, int]:
        """Badge numbers per folder: unread inbox/spam/custom mail and outbox mail waiting to be sent."""
        result = {"Inbox": 0, "Drafts": 0, "Outbox": 0, "Spam": 0, "Trash": 0}
        for folder in self.custom_folders:
            result[folder] = 0
        for e in self.emails:
            folder = e.folder
            if folder == "Drafts":
                result["Drafts"] += 1
            elif folder == "Outbox":
                if not e.sent:
                    result["Outbox"] += 1
            elif folder != "Trash" and folder in result and e.is_unread:
                result[folder] += 1
        return result

    def target_folders(self, email: Email) -> List[str]:
        """
        Folders a mail can be moved or copied to: every folder (custom ones included) except its own,
        the Outbox and Drafts (only the compose window makes drafts). A draft can only go to Trash.
        """
        if email.is_draft:
            return ["Trash"]
        return [f for f in self.all_folders() if f not in (email.folder, "Outbox", "Drafts")]

    def spam_action(self, email: Email) -> Optional[str]:
        """Spam menu item for a mail: "not_spam" in Spam, "spam" for received mail elsewhere, None otherwise."""
        if email.is_spam:
            return "not_spam"
        if email.is_outgoing or email.folder == "Trash":
            return None
        return "spam"

    def folder_email_count(self, folder: str) -> int:
        return sum(1 for e in self.emails if e.folder == folder)

    def trash_count(self) -> int:
        return sum(1 for e in self.emails if e.folder == "Trash")

    def can_delete_permanently(self, email: Email) -> bool:
        """Only mail in Trash can be deleted for good."""
        return email.folder == "Trash"

    def empty_message(self, has_visible: Optional[bool] = None) -> tuple[str, str]:
        """Title and subtitle for the reading pane when no mail is open."""
        if has_visible if has_visible is not None else bool(self.visible()):
            return "Select an email to read", "Pick a message from the list on the left."
        if self.filters.has_filtering():
            return "No matches", "Try a different search or clear your filters."
        label = self.folder_label(self.folder)
        display = label.lower() if self.folder in FOLDERS else f'"{label}"'
        return "Nothing here yet", f"Your {display} folder is empty."
