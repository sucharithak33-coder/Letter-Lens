"""
From a mailbox to a `Document` row.

    source.pull()  ->  raw RFC822 bytes  ->  attachments  ->  hash  ->  store  ->  Document  ->  ack

Everything after `pull()` is the same whichever transport delivered the message, so adding Microsoft
Graph is one more class with `pull()` and `acknowledge()`.

Acknowledge last: a message is only marked done once its attachments are stored and their rows
exist. Combined with the unique hash, redelivery is then harmless and loss is impossible.
"""

import email
import email.policy
import hashlib
import imaplib
import logging
import mimetypes
import shutil
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from ..models import Document, DocumentStream, record

logger = logging.getLogger(__name__)

# What we can read. Anything else becomes an exception for a person rather than being dropped.
READABLE_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "text/plain": ".txt",
}


@dataclass
class Attachment:
    filename: str
    mime_type: str
    data: bytes


@dataclass
class Message:
    message_id: str
    sender: str = ""
    subject: str = ""
    received_at: object = None
    attachments: list = field(default_factory=list)
    body_text: str = ""


@dataclass
class Pulled:
    """One item from a source: the raw bytes plus how to tell the source we have it."""

    raw: bytes
    ref: str
    is_bare_file: bool = False
    filename: str = ""


def guess_mime(filename):
    mime, _ = mimetypes.guess_type(filename)
    if filename.lower().endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return mime or "application/octet-stream"


def parse_message(raw):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    received = None
    if msg["Date"]:
        try:
            received = parsedate_to_datetime(str(msg["Date"]))
        except (TypeError, ValueError):
            received = None
    parsed = Message(
        message_id=str(msg["Message-ID"] or "").strip(),
        sender=str(msg["From"] or ""),
        subject=str(msg["Subject"] or ""),
        received_at=received or timezone.now(),
    )
    for part in msg.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if filename:
            parsed.attachments.append(
                Attachment(filename=filename, mime_type=part.get_content_type(), data=part.get_payload(decode=True) or b"")
            )
        elif part.get_content_type() == "text/plain" and not parsed.body_text:
            parsed.body_text = part.get_content()
    return parsed


def bare_file_message(filename, data):
    """A PDF dropped straight into the folder (e.g. scan-to-folder) has no envelope; give it a minimal one."""
    return Message(
        message_id=f"file:{filename}",
        sender="Scanned / dropped file",
        subject=Path(filename).stem,
        received_at=timezone.now(),
        attachments=[Attachment(filename=filename, mime_type=guess_mime(filename), data=data)],
    )


def sha256(data):
    return hashlib.sha256(data).hexdigest()


@transaction.atomic
def ingest_attachment(message, attachment, source_kind):
    """Create (or recognise) the Document for one attachment. Returns (document, created)."""
    digest = sha256(attachment.data)
    existing = Document.objects.select_for_update().filter(source_hash=digest).first()
    if existing:
        # Suppressing a duplicate must not hide it: "the hospital says they sent it three times" needs an answer.
        existing.duplicate_count += 1
        existing.last_duplicate_at = timezone.now()
        existing.save(update_fields=["duplicate_count", "last_duplicate_at"])
        record(existing, "duplicate_suppressed", f"Same file arrived again as '{attachment.filename}' from {message.sender}.")
        return existing, False

    mime = attachment.mime_type
    if mime == "application/octet-stream":
        mime = guess_mime(attachment.filename)

    doc = Document(
        source_kind=source_kind,
        message_id=message.message_id[:500],
        sender=message.sender[:300],
        subject=message.subject[:500],
        received_at=message.received_at,
        source_hash=digest,
        original_filename=attachment.filename[:300],
        mime_type=mime,
        size_bytes=len(attachment.data),
    )
    if len(attachment.data) > settings.MAX_ATTACHMENT_BYTES:
        doc.lifecycle = Document.Lifecycle.EXCEPTION
        doc.lifecycle_note = f"Attachment is {len(attachment.data) // 1024} KB, over the size limit; not stored."
    elif mime not in READABLE_TYPES:
        doc.lifecycle = Document.Lifecycle.EXCEPTION
        doc.lifecycle_note = f"Cannot read files of type {mime}. Open it in the original email."
        doc.file.save(attachment.filename, ContentFile(attachment.data), save=False)
    else:
        doc.file.save(attachment.filename, ContentFile(attachment.data), save=False)
    doc.save()
    # Every letter is in the practice inbox, whatever else happens to it.
    DocumentStream.objects.create(document=doc, stream="practice", opened_by="system")
    record(doc, "ingested", f"From {message.sender or 'unknown sender'}: {message.subject or attachment.filename}")
    if doc.lifecycle == Document.Lifecycle.EXCEPTION:
        record(doc, "exception_raised", doc.lifecycle_note)
    return doc, True


