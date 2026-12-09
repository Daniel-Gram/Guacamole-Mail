"""Carries out deletes on the mail server that were queued in the pending_actions table."""

from imapclient import IMAPClient
from imapclient.imapclient import JUNK, SENT, TRASH

from mailFunctions.inbox import _ssl_context
from SQL.database import fail_action, finish_action, get_credentials, get_pending_actions

MAX_ATTEMPTS = 5


class ServerActionError(Exception):
    """A queued action could not be done; the message is meant for the status bar."""


def _folder_name(client, role):
    """Turns a role ('INBOX', 'SENT', 'TRASH', 'JUNK') into this server's folder name."""
    if role == "INBOX":
        return "INBOX"
    special = {"SENT": SENT, "TRASH": TRASH, "JUNK": JUNK}.get(role)
    name = client.find_special_folder(special) if special else None
    if not name:
        raise ServerActionError(f"The server has no {role.title()} folder")
    return name


def _find(client, folder, message_id):
    """UIDs of the message in folder (opened for writing), found by its Message-ID header."""
    client.select_folder(folder, readonly=False)
    return client.search(["HEADER", "Message-ID", message_id])


def _move(client, uids, destination):
    if b"MOVE" in client.capabilities():
        client.move(uids, destination)
    else:
        client.copy(uids, destination)
        _delete(client, uids)


def _delete(client, uids):
    client.delete_messages(uids)
    if b"UIDPLUS" in client.capabilities():
        client.expunge(uids)  # Only our messages, not others flagged as deleted
    else:
        client.expunge()


def apply_action(client, action):
    """Does one queued action. A message that is no longer in the folder counts as done."""
    source = _folder_name(client, action["source"])
    if action["kind"] in ("trash", "restore"):
        # Resolve the destination first, so a missing Trash folder never ends in a real delete
        destination = _folder_name(client, action["target"])
        uids = _find(client, source, action["message_id"])
        if uids:
            _move(client, uids, destination)
    elif action["kind"] == "delete":
        uids = _find(client, source, action["message_id"])
        if uids:
            _delete(client, uids)
    else:
        raise ServerActionError(f"Unknown action: {action['kind']}")


def _never_stop():
    return False


def apply_pending_actions(client, should_stop=_never_stop):
    """
    Works through the queue, oldest first. Failed actions stay queued and are retried on the next
    sync; after MAX_ATTEMPTS they are dropped. Returns the error messages of this run.
    When should_stop() turns True the rest of the queue is left for the next sync.
    """
    errors = []
    for action in get_pending_actions():
        if should_stop():
            break
        try:
            apply_action(client, action)
        except Exception as exc:
            if action["attempts"] + 1 >= MAX_ATTEMPTS:
                finish_action(action["id"])
                errors.append(f"Gave up deleting a mail on the server: {exc}")
            else:
                fail_action(action["id"], str(exc))
                errors.append(str(exc))
            continue
        finish_action(action["id"])
    return errors


def process_pending_actions(should_stop=_never_stop):
    """Connects and runs the queue. Does nothing (no login) when the queue is empty."""
    if should_stop() or not get_pending_actions():
        return []
    creds = get_credentials()
    if not creds:
        return []
    with IMAPClient(creds["host_imap"], ssl=True, ssl_context=_ssl_context(), use_uid=True, timeout=30) as client:
        client.login(creds["mail_user"], creds["password"])
        return apply_pending_actions(client, should_stop)
