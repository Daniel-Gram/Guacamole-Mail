import os
import sqlite3
import uuid
from typing import Any, Dict, List

DB_PATH = "SQL/mails.db"
ROOT_FOLDER_NAME = "My Folders"
RESERVED_FOLDER_NAMES = frozenset({"inbox", "drafts", "outbox", "sent", "spam", "trash", "my folders"})


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # Lets us access columns by name (e.g. row['subject'])
    return conn


def init_db():
    # Creates the tables if they do not exist yet.
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS emails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT UNIQUE,
                in_reply_to TEXT DEFAULT '',
                sender TEXT,
                recipient TEXT,
                cc TEXT DEFAULT '',
                bcc TEXT DEFAULT '',
                subject TEXT,
                date_str TEXT,
                body TEXT,
                body_html TEXT DEFAULT '',
                folder TEXT,
                mark_read BOOL,
                email_sent BOOL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Migration: add columns that are missing in an older database
        for col in (
            "in_reply_to TEXT DEFAULT ''",
            "cc TEXT DEFAULT ''",
            "bcc TEXT DEFAULT ''",
            "body_html TEXT DEFAULT ''",
            "email_sent BOOL DEFAULT 0",
        ):
            try:
                conn.execute(f"ALTER TABLE emails ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # The column already exists
        # server_folder: where the mail lives on the server ('INBOX', 'SENT', 'TRASH'),
        # or '' if it only exists on this computer (unsent mail, local copies).
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN server_folder TEXT DEFAULT ''")
            # One-time backfill for mail synced before the column existed
            conn.execute("UPDATE emails SET server_folder = 'INBOX' WHERE folder = 'Inbox'")
            conn.execute("UPDATE emails SET server_folder = 'SENT' WHERE folder = 'Outbox' AND email_sent = 1")
        except sqlite3.OperationalError:
            pass  # The column already exists
        # Deletes waiting to be done on the server (handled by the background thread)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                message_id TEXT NOT NULL,
                source TEXT NOT NULL,
                target TEXT DEFAULT '',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT DEFAULT ''
            )
        """)
        # Files attached to a mail. inline = an image shown inside the HTML body (cid:), not in the list.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                size INTEGER NOT NULL DEFAULT 0,
                content_id TEXT DEFAULT '',
                inline BOOL NOT NULL DEFAULT 0,
                data BLOB NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS attachments_email ON attachments (email_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS credentials (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                mail_user TEXT NOT NULL,
                password TEXT NOT NULL,
                host_imap TEXT NOT NULL,
                host_smtp TEXT NOT NULL,
                port_smtp INTEGER NOT NULL DEFAULT 465
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS folders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Address book (local only). Each email at most once; contacts without email are allowed.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS contacts_email ON contacts (lower(email)) WHERE email != ''")
        conn.commit()
    # Only the file owner may read the database, since it contains the password.
    os.chmod(DB_PATH, 0o600)


def save_email(email_data: Dict[str, Any]) -> bool:
    """
    Saves the mail in SQLite.
    INSERT OR IGNORE prevents duplicates if the message_id already exists.
    """
    with get_db() as conn:
        cur = conn.execute("""
            INSERT OR IGNORE INTO emails (message_id, in_reply_to, sender, recipient, cc, bcc, subject, date_str, body, body_html, folder, mark_read, email_sent, server_folder)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            email_data.get("message_id"),
            email_data.get("in_reply_to", ""),
            email_data.get("from"),
            email_data.get("to"),
            email_data.get("cc", ""),
            email_data.get("bcc", ""),
            email_data.get("subject"),
            email_data.get("date"),
            email_data.get("body"),
            email_data.get("body_html", ""),
            email_data.get("folder"),
            0,
            email_data.get("email_sent", 0),
            email_data.get("server_folder", ""),
        ))
        is_new = cur.rowcount > 0
        if is_new:
            _insert_attachments(conn, cur.lastrowid, email_data.get("attachments") or ())
        conn.commit()
        return is_new  # True if a new row was inserted


