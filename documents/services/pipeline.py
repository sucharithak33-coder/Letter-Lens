"""
What happens to a letter after it arrives, and what people do to it afterwards.

    extract text  ->  match patient  ->  trained models read it  ->  marks drawn  ->  inboxes opened  ->  codes suggested

Everything is recorded in the history. A failure at any step leaves the letter in the practice inbox
with the reason — a letter that arrives unread is a working day; a letter that fails to arrive is not.

## Routing is always additive

Nothing ever removes a letter from the practice inbox, because a wrong verdict would then hide it
completely — the failure routing exists to prevent. Reading a letter again can open further inboxes;
it never closes one.
"""

import logging

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from patients import nhs

from ..automations import INBOXES, plan, workflow
from ..models import (AutomationPolicy, CodeSuggestion, Document, DocumentAnnotation, DocumentCode, DocumentComment,
                      DocumentStream, Finding, SnomedConcept, display_name, record)
from . import extract, identifiers, matching, placement, reader, render, snomed

logger = logging.getLogger(__name__)


class ActionError(Exception):
    """Something a person asked for that is not allowed, with the sentence that explains why."""


def _read(field):
    field.open("rb")
    try:
        return field.read()
    finally:
        field.close()


def open_practice_stream(document):
    DocumentStream.objects.get_or_create(document=document, stream="practice", defaults={"opened_by": "system"})


@transaction.atomic
def process(document, actor=None):
    """Read (or read again) one letter. Safe to repeat: automatic findings and marks are replaced."""
    if not document.file:
        return document
    open_practice_stream(document)

    # 1. Text, and the copy the viewer draws on.
    data = _read(document.file)
    result = extract.extract(data, document.mime_type)
    document.text, document.page_count, document.ocr_used = result.text, result.page_count, result.ocr_used
    if document.mime_type == "application/pdf" and not result.note.startswith("The PDF could not"):
        # The viewer is given a cleaned copy, not the file as received: a PDF damaged in transfer that
        # the reader could repair would otherwise read fine and then refuse to display. The original
        # is kept untouched for download.
        document.view_file.save(f"{document.pk}-view.pdf", ContentFile(render.clean_pdf(data)), save=False)
    elif result.text.strip():
        document.view_file.save(f"{document.pk}-view.pdf", ContentFile(render.text_to_pdf(result.text)), save=False)

    if not result.text.strip():
        document.lifecycle = Document.Lifecycle.EXCEPTION
        document.lifecycle_note = result.note or "No text could be read from the file."
        document.read_at, document.read_by_model, document.read_note = timezone.now(), None, document.lifecycle_note
        document.save()
        record(document, "exception_raised", document.lifecycle_note, actor)
        return document
    document.lifecycle = Document.Lifecycle.ACTIVE
    document.lifecycle_note = result.note
    document.nhs_numbers_found = identifiers.nhs_numbers(result.text)

    # 2. Patient — beyond doubt or not at all; a person's match is never overwritten.
    if document.match_method != Document.MatchMethod.MANUAL:
        m = matching.match(result.text, ocr_used=result.ocr_used)
        document.patient = m.patient
        document.match_method = Document.MatchMethod.AUTO if m.patient else Document.MatchMethod.NONE
        document.match_evidence, document.match_blocked_by = m.evidence, m.blocked_by
        document.match_details = m.details
        # Only a match is an event. "Not matched" is a state, shown on the letter with its reason —
        # the history is for things that happened.
        if m.patient:
            record(document, "matched", f"Matched automatically to {m.patient}")

    # 3. The trained models read it, asked only what the practice has switched on.
    policy = AutomationPolicy.current()
    steps = plan(policy.tasks)
    thresholds = {**reader.DEFAULT_THRESHOLDS, **(policy.thresholds or {})}
    document.findings.all().delete()  # their automatic marks and code suggestions go with them
    document.annotations.filter(source=DocumentAnnotation.Source.AUTOMATIC).delete()
    read = reader.analyse(result.text, steps["detect"], steps["ask_inboxes"], thresholds)
    document.read_at = timezone.now()
    document.read_by_model = read.answered
    document.model_name = read.model
    document.read_note = read.note
    document.summary = read.summary
    document.route_probabilities = {k: round(v, 3) for k, v in read.probabilities.items()}
    document.save()

    if not read.answered:
        # Not an event: nothing was done. The letter says why it is unread until it is read.
        return document

    # 4. Findings, and the marks for the kinds this practice highlights.
    pages = placement.page_words(placement.open_pdf(_read(document.view_file))) if document.view_file else []
    saved = []
    for f in read.findings:
        colour = steps["marks"].get(f.kind)
        finding = Finding.objects.create(document=document, kind=f.kind, label=f.label, quote=f.quote, reason=f.reason,
                                         confidence=f.confidence, certainty=f.certainty, snomed_search=f.snomed_search,
                                         highlighted=bool(colour))
        saved.append(finding)
        spot = placement.locate(pages, f.quote) if colour else None
        if spot:
            page, boxes = spot
            DocumentAnnotation.objects.bulk_create([
                DocumentAnnotation(document=document, page=page, kind="highlight", colour=colour, source="automatic",
                                   finding=finding, **box) for box in boxes
            ])
            finding.placed = True
            finding.save(update_fields=["placed"])

    # 5. Inboxes: the ones the routing model is sure enough about (the practice's thresholds), and the
    #    ones opened from findings (tests -> bloods, medicines -> pharmacy).
    opened, suggested = [], []
    for hit in read.inboxes:
        opened.append((hit.inbox, hit.quote, hit.reason, hit.confidence))
    hit_inboxes = {h.inbox for h in read.inboxes}
    for inbox in steps["ask_inboxes"]:
        p = read.probabilities.get(inbox, 0.0)
        # Nearly sure but below the threshold: offered to a person rather than opened.
        if inbox not in hit_inboxes and p >= thresholds.get(inbox, 0.5) * 0.6:
            suggested.append({"inbox": inbox, "quote": "", "reason": f"The routing model is {p:.0%} sure."})
    for kind, inbox in steps["finding_inboxes"].items():
        work = [f for f in saved if f.kind == kind]
        if work:
            opened.append((inbox, work[0].quote, f"The letter asks the practice: {work[0].label}", "strong"))
    for inbox, quote, reason, confidence in opened:
        stream, created = DocumentStream.objects.get_or_create(
            document=document, stream=inbox,
            defaults={"opened_by": "model", "quote": quote[:500], "reason": reason[:500], "confidence": confidence})
        if created:
            record(document, "stream_opened", f"Sent to the {INBOXES[inbox]['title']} inbox: {reason}", stream=inbox)
    document.suggested_inboxes = [s for s in suggested if not document.streams.filter(stream=s["inbox"]).exists()]
    document.save(update_fields=["suggested_inboxes"])

    # 6. Code suggestions: the closest terms in the official SNOMED CT list.
    coded = [f for f in saved if f.kind in reader.CODED_KINDS]
    if steps["suggest_codes"] and coded:
        for i, cands in snomed.suggest_for(coded).items():
            for c in cands:
                CodeSuggestion.objects.create(finding=coded[i], concept_id=c["concept_id"], term=c["term"],
                                              score=c.get("score"), in_official_list=snomed.is_official(c["concept_id"]))

    detail = f"Read by {read.model}: {len(saved)} findings, {sum(f.placed for f in saved)} marked on the letter"
    record(document, "read", detail, actor)
    return document


