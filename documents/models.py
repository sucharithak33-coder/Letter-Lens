from django.conf import settings
from django.db import models
from django.urls import reverse

from patients.models import Patient

from .automations import FINDING_TYPES, INBOXES, KINDS

FINDING_CHOICES = [(k, KINDS[k]["title"]) for k in FINDING_TYPES]
STREAM_CHOICES = [("practice", "Practice inbox")] + [(k, v["title"]) for k, v in INBOXES.items()]


class Document(models.Model):
    """
    One inbound letter.

    A `Document` is a *thing* — the file, who sent it, which patient it is about, the audit trail. The
    *work* on it lives in `DocumentStream`, because one letter can be in the practice inbox and the
    safeguarding inbox at once, and finishing it in one must not finish it in the other. So there is
    no `status` column here.

    `lifecycle` is a different question: not "has the work been done?" but "is this file usable?".
    """

    class SourceKind(models.TextChoices):
        FOLDER = "folder", "Folder"
        IMAP = "imap", "Email (IMAP)"
        UPLOAD = "upload", "Manual upload"
        DATASET = "dataset", "Kaggle dataset"

    class Lifecycle(models.TextChoices):
        INGESTED = "ingested", "Received, not yet processed"
        ACTIVE = "active", "Readable"
        EXCEPTION = "exception", "Exception — needs a person"
        REJECTED = "rejected", "Rejected"

    class MatchMethod(models.TextChoices):
        NONE = "none", "Not matched"
        AUTO = "auto_exact", "Matched automatically"
        MANUAL = "manual", "Matched by hand"

    source_kind = models.CharField(max_length=10, choices=SourceKind.choices)
    message_id = models.CharField(max_length=500, blank=True)
    sender = models.CharField(max_length=300, blank=True)
    subject = models.CharField(max_length=500, blank=True)
    received_at = models.DateTimeField(db_index=True)

    # SHA-256 of the attachment bytes, not the email: the same letter forwarded twice is one document.
    source_hash = models.CharField(max_length=64, unique=True)
    duplicate_count = models.PositiveIntegerField(default=0)
    last_duplicate_at = models.DateTimeField(null=True, blank=True)

    file = models.FileField(upload_to="letters/%Y/%m/", blank=True)
    # What the viewer shows and the marks are drawn on. The original itself for a PDF; a rendering of
    # the text for a Word or text file, so every letter is marked up the same way.
    view_file = models.FileField(upload_to="letters/view/%Y/%m/", blank=True)
    original_filename = models.CharField(max_length=300, blank=True)
    mime_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    page_count = models.PositiveIntegerField(null=True, blank=True)

    text = models.TextField(blank=True)
    ocr_used = models.BooleanField(default=False)
    nhs_numbers_found = models.JSONField(default=list, blank=True)

    lifecycle = models.CharField(max_length=10, choices=Lifecycle.choices, default=Lifecycle.INGESTED, db_index=True)
    lifecycle_note = models.CharField(max_length=500, blank=True)

    patient = models.ForeignKey(Patient, null=True, blank=True, on_delete=models.PROTECT, related_name="documents")
    match_method = models.CharField(max_length=12, choices=MatchMethod.choices, default=MatchMethod.NONE)
    match_evidence = models.CharField(max_length=500, blank=True)
    match_blocked_by = models.CharField(max_length=500, blank=True)
    # What was checked, line by line, so "matched automatically" can always answer "on what basis?".
    match_details = models.JSONField(default=list, blank=True)

    # --- whose inbox it is in (Docman's "file to my inbox") --------------------------------------
    # Null: in the shared practice inbox. Set: in that person's own inbox, and off everybody else's
    # list — two people coding the same letter is prevented by the second not seeing it.
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="assigned_documents")
    assigned_at = models.DateTimeField(null=True, blank=True)

    # --- the model's reading ------------------------------------------------------------------
    read_at = models.DateTimeField(null=True, blank=True)
    # Null: never asked. False: asked and could not answer (models not trained yet). True: read.
    # "Nobody read this" and "read it and there was nothing" look the same in an inbox otherwise.
    read_by_model = models.BooleanField(null=True)
    model_name = models.CharField(max_length=100, blank=True)
    read_note = models.CharField(max_length=500, blank=True)
    summary = models.TextField(blank=True)
    # How sure the routing model was about each inbox (0 to 1), shown with the letter.
    route_probabilities = models.JSONField(default=dict, blank=True)
    # Inboxes the routing model was nearly sure about but below the practice's threshold, kept so a
    # person can add one in one click.
    suggested_inboxes = models.JSONField(default=list, blank=True)

    # Filing is a fact about the letter, not a state of any inbox.
    filed_at = models.DateTimeField(null=True, blank=True)
    filed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-received_at", "-pk"]

    def __str__(self):
        return self.subject or self.original_filename or f"Document {self.pk}"

    def get_absolute_url(self):
        return reverse("documents:workspace") + f"?doc={self.pk}"


class DocumentStream(models.Model):
    """One inbox this letter is in, and whether the work there is done."""

    class State(models.TextChoices):
        NEW = "new", "New"
        COMPLETED = "completed", "Completed"
        NOT_RELEVANT = "not_relevant", "Not required"

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="streams")
    stream = models.CharField(max_length=20, choices=STREAM_CHOICES)
    state = models.CharField(max_length=15, choices=State.choices, default=State.NEW, db_index=True)
    opened_by = models.CharField(max_length=10, default="model", help_text="model | person | system")
    quote = models.CharField(max_length=500, blank=True)
    reason = models.CharField(max_length=500, blank=True)
    confidence = models.CharField(max_length=10, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    close_note = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("document", "stream")]
        ordering = ["pk"]


