from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import nhs
from .models import Patient


class NhsNumberTests(TestCase):
    def test_valid_and_invalid(self):
        self.assertTrue(nhs.is_valid("943 476 5919"))
        self.assertFalse(nhs.is_valid("9434765918"))  # wrong check digit
        self.assertFalse(nhs.is_valid("12345"))

    def test_normalised_on_save(self):
        p = Patient.objects.create(nhs_number="943 476 5919", first_name="A", last_name="Test", date_of_birth=date(1970, 1, 1))
        self.assertEqual(p.nhs_number, "9434765919")
        self.assertEqual(p.nhs_number_display, "943 476 5919")


class PatientViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("staff", password="pw-for-tests-123")
        self.client.force_login(self.user)

    def test_register_rejects_bad_nhs_number(self):
        r = self.client.post(reverse("patients:create"), {
            "nhs_number": "1234567890", "first_name": "A", "last_name": "B", "date_of_birth": "1980-01-01", "sex": "female",
            "is_active": "on",
        })
        self.assertContains(r, "Not a valid NHS number")
        self.assertFalse(Patient.objects.exists())

    def test_register_and_search(self):
        self.client.post(reverse("patients:create"), {
            "nhs_number": "943 476 5919", "first_name": "Alex", "last_name": "Sample", "date_of_birth": "1980-01-01",
            "sex": "female", "is_active": "on",
        })
        self.assertTrue(Patient.objects.filter(nhs_number="9434765919").exists())
        r = self.client.get(reverse("patients:list"), {"q": "9434765919"})
        self.assertContains(r, "SAMPLE")
