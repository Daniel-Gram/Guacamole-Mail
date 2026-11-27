"""The Email record the rest of the app works with (one row of the emails table)."""

import re
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass
class Email:
    id: int
    folder: str
    sender: str
    recipient: str
    cc: str
    bcc: str
    subject: str
    date: str
    body: str
    body_html: str
    read: bool
    sent: bool

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Email":
        """Builds an Email from a database row; NULL columns become empty strings."""
        return cls(
            id=row["id"],
            folder=row.get("folder") or "",
            sender=row.get("sender") or "",
            recipient=row.get("recipient") or "",
            cc=row.get("cc") or "",
            bcc=row.get("bcc") or "",
            subject=row.get("subject") or "",
            date=row.get("date_str") or "",
            body=row.get("body") or "",
            body_html=row.get("body_html") or "",
            read=bool(row.get("mark_read")),
            sent=bool(row.get("email_sent")),
        )

    @property
    def is_outgoing(self) -> bool:
        return self.folder == "Outbox"

    @property
    def is_unread(self) -> bool:
        return self.folder == "Inbox" and not self.read

    @property
    def correspondent(self) -> str:
        """The other party: the recipient for sent mail, otherwise the sender."""
        return self.recipient if self.is_outgoing else self.sender

    @property
    def display_name(self) -> str:
        """Only the name part of "Name <address>"."""
        who = self.correspondent
        return re.sub(r"\s*<[^>]*>\s*$", "", who).strip().strip('"') or who

    def matches(self, query: str) -> bool:
        """Case-insensitive search over the visible fields and the body."""
        query = query.strip().casefold()
        if not query:
            return True
        haystack = "\n".join((self.sender, self.recipient, self.subject, self.date, self.body))
        return query in haystack.casefold()
