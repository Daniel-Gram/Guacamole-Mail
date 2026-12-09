"""
Decides whether an incoming mail is spam. Checks run from cheapest to most expensive; the first that decides wins:

  1. sender on the allow list (address or @domain)  -> not spam
  2. sender is one of your contacts                  -> not spam
  3. sender on the block list                        -> spam
  4. the mail server already flagged it (X-Spam-Flag / X-Spam-Status)  -> spam
  5. the local AI model (offline, DistilBERT in ONNX) -> spam if its probability >= the threshold
     (only for mail that looks English: the model was trained on English mail only)
  6. otherwise                                       -> not spam

Anything that goes wrong (no model file, a broken model) ends in "not spam", so real mail is never hidden.
"""

import json
import re
import sys
import threading
from email.utils import parseaddr
from pathlib import Path
from typing import Iterable

from SQL.database import find_contact_by_email, get_setting, get_spam_rules

AI_ENABLED_KEY = "ai_spam_enabled"
AI_THRESHOLD_KEY = "ai_spam_threshold"
DEFAULT_THRESHOLD = 0.8  # High on purpose: a real mail in Spam is worse than a spam in the Inbox
MAX_BODY_CHARS = 4000


def sender_address(sender: str) -> str:
    """The bare, lowercased address of a "Name <addr>" sender."""
    return (parseaddr(sender or "")[1] or "").strip().lower()


def match_sender(sender: str, patterns: Iterable[str]) -> bool:
    """True if the sender's address equals a pattern, or its domain matches an "@domain" pattern."""
    addr = sender_address(sender)
    if not addr or "@" not in addr:
        return False
    domain = "@" + addr.rpartition("@")[2]
    for pattern in patterns:
        p = (pattern or "").strip().lower()
        if p == addr or (p.startswith("@") and p == domain):
            return True
    return False


def server_flagged_spam(headers: dict | None) -> bool:
    """The provider's own filter (SpamAssassin, Rspamd, ...) marked it as spam."""
    headers = headers or {}
    if str(headers.get("X-Spam-Flag", "")).strip().upper().startswith("YES"):
        return True
    return bool(re.match(r"\s*yes\b", str(headers.get("X-Spam-Status", "")), re.IGNORECASE))


def ai_enabled() -> bool:
    return get_setting(AI_ENABLED_KEY, "1") == "1"


def ai_threshold() -> float:
    try:
        value = float(get_setting(AI_THRESHOLD_KEY, str(DEFAULT_THRESHOLD)))
    except ValueError:
        return DEFAULT_THRESHOLD
    return min(max(value, 0.5), 0.99)


# Common English function words. "i", "for" and "at" are left out: they are just as common in Danish.
_ENGLISH_WORDS = frozenset("""
a the and to of you your is in this that it on with are be we our have has will from or not can by as
an was were would should could do does did if but all any about please here there their they them my me
""".split())
# Common Danish function words. Some English words are also Danish ("to" = two), so a mail only counts
# as English when its English words outnumber its Danish ones.
_DANISH_WORDS = frozenset("""
og det er at jeg du ikke til med på en et af har vi kan den som men der mig dig hej tak fra om skal vil
han hun de jer os min din sin vores jeres også eller hvis når så nu her hvad hvor hvordan godt lige bare
""".split())
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def looks_english(text: str) -> bool:
    """
    The AI model only learned English mail and calls almost anything else (Danish included) spam,
    so it only judges text that looks English: at least 2 common English words, at least 8% of
    all words, and more English than Danish function words.
    """
    words = [w.lower() for w in _WORD_RE.findall(text[:MAX_BODY_CHARS])]
    if not words:
        return False
    hits = sum(1 for w in words if w in _ENGLISH_WORDS)
    danish = sum(1 for w in words if w in _DANISH_WORDS)
    return hits >= 2 and hits / len(words) >= 0.08 and hits > danish


def _plain_text(mail: dict) -> str:
    body = mail.get("body") or ""
    if not body.strip():
        body = re.sub(r"<[^>]+>", " ", mail.get("body_html") or "")
    return re.sub(r"\s+", " ", body).strip()


