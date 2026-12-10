from imapclient import IMAPClient
from imapclient.imapclient import JUNK, SENT
import email
import mimetypes
import re
from email.policy import default
import ssl
import truststore
from SQL.database import (
    get_credentials, get_sync_state, known_message_ids, mark_on_server, save_email, save_sync_state,
)
from email.utils import parsedate_to_datetime
from models.attachment import safe_filename
from mailFunctions import spam_filter
from mailFunctions.spam_filter import classify


def _ssl_context():
  # Default context: verifies the certificate and hostname.
  return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def verify_login(user, password, host_imap):
  """Tests the login against the IMAP server. Raises an exception if it fails."""
  with IMAPClient(host_imap, ssl=True, ssl_context=_ssl_context(), timeout=10) as client:
    client.login(user, password)
  return True


def _attachments(msg, body_parts, body_html):
  """
  The files attached to a message: every leaf part except the body we show.
  Walks the whole tree, since inline images usually sit deep inside (mixed > alternative > related).
  Images the HTML shows through "cid:" are marked inline, so they are drawn inside the mail
  instead of being listed as files.
  """
  html_lower = (body_html or "").lower()
  result = []
  for part in msg.walk():
    if part.is_multipart() or any(part is body for body in body_parts):
      continue
    filename = part.get_filename()
    content_type = part.get_content_type()
    if not filename and content_type in ("text/plain", "text/html") and part.get_content_disposition() != "attachment":
      continue  # Another version of the body text, not a file
    data = part.get_payload(decode=True) or b""
    content_id = str(part.get("Content-ID", "")).strip().strip("<>")
    if not filename:
      ext = mimetypes.guess_extension(content_type) or ""
      filename = f"attachment-{len(result) + 1}{ext}"
    inline = bool(content_id) and f"cid:{content_id.lower()}" in html_lower
    result.append({
        "filename": safe_filename(str(filename)),  # Never trust a name from the sender
        "content_type": content_type,
        "content_id": content_id,
        "inline": inline,
        "data": data,
    })
  return result


def _parse_message(raw_bytes, msg_id, db_folder, email_sent):
  """Turns a raw RFC822 message into the dict that save_email() expects."""
  msg = email.message_from_bytes(raw_bytes, policy=default)

  body = ""
  body_html = ""

  # Get plain text and HTML separately; we store both
  plain_part = msg.get_body(preferencelist=("plain",))
  html_part = msg.get_body(preferencelist=("html",))

  if plain_part:
    body = plain_part.get_content()
  if html_part:
    body_html = html_part.get_content()

  # Fallback: if there is only HTML, make a simple plain-text version
  if not body and body_html:
    body = re.sub(r"<[^>]+>", "", body_html).strip()

  raw_date = str(msg.get("Date", ""))
  try:
    date_for_db = parsedate_to_datetime(raw_date).strftime("%Y-%m-%d %H:%M:%S")
  except Exception:
    date_for_db = raw_date

  return {
      "message_id": (str(msg.get("Message-ID") or "").strip().strip("<>") or str(msg_id)),
      "from": str(msg.get("From", "Unknown sender")),
      "to": str(msg.get("To", "")),
      "cc": str(msg.get("Cc", "")),
      "bcc": str(msg.get("Bcc", "")),
      "subject": str(msg.get("Subject", "(no subject)")),
      "date": date_for_db,
      "body": body,
      "body_html": body_html,
      "folder": db_folder,
      "email_sent": email_sent,
      "attachments": _attachments(msg, (plain_part, html_part), body_html),
      # Which mail this answers: a reply to one of our own mails is never spam
      "in_reply_to": str(msg.get("In-Reply-To", "")).strip().strip("<>"),
  }


HEADER_FETCH = "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]"
SYNC_BATCH = 50      # Mails synced per sequential chunk (headers + bodies)
DOWNLOAD_BATCH = 10  # Full messages fetched per request, so big attachments don't pile up in memory


