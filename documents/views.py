"""
The documents screen and the small JSON API behind it.

One page — the post on the left, the letter in the middle, the work on the right — driven by
`static/js/workspace.js`. Every change goes through a POST here into `services/pipeline.py` and is
recorded in the letter's history.
"""

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from patients import nhs
from patients.models import Patient

from .automations import AUTOMATIONS, INBOXES, KINDS, PALETTE, WORKFLOW, effective, workflow
from .models import (AutomationPolicy, Document, DocumentAnnotation, DocumentCode, DocumentComment, DocumentStream,
                     display_name, record)
from .services import ingest, matching, pipeline, reader, render as renderer, snomed

# Events that are part of the audit trail but not worth a line in the everyday history.
QUIET_EVENTS = {"viewed", "downloaded"}
# Written by earlier versions for things that did not happen; never shown.
NOT_EVENTS = {"not_read", "unmatched"}


def folders():
    return ([("mine", "My inbox"), ("practice", "Practice inbox")] + [(k, v["title"]) for k, v in INBOXES.items()]
            + [("exceptions", "Exceptions"), ("history", "Completed")])


def _folder_query(folder, user):
    open_practice = Q(streams__stream="practice", streams__state="new")
    if folder == "mine":
        return Q(assigned_to=user) & open_practice
    if folder == "practice":
        return open_practice & Q(assigned_to__isnull=True) & ~Q(lifecycle=Document.Lifecycle.EXCEPTION)
    if folder == "exceptions":
        return Q(lifecycle=Document.Lifecycle.EXCEPTION) & open_practice
    if folder == "history":
        # One Q, so both conditions apply to the same stream row.
        return Q(streams__stream="practice", streams__state="completed") | Q(lifecycle=Document.Lifecycle.REJECTED)
    return Q(streams__stream=folder, streams__state="new")


def _iso(value):
    return value.isoformat() if value else None


def _user(u):
    return {"id": u.pk, "name": display_name(u)} if u else None


# --- pages ---------------------------------------------------------------------------------------


@login_required
def workspace(request):
    return render(request, "documents/workspace.html", {
        "folders": folders(),
        "inbox_titles": json.dumps({k: v["title"] for k, v in INBOXES.items()} | {"practice": "Practice inbox"}),
        "kind_titles": json.dumps({k: v["title"] for k, v in KINDS.items()}),
        "snomed_installed": snomed.is_installed(),
    })


@login_required
def automation_settings(request):
    policy = AutomationPolicy.current()
    if request.method == "POST":
        section = request.POST.get("section")
        if section == "automations":
            tasks = {}
            for a in AUTOMATIONS:
                entry = {"enabled": request.POST.get(f"{a['key']}-enabled") == "on"}
                if "colour" in a:
                    colour = request.POST.get(f"{a['key']}-colour", a["colour"]).strip()
                    entry["colour"] = colour if len(colour) == 7 and colour.startswith("#") else a["colour"]
                tasks[a["key"]] = entry
            policy.tasks = tasks
        elif section == "workflow":
            policy.workflow = {w["key"]: request.POST.get(w["key"]) == "on" for w in WORKFLOW}
        elif section == "model":
            thresholds = {}
            for inbox in reader.ROUTED:
                try:
                    value = int(request.POST.get(f"threshold-{inbox}", "")) / 100
                except ValueError:
                    continue
                thresholds[inbox] = min(0.95, max(0.05, value))
            policy.thresholds = thresholds
        policy.updated_by = request.user
        policy.save()
        messages.success(request, "Saved. New letters use these settings; press Read again on a letter to apply them to it.")
        return redirect(f"{request.path}?tab={section}")
    eff = effective(policy.tasks)
    rows = [{**a, **eff[a["key"]]} for a in AUTOMATIONS]
    flow = workflow(policy.workflow)
    return render(request, "documents/settings.html", {
        "tab": request.GET.get("tab", "automations"),
        "routing": [r for r in rows if r.get("routes") and not r.get("depends_on")],
        "reading": [r for r in rows if not (r.get("routes") and not r.get("depends_on"))],
        "workflow": [{**w, "enabled": flow[w["key"]]} for w in WORKFLOW],
        "thresholds": [{"inbox": i, "title": INBOXES[i]["title"], "detail": INBOXES[i]["detail"],
                        "value": round(100 * {**reader.DEFAULT_THRESHOLDS, **(policy.thresholds or {})}[i]),
                        "default": round(100 * reader.DEFAULT_THRESHOLDS[i])} for i in reader.ROUTED],
        "model_info": reader.get_reader().info if reader.get_reader() else None,
        "palette": PALETTE, "policy": policy,
        "snomed_count": snomed.SnomedConcept.objects.count(),
    })