def ingest_message(message, source_kind):
    """All attachments of one message. A message with none is still recorded, as an exception."""
    if not message.attachments:
        if not message.body_text.strip():
            logger.warning("Message %s has no attachment and no body; skipped.", message.message_id)
            return []
        # Some senders paste the letter into the email body. Treat the body as the letter.
        message.attachments = [Attachment("email-body.txt", "text/plain", message.body_text.encode())]
    return [ingest_attachment(message, a, source_kind) for a in message.attachments]


# --- sources ----------------------------------------------------------------------------------


class FolderSource:
    """
    .eml, .pdf, .docx or .txt files dropped into a folder, the way a scan-to-folder printer delivers
    them. Files are moved to the processed folder on acknowledge.
    """

    kind = Document.SourceKind.FOLDER
    patterns = ("*.eml", "*.pdf", "*.docx", "*.txt")

    def __init__(self, folder=None, processed=None):
        self.folder = Path(folder or settings.INBOX_FOLDER)
        self.processed = Path(processed or settings.INBOX_PROCESSED_FOLDER)

    def pull(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        files = sorted({p for pattern in self.patterns for p in self.folder.glob(pattern)})
        for path in files:
            yield Pulled(raw=path.read_bytes(), ref=str(path), is_bare_file=path.suffix != ".eml", filename=path.name)

    def acknowledge(self, pulled):
        self.processed.mkdir(parents=True, exist_ok=True)
        src = Path(pulled.ref)
        dest = self.processed / src.name
        if dest.exists():
            dest = self.processed / f"{src.stem}-{timezone.now():%Y%m%d%H%M%S}{src.suffix}"
        shutil.move(str(src), dest)


class ImapSource:
    """
    A real (test) mailbox, read-only.

    The mailbox is opened with `readonly=True` and messages fetched with BODY.PEEK, so this code
    cannot mark, move, delete or send anything. "Already seen" is therefore tracked on our side: a
    message whose Message-ID we already hold is skipped.
    """

    kind = Document.SourceKind.IMAP

    def __init__(self, cfg=None):
        self.cfg = cfg or settings.IMAP

    def pull(self):
        if not self.cfg["HOST"]:
            raise RuntimeError("IMAP_HOST is not set. See 'Connecting the Gmail inbox' in README.md.")
        conn = imaplib.IMAP4_SSL(self.cfg["HOST"], self.cfg["PORT"])
        try:
            conn.login(self.cfg["USER"], self.cfg["PASSWORD"])
            conn.select(self.cfg["MAILBOX"], readonly=True)
            _, data = conn.search(None, "ALL")
            known = set(Document.objects.exclude(message_id="").values_list("message_id", flat=True))
            for num in data[0].split():
                _, header = conn.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                mid = email.message_from_bytes(header[0][1])["Message-ID"]
                if mid and mid.strip() in known:
                    continue
                _, body = conn.fetch(num, "(BODY.PEEK[])")
                yield Pulled(raw=body[0][1], ref=num.decode())
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001 - logout failure on a read-only session loses nothing
                pass

    def acknowledge(self, pulled):
        # Read-only: nothing to tell the server. Deduplication is by Message-ID and attachment hash.
        pass


def get_source(kind=None):
    kind = kind or settings.INBOX_SOURCE
    if kind == "imap":
        return ImapSource()
    return FolderSource()


def poll(source=None):
    """Ingest everything waiting. Returns the newly created documents."""
    source = source or get_source()
    created = []
    for pulled in source.pull():
        message = bare_file_message(pulled.filename, pulled.raw) if pulled.is_bare_file else parse_message(pulled.raw)
        results = ingest_message(message, source.kind)
        created.extend(doc for doc, is_new in results if is_new)
        source.acknowledge(pulled)
    return created