def _message_id_from_header(fetched, uid):
  """The Message-ID from a header-only fetch; falls back to the UID like _parse_message does."""
  for key, value in fetched.items():
    if isinstance(key, bytes) and key.startswith(b"BODY[") and isinstance(value, bytes):
      header = email.message_from_bytes(value, policy=default)
      return str(header.get("Message-ID") or "").strip().strip("<>") or str(uid)
  return str(uid)


def _never_stop():
  return False


def _select_uidvalidity(select_info) -> int:
  """Extracts UIDVALIDITY from IMAPClient.select_folder()'s return dict (0 if unavailable)."""
  if not isinstance(select_info, dict):
    return 0
  raw = select_info.get(b"UIDVALIDITY")
  if raw is None:
    raw = select_info.get("UIDVALIDITY")
  try:
    return int(raw) if raw is not None else 0
  except (TypeError, ValueError):
    return 0


def _chunks_newest_first(uids, size=SYNC_BATCH):
  """Yields slices of ascending `uids` from the newest end backwards, at most `size` per chunk."""
  end = len(uids)
  while end > 0:
    start = max(0, end - size)
    yield uids[start:end]
    end = start


def _sync_uid_chunk(client, uids, db_folder, email_sent, role, should_stop):
  """
  Syncs one chunk of UIDs (up to SYNC_BATCH). Returns (new_saved, completed).
  completed is False if should_stop() cut the chunk short.
  """
  if not uids:
    return 0, True
  if should_stop():
    return 0, False

  # Step 1: only the Message-ID headers (a few bytes each). PEEK so nothing is marked as read.
  headers = client.fetch(uids, [HEADER_FETCH])
  present_uids = [uid for uid in uids if uid in headers]
  message_ids = {uid: _message_id_from_header(headers[uid], uid) for uid in present_uids}
  known = known_message_ids(message_ids.values())
  if should_stop():
    return 0, False

  # Step 2: download the full message (with attachments) only for mail we don't have yet
  new_uids = []
  for uid in present_uids:
    if message_ids[uid] in known:
      # Already stored, e.g. a mail we sent ourselves: link it to its copy on the server
      mark_on_server(message_ids[uid], role)
    else:
      new_uids.append(uid)

  new_saved = 0
  spam_ctx = spam_filter.load_context() if (new_uids and role in ("INBOX", "JUNK") and classify is spam_filter.classify) else None
  for start in range(0, len(new_uids), DOWNLOAD_BATCH):
    if should_stop():
      return new_saved, False
    batch = new_uids[start:start + DOWNLOAD_BATCH]
    response = client.fetch(batch, ["RFC822"])
    for uid in batch:
      if should_stop():
        return new_saved, False
      if uid not in response:
        continue  # Deleted on the server in the meantime
      parsed_mail = _parse_message(response[uid][b"RFC822"], uid, db_folder, email_sent)
      parsed_mail["server_folder"] = role
      if role in ("INBOX", "JUNK"):
        # New incoming mail goes through our spam filter, also mail the server put in its own spam
        # folder (we decide ourselves). Only the local folder changes: the server copy stays where it
        # is (server_folder), so Trash/delete still work on it.
        try:
          if spam_ctx is not None:
            is_spam, reason = classify(parsed_mail, spam_ctx)
          else:
            is_spam, reason = classify(parsed_mail)
        except Exception as exc:
          print(f"Spam filter failed, keeping the mail in Inbox: {exc}")
          is_spam, reason = False, ""
        if is_spam:
          parsed_mail["folder"] = "Spam"
          parsed_mail["spam_reason"] = reason
      if save_email(parsed_mail):
        new_saved += 1
      else:
        mark_on_server(parsed_mail["message_id"], role)

  return new_saved, True


