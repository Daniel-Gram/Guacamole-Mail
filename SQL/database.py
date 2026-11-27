import os
import sqlite3
from typing import Any, Dict, List

DB_PATH = "SQL/mails.db"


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
            INSERT OR IGNORE INTO emails (message_id, in_reply_to, sender, recipient, cc, bcc, subject, date_str, body, body_html, folder, mark_read, email_sent)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        ))
        conn.commit()
        return cur.rowcount > 0  # True if a new row was inserted


def get_saved_emails() -> List[Dict[str, Any]]:
    init_db()
    """Returns all saved mails, newest first."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM emails ORDER BY date_str DESC")
        return [dict(row) for row in cur.fetchall()]

def mark_read(ID):
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
        UPDATE emails 
        SET mark_read = 1 
        WHERE id = ?
        """, (ID,))
        conn.commit()

# Get latest email based on date_str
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
        conn.commit()
