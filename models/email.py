"""The Email record the rest of the app works with (one row of the emails table)."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import formataddr, getaddresses, parseaddr
from typing import Any, Mapping, Optional

from models.search import match_query


def _format_quote_date(raw: str) -> str:
    try:
        when = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return raw or ""
    return f"{when:%a, %b} {when.day}, {when:%Y at %H:%M}"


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
    message_id: str = ""
    in_reply_to: str = ""
    attachment_count: int = 0  # Files listed with the mail (inline images not counted)
    attachment_names: str = ""  # Space-joined filenames for search
    spam_reason: str = ""  # Why the spam filter put it in Spam ('' if it didn't)
    _display_name_cache: Optional[str] = field(default=None, init=False, repr=False, compare=False)
    _search_cache: Any = field(default=None, init=False, repr=False, compare=False)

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
            message_id=row.get("message_id") or "",
            in_reply_to=row.get("in_reply_to") or "",
            attachment_count=row.get("attachment_count") or 0,
            attachment_names=row.get("attachment_names") or "",
            spam_reason=row.get("spam_reason") or "",
        )

    @property
    def is_outgoing(self) -> bool:
        """Mail we wrote (sent, waiting to be sent, or a draft): the list shows the recipient."""
        return self.folder in ("Outbox", "Drafts")

    @property
    def is_draft(self) -> bool:
        return self.folder == "Drafts"

    @property
    def is_spam(self) -> bool:
        return self.folder == "Spam"

    @property
    def is_unread(self) -> bool:
        # Sent mail is never unread
        return not self.is_outgoing and not self.read

    @property
    def correspondent(self) -> str:
        """The other party: the recipient for sent mail, otherwise the sender."""
        return self.recipient if self.is_outgoing else self.sender

    @property
    def display_name(self) -> str:
        """Only the name part of "Name <address>"."""
        if self._display_name_cache is not None:
            return self._display_name_cache
        who = self.correspondent
        name = re.sub(r"\s*<[^>]*>\s*$", "", who).strip().strip('"') or who
        self._display_name_cache = name
        return name

    def matches(self, query: str) -> bool:
        """Case-insensitive search supporting multiple terms, phrases, exclusions and operators."""
        return match_query(self, query)

    def reply_draft(self, reply_all: bool = False, current_user: str = "") -> dict[str, str]:
        """Builds pre-filled fields (to, cc, subject, body, in_reply_to) for a reply."""
        to = self.correspondent.strip()

        cc = ""
        if reply_all:
            to_addrs = {addr.casefold() for _name, addr in getaddresses([to]) if addr}
            own_addr = (parseaddr(current_user)[1] or current_user).strip().casefold()
            seen = set(to_addrs)
            if own_addr:
                seen.add(own_addr)

            extra = []
            for name, addr in getaddresses([self.recipient, self.cc]):
                key = addr.strip().casefold()
                if not key or key in seen:
                    continue
                seen.add(key)
                extra.append(formataddr((name, addr)) if name else addr)
            cc = ", ".join(extra)

        subj = self.subject.strip()
        if not subj:
            reply_subject = ""
        elif re.match(r"^re(\[\d+\])?:", subj, re.IGNORECASE):
            reply_subject = subj
        else:
            reply_subject = f"Re: {subj}"

        plain = self._plain_body()
        when = _format_quote_date(self.date)
        who = self.sender or to
        attribution = f"On {when}, {who} wrote:" if when else f"{who} wrote:"
        quoted = "\n".join(f"> {line}" if line else ">" for line in plain.splitlines())
        body = f"\n\n{attribution}\n{quoted}" if quoted else f"\n\n{attribution}"

        return {
            "to": to,
            "cc": cc,
            "subject": reply_subject,
            "body": body,
            "in_reply_to": self.message_id.strip("<>"),
        }

    def _plain_body(self) -> str:
        return self.body or re.sub(r"<[^>]+>", "", self.body_html).strip()

    def forward_draft(self) -> dict[str, str]:
        """Builds pre-filled fields (to, cc, subject, body, in_reply_to) for forwarding."""
        subj = self.subject.strip()
        if not subj:
            fwd_subject = ""
        elif re.match(r"^(fwd|fw)(\[\d+\])?:", subj, re.IGNORECASE):
            fwd_subject = subj
        else:
            fwd_subject = f"Fwd: {subj}"

        headers = []
        if self.sender:
            headers.append(f"From: {self.sender}")
        when = _format_quote_date(self.date)
        if when:
            headers.append(f"Date: {when}")
        if self.subject:
            headers.append(f"Subject: {self.subject}")
        if self.recipient:
            headers.append(f"To: {self.recipient}")
        if self.cc:
            headers.append(f"Cc: {self.cc}")

        plain = self._plain_body()
        header_block = "\n".join(headers)
        sections = ["---------- Forwarded message ---------"]
        if header_block:
            sections.append(header_block)
        if plain:
            sections.append(f"\n{plain}")
        fwd_body = "\n\n" + "\n".join(sections)

        return {
            "to": "",
            "cc": "",
            "subject": fwd_subject,
            "body": fwd_body,
            "in_reply_to": "",
        }