def process_pending():
    done = []
    for document in Document.objects.filter(read_at__isnull=True).exclude(file=""):
        try:
            done.append(process(document))
        except Exception:  # noqa: BLE001 - one bad letter must not stop the rest of the post
            logger.exception("Processing document %s failed", document.pk)
    return done


# --- marking up: staged on screen, saved together --------------------------------------------


def _clamp(v):
    return max(0.0, min(1.0, float(v)))


def _can_work(document, user):
    """
    You work on a letter once you have started filing it (it is in your inbox), or when it is open in
    a routed inbox — the safeguarding lead works the safeguarding copy without taking it from reception.
    """
    if document.assigned_to_id == user.pk:
        return
    if document.streams.filter(state=DocumentStream.State.NEW).exclude(stream="practice").exists():
        return
    raise ActionError("Start filing this letter first.")


@transaction.atomic
def save_entry(document, user, entry):
    """One mark, comment or code, saved the moment it is made. Returns what was saved."""
    _can_work(document, user)
    kind = entry.get("type")
    if kind == "annotation":
        mark_kind = entry.get("kind")
        if mark_kind not in DocumentAnnotation.Kind.values:
            raise ActionError("Unknown kind of mark.")
        if mark_kind == "note" and not str(entry.get("body") or "").strip():
            raise ActionError("A note needs some text.")
        rects = entry.get("rects") or [entry.get("geometry") or {}]
        marks = [DocumentAnnotation.objects.create(
            document=document, page=max(1, int(entry.get("page") or 1)), kind=mark_kind,
            colour=str(entry.get("colour") or "#FFEB3B")[:9], x=_clamp(g.get("x", 0)), y=_clamp(g.get("y", 0)),
            width=_clamp(g.get("width", 0)), height=_clamp(g.get("height", 0)),
            body=str(entry.get("body") or "")[:4000], source="person", author=user) for g in rects]
        what = {"highlight": "Highlighted", "note": "Added a note", "redact": "Redacted", "rectangle": "Drew a box"}[mark_kind]
        quote = str(entry.get("text") or "").strip()
        detail = f"{what} on page {marks[0].page}"
        if mark_kind == "note":
            detail += f": “{marks[0].body[:200]}”"
        elif quote:
            detail += f": “{quote[:200]}”"
        record(document, "annotated", detail, user)
        result = marks
    elif kind == "comment":
        body = str(entry.get("body") or "").strip()
        if not body:
            raise ActionError("A comment needs some text.")
        result = DocumentComment.objects.create(document=document, author=user, body=body[:4000])
        record(document, "commented", f"“{body[:300]}”", user)
    elif kind == "code":
        concept = SnomedConcept.objects.filter(concept_id=str(entry.get("concept_id"))).first()
        if not concept:
            raise ActionError("Only codes from the official SNOMED CT list can be added.")
        box = None
        if entry.get("box"):
            g = entry["box"]
            box = DocumentAnnotation.objects.create(
                document=document, page=max(1, int(entry.get("page") or 1)), kind="rectangle", colour="#2196F3",
                x=_clamp(g.get("x", 0)), y=_clamp(g.get("y", 0)), width=_clamp(g.get("width", 0)),
                height=_clamp(g.get("height", 0)), source="person", author=user,
                body=f"{concept.term} ({concept.concept_id})")
        result, created = DocumentCode.objects.get_or_create(
            document=document, concept_id=concept.concept_id,
            defaults={"term": concept.term, "added_by": user, "from_suggestion": bool(entry.get("from_suggestion")),
                      "annotation": box})
        if not created:
            raise ActionError("That code is already on this letter.")
        record(document, "coded", f"{concept.term} ({concept.concept_id})", user)
    else:
        raise ActionError("Unknown action.")
    return result


