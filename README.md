# GuacMail 🥑

*Fresh mail, every day.*

GuacMail is a lightweight, cross-platform desktop email client built with Python, PySide6 (Qt 6), and SQLite. It connects to any standard IMAP/SMTP provider (Gmail, Outlook, iCloud, custom mail servers, etc.) and keeps your mail synced locally on a background thread.

**Download ready-to-use installers** for **macOS** (`.dmg`), **Windows** (`.exe`), and **Linux** (`.AppImage`):  
👉 **[guacmail.nielsthorsen.net](https://guacmail.nielsthorsen.net/)**

---

## Features

- **Full mailbox management** — Inbox, Drafts, Sent, Spam, Trash, and custom user folders (*My Folders*) with unread badges, move/copy, and server-side Trash/restore/delete sync.
- **Gap-free background sync** — Syncs INBOX, Sent, and the server's spam folder sequentially in chunks of 50 on a background thread (`QThread`), never skipping new messages even when 50+ arrive at once, and backfilling older mail automatically on first sign-in.
- **Rich HTML reading & attachments** — Renders HTML emails safely in `QWebEngineView` (JavaScript disabled) with inline `cid:` images, file attachment open/save, drag-and-drop attaching, drafts, Reply, Reply all, and Forward.
- **Smart search & filters** — Collapsible filter panel with date presets & custom calendar ranges, sender/subject filters, unread & attachment toggles, current-folder vs. all-folders scope, and sorting. Also supports search operators (`from:`, `to:`, `subject:`, `after:`, `before:`, `date:`, `has:attachment`, `is:unread`, `in:all`, `-exclude`, and `"exact phrases"`).
- **Contacts** — Local address book with search, create/edit/delete, one-click saving from emails, and live recipient autocomplete in Compose.
- **Built-in spam filter** — Local, configurable spam filtering with English & Danish word rules plus allow/block lists (details below).
- **Cross-platform polish** — OS-aware keyboard shortcuts (`Cmd` on macOS, `Ctrl` on Windows/Linux), native TLS certificate verification via `truststore`, and clean shutdown without interrupting mid-mail.

---

## Spam filter

Every new incoming mail is sorted into Inbox or Spam by our own filter. That includes mail from Gmail's own spam folder: the mail server's verdict is ignored. The checks run in order, and the first one that decides wins:

1. The sender is on the **allowed** list, or is one of your contacts → Inbox
2. You have written to the sender before, or the mail replies to a mail you sent → Inbox
3. The sender (or their `@domain`) is on the **blocked** list → Spam
4. The mail contains enough typical spam phrases (the **word filter**) → Spam
5. Otherwise → Inbox

The word filter (`mailFunctions/spam_words.py`) holds hand-written English and Danish phrases. Each phrase gives 1–4 points, plus a few signs in how the mail is written (subject in capitals, `"!!!"`, big money amounts, shortened links). A mail goes to Spam at 5 points by default, so one ordinary word like `"free"` or `"tilbud"` is never enough on its own. The English phrases are inspired by Apache SpamAssassin's phrase rules. There is no public Danish list, so the Danish part covers scams common in Denmark (parcel fees, MitID, SKAT, banks, prizes).

Under **File → Spam filter…** you can manage the blocked and allowed lists, turn the word filter on or off, set how many points make a mail spam, and use **Re-check mail** to sort Inbox and Spam again. Re-check never moves mail you moved yourself. You can also right-click a mail and choose **Mark as spam…** / **Not spam…**. Sorting only happens in the app: the copy on the server stays where it is.

---

## Keyboard shortcuts

| Action | macOS | Windows / Linux |
| --- | --- | --- |
| New message | `Cmd+N` | `Ctrl+N` |
| Search | `Cmd+F` | `Ctrl+F` |
| Check for new mail | `Cmd+R` / `F5` | `F5` / `Ctrl+R` |
| Reply / Reply all | `Cmd+Shift+R` / `Cmd+Option+R` | `Ctrl+Shift+R` / `Ctrl+Alt+R` |
| Forward | `Cmd+Shift+F` | `Ctrl+Shift+F` |
| Send (in Compose) | `Cmd+Return` | `Ctrl+Enter` |
| Save draft (in Compose) | `Cmd+S` | `Ctrl+S` |
| New folder | `Cmd+Shift+N` | `Ctrl+Shift+N` |
| Move to Trash / Delete | `⌫` / `Delete` | `Delete` |
| Quit | `Cmd+Q` | `Ctrl+Q` |

---

## Running from source

Requires **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**.

```sh
git clone https://github.com/Daniel-Gram/Guacamole-Mail.git
cd Guacamole-Mail
uv run main.py
```

### Running tests

```sh
uv run pytest -v
```

---

## Project structure

The app follows a clean **Model–View–Controller** layout:

```text
├── main.py                  # Entry point
├── models/                  # Pure Python models (email, mailbox, search, contacts, sync worker)
├── views/                   # PySide6 Qt widgets, theme, HTML mail renderer, dialogs
├── controllers/             # Connects views to models and background sync
├── mailFunctions/           # IMAP/SMTP sync, server actions, spam filter & word rules
├── SQL/                     # SQLite database schema and queries
└── tests/                   # Automated pytest suite
```