@login_required
def upload(request):
    if request.method == "POST" and request.FILES.get("file"):
        f = request.FILES["file"]
        message = ingest.Message(
            message_id=f"upload:{f.name}:{timezone.now().isoformat()}",
            sender=request.POST.get("sender") or f"Uploaded by {display_name(request.user)}",
            subject=f.name, received_at=timezone.now(),
            attachments=[ingest.Attachment(f.name, f.content_type or ingest.guess_mime(f.name), f.read())])
        doc, created = ingest.ingest_attachment(message, message.attachments[0], Document.SourceKind.UPLOAD)
        if not created:
            messages.warning(request, "That exact file is already here — opened the existing copy.")
        elif doc.lifecycle != Document.Lifecycle.EXCEPTION:
            pipeline.process(doc, actor=request.user)
        return redirect(doc)
    return render(request, "documents/upload.html")


@login_required
@require_POST
def poll(request):
    try:
        created = ingest.poll()
    except Exception as exc:  # noqa: BLE001 - a mailbox problem is a message for the user, not a 500
        return JsonResponse({"error": f"Could not check the inbox: {exc}"}, status=502)
    done = pipeline.process_pending()
    return JsonResponse({"collected": len(created), "read": len(done)})


# --- files -----------------------------------------------------------------------------------------


