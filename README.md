# GuacMail

Download installers for macOS, Windows, and Linux at [guacmail.nielsthorsen.net](https://guacmail.nielsthorsen.net/).

## Installation if website is down

### macOS
Download `GuacMail.dmg` (~218 MB), open it, and drag GuacMail to Applications.
The app is unsigned, so on first launch right-click it and pick Open (or allow it under System Settings > Privacy & Security).

### Windows
Download and run `GuacMail-Setup-0.1.0.exe` (~141 MB), then launch from the Start menu.
The installer is unsigned, so if SmartScreen warns you, click More info > Run anyway.

### Linux
Download `GuacMail-0.1.0-x86_64.AppImage` (~227 MB) and run it:

```sh
chmod +x GuacMail-0.1.0-x86_64.AppImage
./GuacMail-0.1.0-x86_64.AppImage
```

If it complains about FUSE, install `libfuse2t64` (Ubuntu 24.04+) or `libfuse2`, or run with `--appimage-extract-and-run`.
The current AppImage requires glibc 2.43+ (check with `ldd --version`).

## First login
Enter your email and password (IMAP/SMTP hosts are guessed automatically and can be edited). Gmail and other accounts with 2FA require an app password. The 50 newest messages load right away while older mail syncs in the background.

## Features

### Reading mail
- Syncs Inbox, Sent, and your provider's spam folder over IMAP with SSL. Only new mail is downloaded; the rest comes from the local cache.
- Fetches new mail in chunks of 50 in the background so nothing is skipped even when many mails arrive at once. Older mail is filled in automatically after the first sign-in.
- Displays HTML mail in a web view with JavaScript turned off, including inline (`cid:`) images.
- Attachments can be opened or saved.
- Unread mail is shown in bold with a green dot, folders show unread counts, and mail can be marked unread again.
- Keeps the scroll position in the mail list and avoids flickering in the reading pane while new mail arrives.

### Writing mail
- Compose with To, Cc, and Bcc, with contact suggestions as you type.
- Add attachments with a file picker or drag-and-drop (up to 25 MB).
- Reply, reply all, and forward (forward includes the original attachments).
- Save drafts with `Ctrl/Cmd+S` or when closing the compose window, and finish them later.
- Mail written without internet is queued in an offline outbox and sent automatically when the connection is back.
- Optional send animation.

### Folders
- Includes Inbox, Drafts, Sent, Spam, and Trash, plus your own folders under My Folders (create, rename, delete).
- Move or copy mail to any folder from the right-click menu.
- Trash syncs with the server, so deleting, restoring, and deleting permanently are also done on the server through a retry queue if it can't be reached. Empty Trash clears it in one go.

### Search
- Search bar (`Ctrl/Cmd+F`) that searches sender, recipients, subject, date, body, and attachment names, even in large mailboxes.
- Filter panel with date presets, a custom calendar range, sender and subject fields, unread and attachment toggles, current folder or all folders, and sorting.
- Search operators: `from:`, `to:`, `subject:`, `after:`, `before:`, `date:`, `has:attachment`, `is:unread`.

### Contacts
- Local address book with name, email, phone, and notes (search, add, edit, and delete).
- Save a sender as a contact from the right-click menu.
- Contacts are suggested in To, Cc, and Bcc, and are trusted by the spam filter.

### Spam filter

All incoming mail (including messages from your provider's spam folder) is sorted locally in this order:

1. Sender or `@domain` is blocked -> Spam
2. Sender is allowed or in your contacts -> Inbox
3. You've emailed the sender before, or it's a reply to mail you sent -> Inbox
4. Word filter reaches the spam threshold -> Spam
5. Otherwise -> Inbox

The word filter (`mailFunctions/spam_words.py`) uses English rules (inspired by SpamAssassin) and Danish rules targeting common scams (MitID, SKAT, parcel fees, banks, prizes). Phrases score 1-4 points along with basic formatting checks (all-caps subjects, `"!!!"`, large amounts, shortened links). Default threshold is 5 points.

Manage lists, threshold, and re-checking under File > Spam filter..., or right-click any message to mark/unmark spam. Sorting only happens locally and doesn't move messages on the server.

## Data storage

Installed builds store the SQLite database (login, mail, contacts, settings) here:

- Linux: `~/.local/share/GuacMail` (or `$XDG_DATA_HOME/GuacMail`)
- Windows: `%APPDATA%\GuacMail`
- macOS: `~/Library/Application Support/GuacMail`

Your password is stored unencrypted in this database, so don't use GuacMail on a shared computer account. When running from source, the database lives in `SQL/mails.db` (gitignored).