def text_in_box(document, page, g):
    """The words inside a box drawn on the letter — what a code box is asking to be coded."""
    if not document.view_file:
        return ""
    pdf = placement.open_pdf(_read(document.view_file))
    if not 1 <= page <= pdf.page_count:
        return ""
    p = pdf[page - 1]
    w, h = p.rect.width, p.rect.height
    import fitz

    rect = fitz.Rect(g["x"] * w, g["y"] * h, (g["x"] + g["width"]) * w, (g["y"] + g["height"]) * h)
    return " ".join(p.get_textbox(rect).split())


def delete_annotation(mark, user):
    """Only the author removes a person's mark; anyone may clear an automatic one. Either way it is recorded."""
    if mark.source == DocumentAnnotation.Source.PERSON and mark.author_id != user.pk:
        raise ActionError(f"Only {display_name(mark.author)} can remove this mark.")
    what = mark.get_kind_display().lower()
    if mark.source == "automatic" and mark.finding:
        what = f"automatic highlight ({mark.finding.get_kind_display()}: {mark.finding.label})"
    elif mark.kind == "note":
        what = f"note “{mark.body[:200]}”"
    who = "" if mark.source == "automatic" else f" by {display_name(mark.author)}"
    record(mark.document, "annotation_removed", f"Removed {what}{who} on page {mark.page}", user)
    mark.delete()


def remove_code(code, user):
    record(code.document, "uncoded", f"{code.term} ({code.concept_id}) removed", user)
    if code.annotation:
        code.annotation.delete()
    code.delete()


def delete_comment(comment, user):
    if comment.author_id != user.pk:
        raise ActionError(f"Only {display_name(comment.author)} can remove this comment.")
    record(comment.document, "comment_removed", f"Removed comment “{comment.body[:200]}”", user)
    comment.delete()


# --- patient, filing and the inboxes ------------------------------------------------------------


def match_manually(document, patient, user):
    if document.filed_at:
        raise ActionError("A filed letter cannot be re-matched.")
    previous = document.patient
    document.patient, document.match_method = patient, Document.MatchMethod.MANUAL
    document.match_evidence, document.match_blocked_by = f"Matched by hand by {display_name(user)}", ""
    document.match_details = [f"✓ Chosen by {display_name(user)} on {timezone.localtime():%d %b %Y at %H:%M}"]
    document.save()
    record(document, "matched", f"Matched to {patient} by hand" + (f" (was {previous})" if previous else ""), user)


def claim(document, user, take_over=False):
    """
    Start filing: the letter moves into this person's inbox and off the shared list.

    Only once the patient is known — filing is putting the letter into somebody's record, and there is
    no starting that without knowing whose. An exception has no patient to find, so it is the one case
    that can be taken without. There is no putting it back: once started, it is finished with Complete.
    """
    if document.assigned_to_id == user.pk:
        return
    if not document.patient_id and document.lifecycle != Document.Lifecycle.EXCEPTION:
        raise ActionError("Match the patient before starting to file this letter.")
    if document.assigned_to_id and not take_over:
        raise ActionError(f"{display_name(document.assigned_to)} is already working on this letter.")
    previous = document.assigned_to
    document.assigned_to, document.assigned_at = user, timezone.now()
    document.save(update_fields=["assigned_to", "assigned_at"])
    if previous:
        record(document, "taken_over", f"Taken over from {display_name(previous)}", user)
    else:
        record(document, "claimed", "Started filing — moved to their inbox", user)