# --- Attachments --------------------------------------------------------------
def _insert_attachments(conn, email_id, attachments):
    """attachments: dicts with filename, content_type, data (bytes), and optionally content_id, inline."""
    for att in attachments:
        data = bytes(att["data"])
        conn.execute("""
            INSERT INTO attachments (email_id, filename, content_type, size, content_id, inline, data)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (email_id, att["filename"], att.get("content_type") or "application/octet-stream",
              len(data), att.get("content_id", ""), int(bool(att.get("inline"))), data))


def save_draft(draft_id, email_data: Dict[str, Any]) -> int:
    """
    Creates or updates a draft (folder 'Drafts', only on this computer) and replaces its attachments.
    draft_id None, or a draft that no longer exists, makes a new one. Returns the draft's id.
    """
    fields = (email_data.get("in_reply_to", ""), email_data.get("from", ""), email_data.get("to", ""),
              email_data.get("cc", ""), email_data.get("bcc", ""), email_data.get("subject", ""),
              email_data.get("date"), email_data.get("body", ""))
    with get_db() as conn:
        exists = draft_id is not None and conn.execute(
            "SELECT 1 FROM emails WHERE id = ? AND folder = 'Drafts'", (draft_id,)).fetchone()
        if exists:
            conn.execute("""
                UPDATE emails SET in_reply_to = ?, sender = ?, recipient = ?, cc = ?, bcc = ?, subject = ?,
                                  date_str = ?, body = ?
                WHERE id = ?
            """, (*fields, draft_id))
            conn.execute("DELETE FROM attachments WHERE email_id = ?", (draft_id,))
        else:
            cur = conn.execute("""
                INSERT INTO emails (message_id, in_reply_to, sender, recipient, cc, bcc, subject, date_str, body,
                                    body_html, folder, mark_read, email_sent, server_folder)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'Drafts', 1, 0, '')
            """, (email_data["message_id"], *fields))
            draft_id = cur.lastrowid
        _insert_attachments(conn, draft_id, email_data.get("attachments") or ())
        conn.commit()
        return draft_id


def get_attachments(email_id) -> List[Dict[str, Any]]:
    """Attachment details of a mail, without the file data."""
    with get_db() as conn:
        rows = conn.execute("""
            SELECT id, email_id, filename, content_type, size, content_id, inline
            FROM attachments WHERE email_id = ? ORDER BY id
        """, (email_id,))
        return [dict(row) for row in rows]


def get_attachment_data(ID) -> bytes | None:
    with get_db() as conn:
        row = conn.execute("SELECT data FROM attachments WHERE id = ?", (ID,)).fetchone()
        return bytes(row["data"]) if row else None


def get_attachments_with_data(email_id, include_inline=True) -> List[Dict[str, Any]]:
    """Attachments of a mail including the file data (for sending, forwarding and inline images)."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM attachments WHERE email_id = ? ORDER BY id", (email_id,))
        result = [dict(row) for row in rows]
    for att in result:
        att["data"] = bytes(att["data"])
    return [a for a in result if include_inline or not a["inline"]]


def _delete_attachments(conn, where_sql, params=()):
    conn.execute(f"DELETE FROM attachments WHERE email_id IN (SELECT id FROM emails WHERE {where_sql})", params)


def get_saved_emails() -> List[Dict[str, Any]]:
    init_db()
    """Returns all saved mails, newest first."""
    with get_db() as conn:
        cur = conn.cursor()
        # attachment_count: files shown in the list (not inline images). Never loads the file data.
        cur.execute("""
            SELECT emails.*,
                   (SELECT COUNT(*) FROM attachments a WHERE a.email_id = emails.id AND a.inline = 0)
                   AS attachment_count
            FROM emails ORDER BY date_str DESC
        """)
        return [dict(row) for row in cur.fetchall()]

def mark_read(ID):
    set_read(ID, True)


def set_read(ID, read: bool):
    """Marks a mail as read (True) or unread (False)."""
    with get_db() as conn:
        conn.execute("UPDATE emails SET mark_read = ? WHERE id = ?", (int(read), ID))
        conn.commit()