class Finding(models.Model):
    """
    One thing the model found in the letter, with the words it found it in.

    A finding whose quote is not in the letter is discarded before it is saved. `placed` says whether
    the words could be located on the page beyond doubt; a finding that could not be placed is still
    kept and listed, because "this letter mentions warfarin" is useful without a rectangle.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="findings")
    kind = models.CharField(max_length=25, choices=FINDING_CHOICES)
    label = models.CharField(max_length=200)
    quote = models.CharField(max_length=500)
    reason = models.CharField(max_length=500, blank=True)
    confidence = models.CharField(max_length=10, blank=True, help_text="strong | weak")
    certainty = models.CharField(max_length=10, blank=True, help_text="diagnoses: confirmed | possible | suspected")
    snomed_search = models.CharField(max_length=200, blank=True, help_text="The model's search term for the code list.")
    placed = models.BooleanField(default=False)
    highlighted = models.BooleanField(default=False)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.label}"


class DocumentAnnotation(models.Model):
    """
    A mark on the letter — a highlight, note, box or redaction.

    The original file is never modified; marks are an overlay. Positions are page-relative fractions
    (0–1), never pixels, so a highlight stays on its words at any zoom or screen size.

    ## A machine-made mark never wears a colleague's clothes

    `source` separates a person's mark from one the model's reading drew, and every screen shows which
    is which. Only the author can remove a person's mark; anyone can remove an automatic one, because
    a wrong highlight nobody can clear stays there forever. Either way the removal is recorded.
    """

    class Kind(models.TextChoices):
        HIGHLIGHT = "highlight", "Highlight"
        NOTE = "note", "Note"
        RECTANGLE = "rectangle", "Box"
        REDACT = "redact", "Redaction"

    class Source(models.TextChoices):
        PERSON = "person", "A person"
        AUTOMATIC = "automatic", "Found automatically"

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="annotations")
    page = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    colour = models.CharField(max_length=9, default="#FFEB3B")
    x = models.FloatField()
    y = models.FloatField()
    width = models.FloatField(default=0)
    height = models.FloatField(default=0)
    body = models.TextField(blank=True, max_length=4000)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PERSON, db_index=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    finding = models.ForeignKey(Finding, null=True, blank=True, on_delete=models.CASCADE, related_name="marks")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["page", "y", "pk"]


class DocumentComment(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class DocumentCode(models.Model):
    """
    A SNOMED CT code a person added to the letter.

    Only concepts in the imported official list can be added. `annotation` is the box drawn around the
    words the code was taken from, when it was added that way, so the evidence stays on the letter.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="codes")
    concept_id = models.CharField(max_length=20)
    term = models.CharField(max_length=500)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    added_at = models.DateTimeField(auto_now_add=True)
    from_suggestion = models.BooleanField(default=False)
    annotation = models.ForeignKey(DocumentAnnotation, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["added_at"]
        unique_together = [("document", "concept_id")]


class CodeSuggestion(models.Model):
    """A code the model chose for a finding, from candidates retrieved out of the official list."""

    finding = models.ForeignKey(Finding, on_delete=models.CASCADE, related_name="code_suggestions")
    concept_id = models.CharField(max_length=20)
    term = models.CharField(max_length=500)
    score = models.FloatField(null=True, blank=True)
    method = models.CharField(max_length=10, default="rag", help_text="rag | direct")
    in_official_list = models.BooleanField(default=False)


class SnomedTerm(models.Model):
    """
    Every official wording of a concept — its fully specified name and its synonyms ("Heart attack"
    as well as "Myocardial infarction"). Searched through a full-text index on SQLite.
    """

    concept_id = models.CharField(max_length=20, db_index=True)
    term = models.CharField(max_length=500)


class SnomedConcept(models.Model):
    """The official concept list (imported by `import_snomed`). Codes can only come from here."""

    concept_id = models.CharField(max_length=20, unique=True)
    term = models.CharField(max_length=500)
    search_text = models.CharField(max_length=500, db_index=True)
    cluster = models.CharField(max_length=300, blank=True)

    def __str__(self):
        return f"{self.concept_id} {self.term}"


class AutomationPolicy(models.Model):
    """The practice's settings. One row; see `automations.py`."""

    tasks = models.JSONField(default=dict, blank=True)
    # How letters move between inboxes — see `automations.WORKFLOW`.
    workflow = models.JSONField(default=dict, blank=True)
    # How sure the routing model must be before a letter is sent to each inbox (0 to 1). Empty means
    # the defaults in `services/reader.py`.
    thresholds = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @classmethod
    def current(cls):
        return cls.objects.order_by("pk").first() or cls.objects.create()


class DocumentEvent(models.Model):
    """
    Append-only audit trail. Nothing updates or deletes a row here; a correction is a further event.
    A letter filed to the wrong patient is a serious incident, and the first question is always
    "who did what, and when?".
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    # Null means the system did it — shown as "LetterLens", never as a blank.
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=40, db_index=True)
    stream = models.CharField(max_length=20, blank=True)
    detail = models.CharField(max_length=2000, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]

    @property
    def actor_label(self):
        return display_name(self.actor) if self.actor else "LetterLens"


def display_name(user):
    if not user:
        return "Unknown"
    return user.get_full_name() or user.get_username()


def record(document, action, detail="", actor=None, stream=""):
    return DocumentEvent.objects.create(document=document, action=action, detail=detail[:2000], actor=actor, stream=stream)
