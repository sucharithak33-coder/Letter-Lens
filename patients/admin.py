from django.contrib import admin

from .models import Patient


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ("last_name", "first_name", "nhs_number", "date_of_birth", "is_active", "deceased")
    list_filter = ("is_active", "deceased", "sex")
    search_fields = ("last_name", "first_name", "nhs_number", "postcode")