def _move_row_to_folder(conn, row, folder: str):
    """Moves an email row to folder, keeping server Trash/restore actions in sync."""
    server_folder = row["server_folder"] or ""
    if folder == "Trash" and server_folder in ("INBOX", "SENT"):
        # Also move it to the server's Trash
        _enqueue(conn, "trash", row["message_id"], server_folder, "TRASH")
        server_folder = "TRASH"
    elif row["folder"] == "Trash" and folder != "Trash" and server_folder == "TRASH":
        # Taken out of Trash: put it back where it came from on the server
        server_folder = "SENT" if row["email_sent"] else "INBOX"
        _enqueue(conn, "restore", row["message_id"], "TRASH", server_folder)
    conn.execute("""
        UPDATE emails
        SET mark_read = CASE WHEN folder = 'Outbox' THEN 1 ELSE mark_read END,
            folder = ?, server_folder = ?
        WHERE id = ?
    """, (folder, server_folder, row["id"]))


def move_email(ID, folder: str):
    """
    Moves a mail to another local folder.
    Sent mail leaving the Outbox is marked as read, so it does not show up as unread elsewhere.
    """
    if folder == "Outbox":
        # The background thread sends unsent Outbox mail, so never put other mail there
        raise ValueError("Mail cannot be moved or copied into the Outbox")
    with get_db() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id = ?", (ID,)).fetchone()
        if row is None:
            return
        _move_row_to_folder(conn, row, folder)
        conn.commit()


def delete_email(ID):
    """Deletes a mail for good. If it is on the server, it is deleted there too (by the background thread)."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id = ?", (ID,)).fetchone()
        if row is None:
            return
        if row["server_folder"]:
            _enqueue(conn, "delete", row["message_id"], row["server_folder"])
        _delete_attachments(conn, "id = ?", (ID,))
        conn.execute("DELETE FROM emails WHERE id = ?", (ID,))
        conn.commit()


def empty_trash() -> int:
    """Deletes every mail in Trash for good (on the server too, like delete_email). Returns how many."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM emails WHERE folder = 'Trash' ORDER BY id").fetchall()
        for row in rows:
            if row["server_folder"]:
                _enqueue(conn, "delete", row["message_id"], row["server_folder"])
        _delete_attachments(conn, "folder = 'Trash'")
        conn.execute("DELETE FROM emails WHERE folder = 'Trash'")
        conn.commit()
        return len(rows)


def mark_on_server(message_id: str, role: str):
    """Links a local mail to its server copy, e.g. a mail we sent that now shows up in the Sent folder."""
    with get_db() as conn:
        conn.execute("UPDATE emails SET server_folder = ? WHERE message_id = ? AND (server_folder IS NULL OR server_folder = '')",
                     (role, message_id))
        conn.commit()


# --- Server action queue ------------------------------------------------------
def _enqueue(conn, kind: str, message_id: str, source: str, target: str = ""):
    """kind: 'trash' / 'restore' (move from source to target) or 'delete' (remove from source)."""
    conn.execute("INSERT INTO pending_actions (kind, message_id, source, target) VALUES (?, ?, ?, ?)",
                 (kind, message_id, source, target))


def get_pending_actions() -> List[Dict[str, Any]]:
    """Queued server actions, oldest first."""
    with get_db() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM pending_actions ORDER BY id ASC")]


def finish_action(ID):
    with get_db() as conn:
        conn.execute("DELETE FROM pending_actions WHERE id = ?", (ID,))
        conn.commit()


def fail_action(ID, error: str):
    with get_db() as conn:
        conn.execute("UPDATE pending_actions SET attempts = attempts + 1, last_error = ? WHERE id = ?",
                     (error, ID))
        conn.commit()