# --- Local AI model ---------------------------------------------------------------
def model_dir() -> Path:
    """assets/spam_model, both when running from source and inside a PyInstaller build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "spam_model"


class LocalSpamModel:
    """DistilBERT spam classifier run with ONNX Runtime. Loaded on first use, then kept in memory."""

    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory) if directory else model_dir()
        self._session = None
        self._tokenizer = None
        self._spam_index = 1
        self._lock = threading.Lock()  # The sync thread and the UI may both ask
        self.load_error = ""

    def available(self) -> bool:
        return all((self.directory / name).is_file() for name in ("model.onnx", "tokenizer.json", "labels.json"))

    def _load(self):
        if self._session is not None:
            return
        import onnxruntime as ort  # Imported lazily: only needed when the AI filter actually runs
        from tokenizers import Tokenizer

        info = json.loads((self.directory / "labels.json").read_text())
        self._spam_index = info["labels"].index("spam")
        tokenizer = Tokenizer.from_file(str(self.directory / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=int(info.get("max_tokens", 512)))
        tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2  # Leave the rest of the CPU to the app
        self._session = ort.InferenceSession(str(self.directory / "model.onnx"), options,
                                             providers=["CPUExecutionProvider"])
        self._tokenizer = tokenizer

    def predict(self, subject: str, body: str) -> float:
        """Probability (0-1) that the mail is spam."""
        import numpy as np

        with self._lock:
            self._load()
            text = f"Subject: {subject or ''}\n\n{(body or '')[:MAX_BODY_CHARS]}"
            enc = self._tokenizer.encode(text)
            feeds = {
                "input_ids": np.array([enc.ids], dtype=np.int64),
                "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
            }
            logits = self._session.run(["logits"], feeds)[0][0]
        exp = np.exp(logits - logits.max())
        return float(exp[self._spam_index] / exp.sum())

    def status(self) -> str:
        """Short text for the settings dialog."""
        if not self.available():
            return "Model file missing (run scripts/export_spam_model.py)"
        if self.load_error:
            return f"Could not load the model: {self.load_error}"
        return "Ready (runs offline on this computer)"


_shared_model = None


def shared_model() -> LocalSpamModel:
    """One model for the whole app, so the 67 MB file is only loaded once."""
    global _shared_model
    if _shared_model is None:
        _shared_model = LocalSpamModel()
    return _shared_model


# --- The filter ---------------------------------------------------------------------
def classify(mail: dict, model=None, use_ai: bool | None = None, threshold: float | None = None) -> tuple[bool, str]:
    """
    mail: the dict from inbox._parse_message (from, subject, body, body_html, spam_headers).
    Returns (is_spam, reason). reason explains a spam verdict, e.g. "Blocked sender" or "AI: 93% spam".
    """
    sender = mail.get("from") or ""
    rules = get_spam_rules()
    allowed = [r["pattern"] for r in rules if r["list"] == "allow"]
    blocked = [r["pattern"] for r in rules if r["list"] == "block"]

    if match_sender(sender, allowed):
        return False, ""
    addr = sender_address(sender)
    if addr and find_contact_by_email(addr):
        return False, ""
    if match_sender(sender, blocked):
        return True, "Blocked sender"
    if server_flagged_spam(mail.get("spam_headers")):
        return True, "Flagged by your mail server"

    if use_ai is None:
        use_ai = ai_enabled()
    if not use_ai:
        return False, ""
    subject, body = mail.get("subject") or "", _plain_text(mail)
    if not looks_english(f"{subject} {body}"):
        return False, ""
    model = model if model is not None else shared_model()
    if not model.available():
        return False, ""
    try:
        p_spam = model.predict(subject, body)
    except Exception as exc:
        model.load_error = str(exc)
        print(f"Spam model failed: {exc}")
        return False, ""
    if p_spam >= (threshold if threshold is not None else ai_threshold()):
        return True, f"AI: {round(p_spam * 100)}% spam"
    return False, ""