def _backfill_older_uids(
    client, older_uids, db_folder, email_sent, role, uidvalidity, highest_uid, lowest_uid,
    should_stop=_never_stop, on_batch=None, should_pause=_never_stop,
):
  """Sequentially downloads older UIDs (< lowest_uid) in chunks of SYNC_BATCH, newest first."""
  if not older_uids:
    save_sync_state(role, uidvalidity, highest_uid, lowest_uid, True)
    return 0

  total_saved = 0
  oldest_uid = older_uids[0]
  for chunk in _chunks_newest_first(older_uids, SYNC_BATCH):
    if should_stop() or should_pause():
      break
    saved, completed = _sync_uid_chunk(client, chunk, db_folder, email_sent, role, should_stop)
    total_saved += saved
    if not completed:
      return total_saved
    lowest_uid = chunk[0]
    backfill_done = lowest_uid <= oldest_uid
    save_sync_state(role, uidvalidity, highest_uid, lowest_uid, backfill_done)
    if on_batch is not None and saved > 0:
      on_batch()

  return total_saved


def _backfill_folder(
    client, imap_folder, db_folder, email_sent, role,
    should_stop=_never_stop, on_batch=None, should_pause=_never_stop,
):
  """Resumes backfilling older mails in an IMAP folder, SYNC_BATCH (50) at a time."""
  state = get_sync_state(role)
  if state["backfill_done"] or state["lowest_uid"] <= 0:
    return 0

  select_info = client.select_folder(imap_folder, readonly=True)
  server_uv = _select_uidvalidity(select_info)
  saved_uv = state["uidvalidity"]
  if saved_uv and server_uv and saved_uv != server_uv:
    # UIDs were invalidated by the server; reset so the next sync scans from scratch
    save_sync_state(role, server_uv, 0, 0, False)
    return 0

  msg_ids = sorted(client.search(["ALL"]))
  older_uids = [uid for uid in msg_ids if uid < state["lowest_uid"]]
  uidvalidity = server_uv or saved_uv
  return _backfill_older_uids(
      client, older_uids, db_folder, email_sent, role, uidvalidity,
      state["highest_uid"], state["lowest_uid"], should_stop, on_batch, should_pause,
  )


def _sync_folder(
    client, imap_folder, db_folder, email_sent, role,
    should_stop=_never_stop, on_batch=None, should_pause=_never_stop, backfill=True,
):
  """
  Syncs an IMAP folder into a local DB folder in sequential chunks of SYNC_BATCH (50).
  Never skips new mail even when more than 50 arrive between syncs, and on first login fetches
  all older mails sequentially 50 at a time. Returns how many new mails were saved.
  role ('INBOX', 'SENT' or 'JUNK') is stored as server_folder, so deletes find the mail on the server.
  should_stop is checked between mails; each mail is saved on its own, so stopping early is safe.
  """
  select_info = client.select_folder(imap_folder, readonly=True)
  server_uv = _select_uidvalidity(select_info)

  msg_ids = sorted(client.search(["ALL"]))
  state = get_sync_state(role)
  saved_uv = state["uidvalidity"]
  highest_uid = state["highest_uid"]
  lowest_uid = state["lowest_uid"]
  backfill_done = bool(state["backfill_done"])

  # If the server reset UIDs (UIDVALIDITY changed), re-sync from scratch (duplicates are still skipped by Message-ID).
  if saved_uv and server_uv and saved_uv != server_uv:
    highest_uid = 0
    lowest_uid = 0
    backfill_done = False

  uidvalidity = server_uv or saved_uv

  if not msg_ids:
    if not backfill_done or uidvalidity != saved_uv:
      save_sync_state(role, uidvalidity, highest_uid, lowest_uid, True)
    return 0

  total_saved = 0

  if highest_uid == 0 and lowest_uid == 0 and not backfill_done:
    # First sync for this folder: fetch the newest SYNC_BATCH (50) first so recent mail shows up right away
    first_chunk = msg_ids[-SYNC_BATCH:]
    saved, completed = _sync_uid_chunk(client, first_chunk, db_folder, email_sent, role, should_stop)
    total_saved += saved
    if not completed:
      return total_saved
    highest_uid = first_chunk[-1]
    lowest_uid = first_chunk[0]
    backfill_done = lowest_uid <= msg_ids[0]
    save_sync_state(role, uidvalidity, highest_uid, lowest_uid, backfill_done)
    if on_batch is not None and saved > 0:
      on_batch()
  else:
    # Incremental sync: fetch ALL UIDs newer than highest_uid (never capped at 50)
    new_uids = [uid for uid in msg_ids if uid > highest_uid]
    if new_uids:
      for chunk in _chunks_newest_first(new_uids, SYNC_BATCH):
        saved, completed = _sync_uid_chunk(client, chunk, db_folder, email_sent, role, should_stop)
        total_saved += saved
        if not completed:
          # Do not advance highest_uid until all chunks of new_uids succeed, so nothing is ever skipped
          return total_saved
        if on_batch is not None and saved > 0:
          on_batch()
      highest_uid = new_uids[-1]
      if lowest_uid == 0:
        lowest_uid = new_uids[0]
      save_sync_state(role, uidvalidity, highest_uid, lowest_uid, backfill_done)
    elif uidvalidity != saved_uv:
      save_sync_state(role, uidvalidity, highest_uid, lowest_uid, backfill_done)

  if backfill and not backfill_done:
    older_uids = [uid for uid in msg_ids if uid < lowest_uid]
    total_saved += _backfill_older_uids(
        client, older_uids, db_folder, email_sent, role, uidvalidity,
        highest_uid, lowest_uid, should_stop, on_batch, should_pause,
    )

  return total_saved


