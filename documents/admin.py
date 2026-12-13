from django.contrib import admin

from .models import (AutomationPolicy, CodeSuggestion, Document, DocumentAnnotation, DocumentCode, DocumentComment,
                     DocumentEvent, DocumentStream, Finding, SnomedConcept)


class StreamInline(admin.TabularInline):
    model = DocumentStream
    extra = 0


class FindingInline(admin.TabularInline):
    model = Finding
    extra = 0
    fields = ("kind", "label", "quote", "confidence", "certainty", "placed")


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("pk", "subject", "sender", "received_at", "patient", "lifecycle", "read_by_model", "filed_at")
    list_filter = ("lifecycle", "read_by_model", "source_kind")
    search_fields = ("subject", "sender", "original_filename", "patient__last_name", "patient__nhs_number")
    inlines = [StreamInline, FindingInline]
    readonly_fields = ("source_hash", "created_at", "updated_at")


@admin.register(DocumentEvent)
class DocumentEventAdmin(admin.ModelAdmin):
    list_display = ("at", "document", "action", "actor", "detail")
    list_filter = ("action",)

    # Append-only, here as everywhere else.
    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register([DocumentAnnotation, DocumentComment, DocumentCode, CodeSuggestion, AutomationPolicy])


@admin.register(SnomedConcept)
class SnomedConceptAdmin(admin.ModelAdmin):
    list_display = ("concept_id", "term")
    search_fields = ("concept_id", "term")
