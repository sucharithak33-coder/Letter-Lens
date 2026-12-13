from django.core.management.base import BaseCommand

from documents.models import Document
from documents.services import pipeline


class Command(BaseCommand):
    help = "Read letters again with the trained models (e.g. after training them again or changing settings)."

    def add_arguments(self, parser):
        parser.add_argument("ids", nargs="*", type=int, help="Document ids; default every letter not yet filed.")

    def handle(self, *args, **opts):
        qs = Document.objects.filter(filed_at__isnull=True).exclude(file="")
        if opts["ids"]:
            qs = Document.objects.filter(pk__in=opts["ids"])
        for d in qs:
            pipeline.process(d)
            status = "read" if d.read_by_model else f"NOT READ — {d.read_note}"
            self.stdout.write(f"#{d.pk} {d}: {d.findings.count()} findings, {d.annotations.count()} marks; {status}")