@transaction.atomic
def complete(document, user, nhs_number=""):
    """
    File the letter to the patient's record and finish it — Docman's "Complete".

    Needs a patient. With "ask for the NHS number" on in Settings, the number has to be typed back
    from the letter first.
    """
    if document.lifecycle != Document.Lifecycle.EXCEPTION and not document.patient:
        raise ActionError("Find the patient first.")
    if document.patient and workflow(AutomationPolicy.current().workflow)["confirmNhsOnComplete"]:
        if nhs.normalise(nhs_number) != document.patient.nhs_number:
            raise ActionError("The NHS number you typed does not match this patient.")
    if document.patient and not document.filed_at:
        document.filed_at, document.filed_by = timezone.now(), user
        document.save(update_fields=["filed_at", "filed_by"])
    s = document.streams.filter(stream="practice", state=DocumentStream.State.NEW).first()
    if s:
        s.state, s.closed_by, s.closed_at = DocumentStream.State.COMPLETED, user, timezone.now()
        s.save()
    record(document, "completed", f"Completed and filed to {document.patient}" if document.patient else "Completed", user)


def reopen(document, user):
    s = document.streams.filter(stream="practice").first()
    if not s or s.state == DocumentStream.State.NEW:
        raise ActionError("This letter is not completed.")
    s.state, s.closed_by, s.closed_at = DocumentStream.State.NEW, None, None
    s.save()
    document.assigned_to, document.assigned_at = user, timezone.now()
    document.save(update_fields=["assigned_to", "assigned_at"])
    record(document, "reopened", "Reopened into their inbox", user)


def complete_stream(document, stream, user, note=""):
    s = document.streams.filter(stream=stream, state=DocumentStream.State.NEW).first()
    if not s:
        raise ActionError("Nothing open in that inbox.")
    if stream == "practice":
        raise ActionError("Use Complete to finish a letter in the practice inbox.")
    s.state, s.closed_by, s.closed_at, s.close_note = DocumentStream.State.COMPLETED, user, timezone.now(), note[:1000]
    s.save()
    record(document, "stream_completed", f"Done in the {s.get_stream_display()} inbox" + (f": {note}" if note else ""), user, stream)


def reject_stream(document, stream, user, reason):
    """'Not a … matter.' The letter stays everywhere else; the reason is required — it is what the prompt is corrected from."""
    if stream == "practice":
        raise ActionError("Every letter stays in the practice inbox.")
    if not reason.strip():
        raise ActionError("Say why it does not belong there.")
    s = document.streams.filter(stream=stream, state=DocumentStream.State.NEW).first()
    if not s:
        raise ActionError("Nothing open in that inbox.")
    s.state, s.closed_by, s.closed_at, s.close_note = DocumentStream.State.NOT_RELEVANT, user, timezone.now(), reason[:1000]
    s.save()
    record(document, "stream_not_relevant", f"Not required in the {s.get_stream_display()} inbox: {reason}", user, stream)


def add_stream(document, stream, user):
    """Send the letter to a routed inbox as well. It stays wherever else it is."""
    if stream not in INBOXES:
        raise ActionError("Unknown inbox.")
    title = INBOXES[stream]["title"]
    s = document.streams.filter(stream=stream).first()
    if s and s.state == DocumentStream.State.NEW:
        raise ActionError(f"It is already in the {title} inbox.")
    if s and s.state == DocumentStream.State.COMPLETED:
        raise ActionError(f"It has already been dealt with in the {title} inbox.")
    if s:  # it was marked "not required" there; somebody has decided it is after all
        s.state, s.opened_by, s.closed_at, s.closed_by, s.close_note = DocumentStream.State.NEW, "person", None, None, ""
        s.save()
    else:
        DocumentStream.objects.create(document=document, stream=stream, opened_by="person")
    document.suggested_inboxes = [x for x in document.suggested_inboxes if x.get("inbox") != stream]
    document.save(update_fields=["suggested_inboxes"])
    record(document, "stream_opened", f"Sent to the {title} inbox", user, stream)


def reject_letter(document, user, reason):
    if not reason.strip():
        raise ActionError("Say why the letter is being rejected.")
    document.lifecycle, document.lifecycle_note = Document.Lifecycle.REJECTED, reason[:500]
    document.save(update_fields=["lifecycle", "lifecycle_note"])
    document.streams.filter(state=DocumentStream.State.NEW).update(state=DocumentStream.State.COMPLETED, closed_by=user,
                                                                   closed_at=timezone.now(), close_note="Letter rejected")
    record(document, "rejected", reason, user)
