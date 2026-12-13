from django import forms

from . import nhs
from .models import Patient


class PatientForm(forms.ModelForm):
    # Wider than the stored 10 digits, so '943 476 5919' as people type it reaches clean_nhs_number.
    nhs_number = forms.CharField(label="NHS number", max_length=14)

    class Meta:
        model = Patient
        fields = [
            "nhs_number", "first_name", "last_name", "date_of_birth", "sex",
            "address_line", "city", "postcode", "phone", "email",
            "is_active", "deceased", "date_of_death",
        ]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "date_of_death": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def clean_nhs_number(self):
        # Normalise before the model's unique check, so '943 476 5919' collides with '9434765919'.
        value = nhs.normalise(self.cleaned_data["nhs_number"])
        if not nhs.is_valid(value):
            raise forms.ValidationError("Not a valid NHS number (10 digits with a correct check digit).")
        return value


class PatientSearchForm(forms.Form):
    q = forms.CharField(required=False, label="Search", widget=forms.TextInput(
        attrs={"placeholder": "Name, NHS number or postcode"}))
