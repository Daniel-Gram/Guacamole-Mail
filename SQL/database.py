import os
import sqlite3
import sys
import uuid
from typing import Any, Dict, List


def _default_db_path() -> str:
    """When packaged as a .app/.exe, store mails.db in the OS app-data folder (never inside the read-only bundle)."""
    if not getattr(sys, "frozen", False):
        return "SQL/mails.db"
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/GuacMail")
    elif sys.platform == "win32":
        base = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "GuacMail")
    else:
        base = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "GuacMail")
    return os.path.join(base, "mails.db")


DB_PATH = _default_db_path()
ROOT_FOLDER_NAME = "My Folders"
RESERVED_FOLDER_NAMES = frozenset({"inbox", "drafts", "outbox", "sent", "spam", "trash", "my folders"})
_INITIALIZED_DB_KEY = None  # (abspath, st_ino) of the last initialized SQLite file


def get_db():
    parent = os.path.dirname(DB_PATH)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row  # Lets us access columns by name (e.g. row['subject'])
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _db_file_key():
    if DB_PATH == ":memory:":
        return None
    try:
        abs_path = os.path.abspath(DB_PATH)
        st = os.stat(abs_path)
        return (abs_path, st.st_ino)
    except OSError:
        return None


def init_db():
    global _INITIALIZED_DB_KEY
    key = _db_file_key()
    if key is not None and key == _INITIALIZED_DB_KEY:
        return
    # Creates the tables if they do not exist yet.
    with get_db() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError:
            pass  # Read-only or unsupported filesystem; default journal mode still works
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
            "spam_reason TEXT DEFAULT ''",  # Why the spam filter put it in Spam ('' = not filtered)
        ):
            try:
                conn.execute(f"ALTER TABLE emails ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass  # The column already exists
        # server_folder: where the mail lives on the server ('INBOX', 'SENT', 'TRASH', 'JUNK'),
        # or '' if it only exists on this computer (unsent mail, local copies).
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN server_folder TEXT DEFAULT ''")
            # One-time backfill for mail synced before the column existed
            conn.execute("UPDATE emails SET server_folder = 'INBOX' WHERE folder = 'Inbox'")
            conn.execute("UPDATE emails SET server_folder = 'SENT' WHERE folder = 'Outbox' AND email_sent = 1")
        except sqlite3.OperationalError:
            pass  # The column already exists
        # user_sorted: the user moved this mail by hand, so "Re-check mail" leaves it alone
        try:
            conn.execute("ALTER TABLE emails ADD COLUMN user_sorted BOOL DEFAULT 0")
            # One-time backfill: mail in Spam without a filter reason was put there by hand
            conn.execute("UPDATE emails SET user_sorted = 1 WHERE folder = 'Spam' AND spam_reason = ''")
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
        # Spam filter lists. pattern is an address (anna@x.com) or a whole domain (@x.com).
        conn.execute("""
            CREATE TABLE IF NOT EXISTS spam_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pattern TEXT NOT NULL,
                list TEXT NOT NULL CHECK (list IN ('block', 'allow')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS spam_rules_pattern ON spam_rules (lower(pattern))")
        # Simple key/value app settings (e.g. the word filter's on/off and threshold)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        # Per-folder IMAP sync progress: tracks highest/lowest synced UID so new mail is never
        # skipped (even when >50 arrive at once) and older mail can backfill 50 at a time.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS folder_sync_state (
                role TEXT PRIMARY KEY,
                uidvalidity INTEGER NOT NULL DEFAULT 0,
                highest_uid INTEGER NOT NULL DEFAULT 0,
                lowest_uid INTEGER NOT NULL DEFAULT 0,
                backfill_done BOOL NOT NULL DEFAULT 0
            )
        """)
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS emails_folder_date ON emails (folder, date_str DESC)")
        except sqlite3.OperationalError:
            pass
        conn.commit()
    # Only the file owner may read the database, since it contains the password.
    os.chmod(DB_PATH, 0o600)
    _INITIALIZED_DB_KEY = _db_file_key()


def save_email(email_data: Dict[str, Any]) -> bool:
    """
    Saves the mail in SQLite.
    INSERT OR IGNORE prevents duplicates if the message_id already exists.
    """
    with get_db() as conn:
        cur = conn.execute("""
            INSERT OR IGNORE INTO emails (message_id, in_reply_to, sender, recipient, cc, bcc, subject, date_str, body, body_html, folder, mark_read, email_sent, server_folder, spam_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            email_data.get("spam_reason", ""),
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
        # attachment_count & attachment_names: files shown in the list (not inline images). Never loads file data.
        cur.execute("""
            SELECT emails.*,
                   COALESCE(att.attachment_count, 0) AS attachment_count,
                   COALESCE(att.attachment_names, '') AS attachment_names
            FROM emails
            LEFT JOIN (
                SELECT email_id,
                       COUNT(*) AS attachment_count,
                       GROUP_CONCAT(filename, ' ') AS attachment_names
                FROM attachments
                WHERE inline = 0
                GROUP BY email_id
            ) att ON att.email_id = emails.id
            ORDER BY emails.date_str DESC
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
    if folder == "Trash" and server_folder in ("INBOX", "SENT", "JUNK"):
        # Also move it to the server's Trash
        _enqueue(conn, "trash", row["message_id"], server_folder, "TRASH")
        server_folder = "TRASH"
    elif row["folder"] == "Trash" and folder != "Trash" and server_folder == "TRASH":
        # Taken out of Trash: put it back where it came from on the server
        server_folder = "SENT" if row["email_sent"] else "INBOX"
        _enqueue(conn, "restore", row["message_id"], "TRASH", server_folder)
    # Leaving Spam (or being put there by hand) clears the filter's old reason
    conn.execute("""
        UPDATE emails
        SET mark_read = CASE WHEN folder = 'Outbox' THEN 1 ELSE mark_read END,
            spam_reason = CASE WHEN ? = 'Spam' THEN spam_reason ELSE '' END,
            folder = ?, server_folder = ?, user_sorted = 1
        WHERE id = ?
    """, (folder, folder, server_folder, row["id"]))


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
    found = set()
    with get_db() as conn:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            rows = conn.execute(f"SELECT message_id FROM emails WHERE message_id IN ({placeholders})", chunk)
            found.update(row["message_id"] for row in rows)
    return found


def get_sync_state(role: str) -> Dict[str, int]:
    """Saved IMAP sync cursors for a folder role ('INBOX', 'SENT', 'JUNK')."""
    init_db()
    with get_db() as conn:
        row = conn.execute(
            "SELECT uidvalidity, highest_uid, lowest_uid, backfill_done FROM folder_sync_state WHERE role = ?",
            (role,),
        ).fetchone()
    if row is None:
        return {"uidvalidity": 0, "highest_uid": 0, "lowest_uid": 0, "backfill_done": 0}
    return dict(row)


def save_sync_state(role: str, uidvalidity: int, highest_uid: int, lowest_uid: int, backfill_done: bool) -> None:
    init_db()
    with get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO folder_sync_state (role, uidvalidity, highest_uid, lowest_uid, backfill_done)
            VALUES (?, ?, ?, ?, ?)
        """, (role, int(uidvalidity or 0), int(highest_uid or 0), int(lowest_uid or 0), int(bool(backfill_done))))
        conn.commit()


def has_incomplete_backfill() -> bool:
    """True if any synced folder still has older mails left to download."""
    init_db()
    with get_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM folder_sync_state WHERE lowest_uid > 0 AND backfill_done = 0 LIMIT 1"
        ).fetchone()
        return row is not None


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
        conn.execute("DELETE FROM folder_sync_state")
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


def get_contact_emails() -> set:
    """Lowercased set of all non-empty contact email addresses (one query for batch checks)."""
    init_db()
    with get_db() as conn:
        rows = conn.execute("SELECT lower(email) AS email FROM contacts WHERE email != ''").fetchall()
        return {row["email"].strip() for row in rows if row["email"]}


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


# --- Spam filter lists and settings --------------------------------------------
SPAM_LISTS = ("block", "allow")


def normalize_spam_pattern(pattern: str) -> str:
    """
    Cleans up a list entry: "Anna <Anna@X.com>" -> "anna@x.com", "x.com" or "@X.com" -> "@x.com".
    Raises ValueError if it is neither an address nor a domain.
    """
    from email.utils import parseaddr
    text = (pattern or "").strip()
    addr = (parseaddr(text)[1] or text).strip().lower()
    if not addr or " " in addr:
        raise ValueError("Enter an email address (anna@example.com) or a domain (@example.com).")
    if "@" not in addr:
        addr = "@" + addr  # A bare domain
    local, _, domain = addr.rpartition("@")
    if "." not in domain or domain.startswith(".") or domain.endswith(".") or "@" in local:
        raise ValueError("Enter an email address (anna@example.com) or a domain (@example.com).")
    return addr


def get_spam_rules(list_name: str | None = None) -> List[Dict[str, Any]]:
    """Rules sorted by pattern; only one list ('block' or 'allow') if list_name is given."""
    init_db()
    with get_db() as conn:
        if list_name:
            rows = conn.execute("SELECT * FROM spam_rules WHERE list = ? ORDER BY pattern", (list_name,))
        else:
            rows = conn.execute("SELECT * FROM spam_rules ORDER BY list, pattern")
        return [dict(row) for row in rows]


def add_spam_rule(pattern: str, list_name: str) -> str:
    """
    Puts a sender or domain on the block or allow list and returns the saved pattern.
    A pattern is on at most one list, so adding it to one list takes it off the other.
    """
    if list_name not in SPAM_LISTS:
        raise ValueError(f"Unknown list: {list_name}")
    clean = normalize_spam_pattern(pattern)
    init_db()
    with get_db() as conn:
        conn.execute("DELETE FROM spam_rules WHERE lower(pattern) = ?", (clean,))
        conn.execute("INSERT INTO spam_rules (pattern, list) VALUES (?, ?)", (clean, list_name))
        conn.commit()
    return clean


def remove_spam_rule(ID):
    with get_db() as conn:
        conn.execute("DELETE FROM spam_rules WHERE id = ?", (ID,))
        conn.commit()


def clear_spam_rules():
    with get_db() as conn:
        conn.execute("DELETE FROM spam_rules")
        conn.commit()


def move_sender_mail(pattern: str, from_folder: str, to_folder: str, reason: str = "") -> int:
    """
    Moves every mail from a sender (or domain) out of one folder into another, e.g. Inbox -> Spam after
    blocking them. Returns how many moved. reason is stored as spam_reason when moving into Spam.
    """
    from mailFunctions.spam_filter import match_sender  # Lazy: avoids an import cycle
    clean = normalize_spam_pattern(pattern)
    with get_db() as conn:
        # Select only the lightweight columns needed (never load body/body_html for thousands of rows)
        rows = conn.execute(
            "SELECT id, message_id, sender, folder, email_sent, server_folder FROM emails WHERE folder = ? ORDER BY id",
            (from_folder,),
        ).fetchall()
        moved = [row for row in rows if match_sender(row["sender"], [clean])]
        if not moved:
            return 0

        pending_rows = []
        update_rows = []
        new_reason = reason if to_folder == "Spam" else ""
        for row in moved:
            server_folder = row["server_folder"] or ""
            if to_folder == "Trash" and server_folder in ("INBOX", "SENT", "JUNK"):
                pending_rows.append(("trash", row["message_id"], server_folder, "TRASH"))
                server_folder = "TRASH"
            elif row["folder"] == "Trash" and to_folder != "Trash" and server_folder == "TRASH":
                server_folder = "SENT" if row["email_sent"] else "INBOX"
                pending_rows.append(("restore", row["message_id"], "TRASH", server_folder))
            update_rows.append((to_folder, server_folder, new_reason, row["id"]))

        if pending_rows:
            conn.executemany(
                "INSERT INTO pending_actions (kind, message_id, source, target) VALUES (?, ?, ?, ?)",
                pending_rows,
            )
        conn.executemany(
            """
            UPDATE emails
            SET mark_read = CASE WHEN folder = 'Outbox' THEN 1 ELSE mark_read END,
                folder = ?, server_folder = ?, spam_reason = ?, user_sorted = 1
            WHERE id = ?
            """,
            update_rows,
        )
        conn.commit()
        return len(moved)


_OUR_SENT_MAIL = "(server_folder = 'SENT' OR (folder = 'Outbox' AND email_sent = 1))"


def known_correspondents() -> set:
    """Lowercased addresses we have sent mail to (To, Cc and Bcc of our sent mail)."""
    from email.utils import getaddresses
    with get_db() as conn:
        rows = conn.execute(f"SELECT recipient, cc, bcc FROM emails WHERE {_OUR_SENT_MAIL}").fetchall()
    result = set()
    for row in rows:
        for field in (row["recipient"], row["cc"], row["bcc"]):
            # One field at a time: getaddresses() returns nothing at all if any field it is given is malformed
            for _name, addr in getaddresses([field or ""]):
                if "@" in addr:
                    result.add(addr.strip().lower())
    return result


def is_reply_to_our_mail(in_reply_to: str) -> bool:
    """True if in_reply_to is the Message-ID of a mail we sent."""
    message_id = (in_reply_to or "").strip().strip("<>")
    if not message_id:
        return False
    with get_db() as conn:
        row = conn.execute(f"SELECT 1 FROM emails WHERE message_id = ? AND {_OUR_SENT_MAIL}",
                           (message_id,)).fetchone()
        return row is not None


def sent_message_ids() -> set:
    """Set of all Message-IDs of mail we sent (one query for fast batch spam checks)."""
    init_db()
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT message_id FROM emails WHERE {_OUR_SENT_MAIL} AND message_id IS NOT NULL AND message_id != ''"
        ).fetchall()
        return {row["message_id"].strip().strip("<>") for row in rows}


def get_filtered_mail() -> List[Dict[str, Any]]:
    """
    Mail the spam filter may sort again ("Re-check mail"): mail in Inbox or Spam that the user has
    never moved by hand. A mail the user moved (e.g. "Not spam") keeps the user's choice.
    """
    with get_db() as conn:
        rows = conn.execute("""
            SELECT * FROM emails
            WHERE folder IN ('Inbox', 'Spam') AND NOT user_sorted
            ORDER BY id
        """)
        return [dict(row) for row in rows]


def refile_email(ID, folder: str, spam_reason: str = ""):
    """
    The spam filter moves a mail between Inbox and Spam. Only local: the server copy stays where it is,
    and user_sorted stays 0, so a later re-check may move it again.
    """
    if folder not in ("Inbox", "Spam"):
        raise ValueError("The spam filter only moves mail between Inbox and Spam")
    with get_db() as conn:
        conn.execute("UPDATE emails SET folder = ?, spam_reason = ? WHERE id = ? AND folder IN ('Inbox', 'Spam')",
                     (folder, spam_reason if folder == "Spam" else "", ID))
        conn.commit()


def refile_emails_batch(changes: List[tuple]) -> None:
    """
    Applies many (email_id, folder, spam_reason) refiles in a single SQLite transaction.
    Used by Re-check mail so thousands of mails update in milliseconds instead of thousands of commits.
    """
    if not changes:
        return
    params = []
    for email_id, folder, spam_reason in changes:
        if folder not in ("Inbox", "Spam"):
            raise ValueError("The spam filter only moves mail between Inbox and Spam")
        params.append((folder, spam_reason if folder == "Spam" else "", email_id))
    with get_db() as conn:
        conn.executemany(
            "UPDATE emails SET folder = ?, spam_reason = ? WHERE id = ? AND folder IN ('Inbox', 'Spam')",
            params,
        )
        conn.commit()


def get_setting(key: str, default: str = "") -> str:
    init_db()
    with get_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value) -> None:
    init_db()
    with get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
        conn.commit()