@login_required
def view_file(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    if not doc.view_file:
        raise Http404("Nothing to show for this file.")
    return FileResponse(doc.view_file.open("rb"), content_type="application/pdf")


@login_required
def original_file(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    if not doc.file:
        raise Http404("This file was not stored (see the exception note).")
    record(doc, "downloaded", "Original file", request.user)
    return FileResponse(doc.file.open("rb"), filename=doc.original_filename, as_attachment=True)


@login_required
def flattened_file(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    if not doc.view_file:
        raise Http404
    record(doc, "downloaded", "Copy with marks", request.user)
    response = HttpResponse(renderer.flattened(doc), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="letter-{doc.pk}-marked.pdf"'
    return response


# --- the API ---------------------------------------------------------------------------------------


@login_required
@require_GET
def api_list(request):
    folder = request.GET.get("folder", "mine")
    keys = [k for k, _ in folders()]
    if folder not in keys:
        folder = "mine"
    counts = {k: Document.objects.filter(_folder_query(k, request.user)).distinct().count() for k in keys if k != "history"}
    docs = (Document.objects.filter(_folder_query(folder, request.user)).distinct()
            .select_related("patient", "assigned_to").prefetch_related("streams")
            # Letters sent to mental health come first, so they can be seen the same day.
            .annotate(priority=Exists(DocumentStream.objects.filter(document=OuterRef("pk"), stream="mental-health", state="new")))
            .order_by("-priority", "-received_at", "-pk"))
    q = request.GET.get("q", "").strip()
    if q:
        digits = nhs.normalise(q)
        f = Q(subject__icontains=q) | Q(sender__icontains=q) | Q(patient__last_name__icontains=q)
        if len(digits) >= 3:
            f |= Q(patient__nhs_number__contains=digits)
        docs = docs.filter(f)
    rows = [{
        "id": d.pk, "subject": str(d), "sender": d.sender, "received_at": _iso(d.received_at),
        "patient": f"{d.patient.last_name.upper()}, {d.patient.first_name}" if d.patient else None,
        "inboxes": [s.stream for s in d.streams.all() if s.state == "new" and s.stream != "practice"],
        "exception": d.lifecycle == Document.Lifecycle.EXCEPTION, "unread": d.read_by_model is False,
        "with": display_name(d.assigned_to) if d.assigned_to and d.assigned_to_id != request.user.pk else None,
        "filed": bool(d.filed_at), "priority": d.priority,
    } for d in docs[:300]]
    return JsonResponse({"folder": folder, "counts": counts, "documents": rows})


def _detail(doc, user):
    automatic = DocumentAnnotation.Source.AUTOMATIC
    flow = workflow(AutomationPolicy.current().workflow)
    practice = next((s for s in doc.streams.all() if s.stream == "practice"), None)
    return {
        "id": doc.pk, "subject": str(doc), "sender": doc.sender, "received_at": _iso(doc.received_at),
        "filename": doc.original_filename, "has_file": bool(doc.file), "has_view": bool(doc.view_file),
        "lifecycle": doc.lifecycle, "lifecycle_note": doc.lifecycle_note, "duplicates": doc.duplicate_count,
        "patient": doc.patient and {
            "id": doc.patient.pk, "name": f"{doc.patient.last_name.upper()}, {doc.patient.first_name}",
            "nhs": doc.patient.nhs_number_display, "dob": doc.patient.date_of_birth.strftime("%d-%b-%Y"),
            "deceased": doc.patient.deceased},
        "match": {"method": doc.match_method, "evidence": doc.match_evidence, "blocked_by": doc.match_blocked_by,
                  "details": doc.match_details},
        "candidates": [{"id": p.pk, "name": p.full_name, "nhs": p.nhs_number_display, "dob": p.date_of_birth.strftime("%d-%b-%Y")}
                       for p in (matching.candidates(doc.text) if not doc.patient and doc.text else [])],
        "read": {"at": _iso(doc.read_at), "by_model": doc.read_by_model, "model": doc.model_name, "note": doc.read_note,
                 "summary": doc.summary, "route_probabilities": doc.route_probabilities},
        "assigned_to": _user(doc.assigned_to), "mine": doc.assigned_to_id == user.pk,
        "completed": bool(practice and practice.state != "new"),
        "filed": doc.filed_at and {"at": _iso(doc.filed_at), "by": _user(doc.filed_by)},
        "confirm_nhs": flow["confirmNhsOnComplete"],
        "streams": [{"stream": s.stream, "state": s.state, "opened_by": s.opened_by, "quote": s.quote, "reason": s.reason,
                     "confidence": s.confidence, "close_note": s.close_note} for s in doc.streams.all()],
        "suggested_inboxes": doc.suggested_inboxes,
        "findings": [{"id": f.pk, "kind": f.kind, "label": f.label, "quote": f.quote, "reason": f.reason,
                      "confidence": f.confidence, "certainty": f.certainty, "placed": f.placed, "highlighted": f.highlighted,
                      "codes": [{"concept_id": c.concept_id, "term": c.term} for c in f.code_suggestions.all() if c.in_official_list]}
                     for f in doc.findings.prefetch_related("code_suggestions")],
        "annotations": [{
            "id": a.pk, "page": a.page, "kind": a.kind, "colour": a.colour, "body": a.body,
            "geometry": {"x": a.x, "y": a.y, "width": a.width, "height": a.height},
            "source": a.source, "author": _user(a.author), "created_at": _iso(a.created_at),
            "finding": a.finding and {"kind": a.finding.kind, "label": a.finding.label, "quote": a.finding.quote,
                                      "reason": a.finding.reason, "confidence": a.finding.confidence},
            "can_delete": a.source == automatic or a.author_id == user.pk,
        } for a in doc.annotations.select_related("author", "finding")],
        "comments": [{"id": c.pk, "body": c.body, "author": _user(c.author), "at": _iso(c.created_at),
                      "mine": c.author_id == user.pk} for c in doc.comments.select_related("author")],
        "codes": [{"id": c.pk, "concept_id": c.concept_id, "term": c.term, "by": _user(c.added_by), "at": _iso(c.added_at),
                   "from_suggestion": c.from_suggestion} for c in doc.codes.select_related("added_by")],
        "events": [{"action": e.action, "detail": e.detail, "actor": e.actor_label, "at": _iso(e.at), "stream": e.stream,
                    "quiet": e.action in QUIET_EVENTS}
                   for e in doc.events.exclude(action__in=NOT_EVENTS).select_related("actor")[:300]],
    }


@login_required
@require_GET
def api_detail(request, pk):
    return JsonResponse(_detail(get_object_or_404(Document, pk=pk), request.user))


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return {}


def _act(request, doc, fn, *args):
    try:
        fn(*args)
    except pipeline.ActionError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    doc.refresh_from_db()
    return JsonResponse(_detail(doc, request.user))


@login_required
@require_POST
def api_entry(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    return _act(request, doc, pipeline.save_entry, doc, request.user, _body(request))


@login_required
@require_GET
def api_text_in_box(request, pk):
    doc = get_object_or_404(Document, pk=pk)
    try:
        page = int(request.GET["page"])
        g = {k: float(request.GET[k]) for k in ("x", "y", "width", "height")}
    except (KeyError, ValueError):
        return JsonResponse({"text": ""})
    return JsonResponse({"text": pipeline.text_in_box(doc, page, g)})


@login_required
@require_POST
def api_delete_annotation(request, pk):
    mark = get_object_or_404(DocumentAnnotation, pk=pk)
    return _act(request, mark.document, pipeline.delete_annotation, mark, request.user)


@login_required
@require_POST
def api_remove_code(request, pk):
    code = get_object_or_404(DocumentCode, pk=pk)
    return _act(request, code.document, pipeline.remove_code, code, request.user)


@login_required
@require_POST
def api_delete_comment(request, pk):
    comment = get_object_or_404(DocumentComment, pk=pk)
    return _act(request, comment.document, pipeline.delete_comment, comment, request.user)


@login_required
@require_POST
def api_action(request, pk, action):
    doc = get_object_or_404(Document, pk=pk)
    body = _body(request)
    actions = {
        "reprocess": lambda: pipeline.process(doc, actor=request.user),
        "claim": lambda: pipeline.claim(doc, request.user),
        "take-over": lambda: pipeline.claim(doc, request.user, take_over=True),
        "complete": lambda: pipeline.complete(doc, request.user, str(body.get("nhs", ""))),
        "reopen": lambda: pipeline.reopen(doc, request.user),
        "reject": lambda: pipeline.reject_letter(doc, request.user, str(body.get("note", ""))),
        "match": lambda: pipeline.match_manually(doc, get_object_or_404(Patient, pk=body.get("patient")), request.user),
    }
    if action not in actions:
        raise Http404
    return _act(request, doc, actions[action])


@login_required
@require_POST
def api_stream(request, pk, stream, action):
    doc = get_object_or_404(Document, pk=pk)
    note = str(_body(request).get("note", ""))
    if action == "complete":
        return _act(request, doc, pipeline.complete_stream, doc, stream, request.user, note)
    if action == "reject":
        return _act(request, doc, pipeline.reject_stream, doc, stream, request.user, note)
    if action == "add":
        return _act(request, doc, pipeline.add_stream, doc, stream, request.user)
    raise Http404


@login_required
@require_GET
def api_patients(request):
    q = request.GET.get("q", "").strip()
    if len(q) < 2:
        return JsonResponse({"patients": []})
    digits = nhs.normalise(q)
    f = Q(last_name__icontains=q) | Q(first_name__icontains=q)
    if len(digits) >= 3:
        f |= Q(nhs_number__contains=digits)
    return JsonResponse({"patients": [
        {"id": p.pk, "name": p.full_name, "nhs": p.nhs_number_display, "dob": p.date_of_birth.strftime("%d-%b-%Y")}
        for p in Patient.objects.filter(f)[:15]]})


@login_required
@require_GET
def api_snomed(request):
    if not snomed.is_installed():
        return JsonResponse({"installed": False, "results": []})
    return JsonResponse({"installed": True, "results": snomed.search(request.GET.get("q", ""), 15)})