def check_for_new_email(should_stop=_never_stop, on_batch=None, should_pause=_never_stop):
  """
  Syncs INBOX, Sent and the server's spam folder.
  Pass 1 fetches all new mails (or the newest 50 on first login) for every folder so recent mail
  appears right away. Pass 2 sequentially backfills any remaining older mails 50 at a time on the
  same connection. Returns False if should_stop() cut it short.
  """
  if should_stop():
    return False
  creds = get_credentials()
  if not creds:
    return True

  with IMAPClient(creds["host_imap"], ssl=True, ssl_context=_ssl_context(), use_uid=True, timeout=30) as client:
    client.login(creds["mail_user"], creds["password"])

    folders = [("INBOX", "Inbox", 0, "INBOX")]
    # The Sent folder has different names per provider ("Sent", "[Gmail]/Sent Mail", ...)
    sent_folder = client.find_special_folder(SENT)
    if sent_folder:
      # Stored as "Outbox" (shown as "Sent") with email_sent=1 so it is never re-sent.
      folders.append((sent_folder, "Outbox", 1, "SENT"))

    # The server's own spam folder ("[Gmail]/Spam", "Junk", ...). We don't trust its verdict: every
    # new mail from it goes through our spam filter and lands in Inbox or Spam like any other mail.
    junk_folder = client.find_special_folder(JUNK)
    if junk_folder:
      folders.append((junk_folder, "Inbox", 0, "JUNK"))

    counts = {"INBOX": 0, "SENT": 0, "JUNK": 0}

    # Pass 1: all new mails (or newest 50 on first login) per folder
    for imap_folder, db_folder, email_sent, role in folders:
      counts[role] += _sync_folder(
          client, imap_folder, db_folder, email_sent, role,
          should_stop, on_batch, should_pause, False,
      )
      if should_stop():
        return False

    # Pass 2: sequentially backfill remaining older mails (50 at a time)
    for imap_folder, db_folder, email_sent, role in folders:
      if should_stop():
        return False
      if should_pause():
        break
      state = get_sync_state(role)
      if state["lowest_uid"] > 0 and not state["backfill_done"]:
        counts[role] += _backfill_folder(
            client, imap_folder, db_folder, email_sent, role,
            should_stop, on_batch, should_pause,
        )
        if should_stop():
          return False

    print(f"Sync finished: {counts['INBOX']} new inbox mails, {counts['JUNK']} new mails from the server's spam folder, "
          f"{counts['SENT']} new sent mails saved.")
    return True
