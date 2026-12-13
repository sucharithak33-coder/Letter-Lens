from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse

from . import nhs


def validate_nhs_number(value):
    if not nhs.is_valid(value):
        raise ValidationError("Not a valid NHS number (10 digits with a correct check digit).")


class Patient(models.Model):
    """
    A patient registered at the practice.

    Deliberately small: this project is about the letters, so the record holds what matching a
    letter to a person needs (NHS number, name, date of birth) plus enough contact detail to be
    recognisable on screen.
    """

    class Sex(models.TextChoices):
        FEMALE = "female", "Female"
        MALE = "male", "Male"
        OTHER = "other", "Other"
        UNKNOWN = "unknown", "Not known"

    nhs_number = models.CharField(
        "NHS number", max_length=10, unique=True, validators=[validate_nhs_number]
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, db_index=True)
    date_of_birth = models.DateField()
    sex = models.CharField(max_length=10, choices=Sex.choices, default=Sex.UNKNOWN)

    address_line = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=100, blank=True)
    postcode = models.CharField(max_length=10, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)

    is_active = models.BooleanField(default=True, help_text="Still registered at the practice.")
    # A deceased patient stays on file (their letters still arrive and must still be matched) but is
    # shown as such everywhere, so nobody acts on a letter as if they were alive.
    deceased = models.BooleanField(default=False)
    date_of_death = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return f"{self.full_name} ({self.nhs_number_display})"

    def save(self, *args, **kwargs):
        self.nhs_number = nhs.normalise(self.nhs_number)
        self.postcode = self.postcode.upper().strip()
        super().save(*args, **kwargs)

    def clean(self):
        if self.date_of_death and not self.deceased:
            raise ValidationError({"deceased": "Tick deceased when a date of death is given."})

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def nhs_number_display(self):
        return nhs.format_display(self.nhs_number)

    def get_absolute_url(self):
        return reverse("patients:detail", args=[self.pk])