def copy_email(ID, folder: str) -> int | None:
    """
    Copies a mail into another local folder and returns the new row's id (None if the mail is gone).
    The copy gets its own message_id, since message_id must be unique.
    """
    if folder == "Outbox":
        # The background thread sends unsent Outbox mail, so never put other mail there
        raise ValueError("Mail cannot be moved or copied into the Outbox")
    with get_db() as conn:
        row = conn.execute("SELECT * FROM emails WHERE id = ?", (ID,)).fetchone()
        if row is None:
            return None
        copy_id = f"{row['message_id'] or ID}.copy-{uuid.uuid4().hex[:12]}"
        cur = conn.execute("""
            INSERT INTO emails (message_id, in_reply_to, sender, recipient, cc, bcc, subject, date_str, body, body_html, folder, mark_read, email_sent, server_folder)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
        """, (  # A copy only exists locally (server_folder ''), so deleting it never touches the server
            copy_id, row["in_reply_to"] or "", row["sender"], row["recipient"], row["cc"], row["bcc"], row["subject"],
            row["date_str"], row["body"], row["body_html"], folder,
            1 if row["folder"] == "Outbox" else row["mark_read"],
            row["email_sent"],
        ))
        conn.execute("""
            INSERT INTO attachments (email_id, filename, content_type, size, content_id, inline, data)
            SELECT ?, filename, content_type, size, content_id, inline, data FROM attachments WHERE email_id = ?
        """, (cur.lastrowid, ID))
        conn.commit()
        return cur.lastrowid

# Get latest email based on date_str
def known_message_ids(message_ids) -> set:
    """Which of these Message-IDs are already stored (lets the sync skip downloading them)."""
    ids = [m for m in message_ids if m]
    if not ids:
        return set()
    with get_db() as conn:
        placeholders = ",".join("?" * len(ids))
        rows = conn.execute(f"SELECT message_id FROM emails WHERE message_id IN ({placeholders})", ids)
        return {row["message_id"] for row in rows}


def get_latest_email(folder: str | None = None) -> Dict[str, Any] | None:
  init_db()
  with get_db() as conn:
    cur = conn.cursor()
    if folder:
      cur.execute("SELECT * FROM emails WHERE folder = ? ORDER BY date_str DESC LIMIT 1", (folder,))
    else:
      cur.execute("SELECT * FROM emails ORDER BY date_str DESC LIMIT 1")
    row = cur.fetchone()
    return dict(row) if row else None

def get_outbox_mails() -> Dict[str, Any] | None:
    with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT * FROM emails 
                WHERE folder = 'Outbox' AND email_sent = 0 
                ORDER BY id ASC
                """
            )
            rows = cur.fetchall()
            return [dict(row) for row in rows]

def mark_sent_mails(ID):
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
        UPDATE emails 
        SET email_sent = 1 
        WHERE id = ?
        """, (ID,))
        conn.commit()



