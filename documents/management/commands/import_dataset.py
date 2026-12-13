"""
Load the "Synthetic UK GP Hospital Letters" dataset from Kaggle into LetterLens.

    python3 manage.py import_dataset                         # from data/dataset/
    python3 manage.py import_dataset ~/Downloads/archive.zip  # or straight from the Kaggle download
    python3 manage.py import_dataset --limit 20 --read        # 20 letters, and have the models read them

Patients come from `patients.csv` and letters from `letters.csv`, each with its own sender, subject
and date, exactly as if it had arrived by email. Importing again is safe: patients are matched by NHS
number, and a letter already in LetterLens is recognised by its file and not added twice.
"""

import csv
import zipfile
from datetime import date, datetime, time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from documents.models import Document
from documents.services import ingest, pipeline
from patients.models import Patient


def find_root(path):
    """The folder holding letters.csv, wherever Kaggle's zip put it."""
    hits = sorted(Path(path).rglob("letters.csv"))
    if not hits:
        raise CommandError(f"No letters.csv found in {path}. Is this the dataset folder?")
    return hits[0].parent


class Command(BaseCommand):
    help = "Load patients and letters from the Kaggle dataset (a folder or its .zip download)."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", default=str(settings.DATASET_DIR),
                            help="The dataset folder, or the .zip downloaded from Kaggle (default: data/dataset).")
        parser.add_argument("--limit", type=int, help="Only the first N letters.")
        parser.add_argument("--read", action="store_true", help="Have the trained models read the new letters straight away.")

    def handle(self, *args, **opts):
        path = Path(opts["path"]).expanduser()
        if path.suffix == ".zip":
            target = Path(settings.DATASET_DIR)
            target.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(path) as z:
                z.extractall(target)
            self.stdout.write(f"Unzipped to {target}")
            path = target
        if not path.exists():
            raise CommandError(f"{path} not found. Download the dataset from Kaggle and unzip it there.")
        root = find_root(path)

        made = 0
        with (root / "patients.csv").open(newline="") as fh:
            for row in csv.DictReader(fh):
                _, created = Patient.objects.get_or_create(nhs_number=row["nhs_number"], defaults=dict(
                    first_name=row["first_name"], last_name=row["last_name"],
                    date_of_birth=date.fromisoformat(row["date_of_birth"]), sex=row["sex"],
                    address_line=row["address_line"], city=row["city"], postcode=row["postcode"]))
                made += created
        self.stdout.write(f"Patients: {made} added")

        with (root / "letters.csv").open(newline="") as fh:
            rows = list(csv.DictReader(fh))[: opts["limit"] or None]
        added = repeats = 0
        for row in rows:
            data = (root / row["file"]).read_bytes()
            received = timezone.make_aware(datetime.combine(date.fromisoformat(row["letter_date"]), time(9, 0)))
            message = ingest.Message(message_id=f"dataset:{row['letter_id']}", sender=row["sender"],
                                     subject=row["subject"], received_at=received,
                                     attachments=[ingest.Attachment(f"{row['letter_id']}.pdf", "application/pdf", data)])
            _, created = ingest.ingest_attachment(message, message.attachments[0], Document.SourceKind.DATASET)
            added += created
            repeats += not created
        self.stdout.write(f"Letters: {added} added, {repeats} already here (or the same file twice)")

        if opts["read"]:
            done = pipeline.process_pending()
            self.stdout.write(f"The models read {sum(1 for d in done if d.read_by_model)} of {len(done)} new letters.")
        else:
            self.stdout.write("Not read yet: press 'Check for new letters', or run `python3 manage.py process_documents`.")
        self.stdout.write(self.style.SUCCESS("Done. Open http://127.0.0.1:8000/documents/"))
