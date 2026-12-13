from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from . import nhs
from .forms import PatientForm, PatientSearchForm
from .models import Patient


@login_required
def patient_list(request):
    form = PatientSearchForm(request.GET)
    patients = Patient.objects.annotate(document_count=Count("documents")).order_by("last_name", "first_name", "pk")
    q = request.GET.get("q", "").strip()
    if q:
        digits = nhs.normalise(q)
        filters = Q(last_name__icontains=q) | Q(first_name__icontains=q) | Q(postcode__icontains=q)
        if len(digits) >= 3:
            filters |= Q(nhs_number__contains=digits)
        patients = patients.filter(filters)
    page = Paginator(patients, 25).get_page(request.GET.get("page"))
    return render(request, "patients/list.html", {"form": form, "page": page, "q": q})


@login_required
def patient_detail(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    documents = patient.documents.order_by("-received_at")
    return render(request, "patients/detail.html", {"patient": patient, "documents": documents})


@login_required
def patient_create(request):
    form = PatientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        patient = form.save(commit=False)
        patient.created_by = request.user
        patient.save()
        messages.success(request, f"{patient.full_name} registered.")
        return redirect(patient)
    return render(request, "patients/form.html", {"form": form, "title": "Register a patient"})


@login_required
def patient_edit(request, pk):
    patient = get_object_or_404(Patient, pk=pk)
    form = PatientForm(request.POST or None, instance=patient)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Patient details saved.")
        return redirect(patient)
    return render(request, "patients/form.html", {"form": form, "title": f"Edit {patient.full_name}", "patient": patient})