def save_credentials(user: str, password: str, host_imap: str, host_smtp: str, port_smtp: int):
    """Saves the login details. There is only ever one row (id = 1)."""
    init_db()
    with get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO credentials (id, mail_user, password, host_imap, host_smtp, port_smtp)
            VALUES (1, ?, ?, ?, ?, ?)
        """, (user, password, host_imap, host_smtp, int(port_smtp)))
        conn.commit()


def get_credentials() -> Dict[str, Any] | None:
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM credentials WHERE id = 1").fetchone()
        return dict(row) if row else None


def clear_credentials():
    with get_db() as conn:
        conn.execute("DELETE FROM credentials")
        conn.commit()


def clear_emails():
    with get_db() as conn:
        conn.execute("DELETE FROM emails")
        conn.execute("DELETE FROM attachments")
        conn.execute("DELETE FROM pending_actions")
        conn.execute("DELETE FROM folders")
        conn.commit()


# --- Contacts -------------------------------------------------------------------
DUPLICATE_CONTACT = "A contact with this email already exists."


def get_contacts() -> List[Dict[str, Any]]:
    """All contacts, sorted by name (then email), ignoring case."""
    init_db()
    with get_db() as conn:
        rows = conn.execute("""
            SELECT * FROM contacts
            ORDER BY CASE WHEN name = '' THEN email ELSE name END COLLATE NOCASE, email COLLATE NOCASE
        """)
        return [dict(row) for row in rows]


def get_contact(ID) -> Dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (ID,)).fetchone()
        return dict(row) if row else None


def find_contact_by_email(email: str) -> Dict[str, Any] | None:
    email = (email or "").strip()
    if not email:
        return None
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM contacts WHERE lower(email) = lower(?)", (email,)).fetchone()
        return dict(row) if row else None


def create_contact(name: str, email: str = "", phone: str = "", notes: str = "") -> int:
    """Adds a contact and returns its id. Raises ValueError if the email is already in use."""
    init_db()
    try:
        with get_db() as conn:
            cur = conn.execute("INSERT INTO contacts (name, email, phone, notes) VALUES (?, ?, ?, ?)",
                               (name.strip(), email.strip(), phone.strip(), notes.strip()))
            conn.commit()
            return cur.lastrowid
    except sqlite3.IntegrityError:
        raise ValueError(DUPLICATE_CONTACT) from None


def update_contact(ID, name: str, email: str = "", phone: str = "", notes: str = ""):
    try:
        with get_db() as conn:
            conn.execute("UPDATE contacts SET name = ?, email = ?, phone = ?, notes = ? WHERE id = ?",
                         (name.strip(), email.strip(), phone.strip(), notes.strip(), ID))
            conn.commit()
    except sqlite3.IntegrityError:
        raise ValueError(DUPLICATE_CONTACT) from None


def delete_contact(ID):
    with get_db() as conn:
        conn.execute("DELETE FROM contacts WHERE id = ?", (ID,))
        conn.commit()


def clear_contacts():
    with get_db() as conn:
        conn.execute("DELETE FROM contacts")
        conn.commit()


# --- Custom folders (inside "My Folders") -----------------------------------
def _validate_custom_folder_name(name: str) -> str:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("Folder name cannot be empty.")
    if clean.casefold() in RESERVED_FOLDER_NAMES:
        raise ValueError(f'"{clean}" is a reserved folder name.')
    return clean


def get_folders() -> List[str]:
    """Returns all user-created folder names, sorted alphabetically."""
    init_db()
    with get_db() as conn:
        rows = conn.execute("SELECT name FROM folders ORDER BY name COLLATE NOCASE ASC").fetchall()
        return [row["name"] for row in rows]


def create_folder(name: str) -> str:
    """Creates a new custom folder inside My Folders and returns its saved name."""
    clean = _validate_custom_folder_name(name)
    init_db()
    with get_db() as conn:
        existing = conn.execute("SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if existing is not None:
            raise ValueError(f'A folder named "{clean}" already exists.')
        conn.execute("INSERT INTO folders (name) VALUES (?)", (clean,))
        conn.commit()
    return clean


def rename_folder(old_name: str, new_name: str) -> str:
    """Renames a custom folder and moves all of its emails to the new folder name."""
    old_clean = (old_name or "").strip()
    if old_clean.casefold() in RESERVED_FOLDER_NAMES:
        raise ValueError("Built-in folders cannot be renamed.")
    new_clean = _validate_custom_folder_name(new_name)
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT id, name FROM folders WHERE name = ? COLLATE NOCASE", (old_clean,)).fetchone()
        if row is None:
            raise ValueError(f'Folder "{old_clean}" does not exist.')
        if new_clean.casefold() != row["name"].casefold():
            conflict = conn.execute("SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE", (new_clean,)).fetchone()
            if conflict is not None:
                raise ValueError(f'A folder named "{new_clean}" already exists.')
        conn.execute("UPDATE folders SET name = ? WHERE id = ?", (new_clean, row["id"]))
        conn.execute("UPDATE emails SET folder = ? WHERE folder = ?", (new_clean, row["name"]))
        conn.commit()
    return new_clean


def delete_folder(name: str) -> int:
    """Deletes a custom folder and moves any messages inside it to Trash. Returns moved count."""
    clean = (name or "").strip()
    if clean.casefold() in RESERVED_FOLDER_NAMES:
        raise ValueError("Built-in folders cannot be deleted.")
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT id, name FROM folders WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row is None:
            raise ValueError(f'Folder "{clean}" does not exist.')
        emails = conn.execute("SELECT * FROM emails WHERE folder = ? ORDER BY id", (row["name"],)).fetchall()
        for email_row in emails:
            _move_row_to_folder(conn, email_row, "Trash")
        conn.execute("DELETE FROM folders WHERE id = ?", (row["id"],))
        conn.commit()
        return len(emails)
