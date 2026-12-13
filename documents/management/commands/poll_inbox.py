from django.core.management.base import BaseCommand

from documents.services import ingest, pipeline


class Command(BaseCommand):
    help = "Collect new letters from the inbox (folder or IMAP), then have the trained models read them."

    def add_arguments(self, parser):
        parser.add_argument("--source", choices=["folder", "imap"], help="Overrides INBOX_SOURCE.")
        parser.add_argument("--no-read", action="store_true", help="Only collect; do not read.")

    def handle(self, *args, **opts):
        created = ingest.poll(ingest.get_source(opts["source"]))
        self.stdout.write(f"Collected {len(created)} new document(s).")
        if opts["no_read"]:
            return
        for d in pipeline.process_pending():
            inboxes = ", ".join(s.stream for s in d.streams.exclude(stream="practice")) or "practice only"
            status = "read" if d.read_by_model else f"NOT READ — {d.read_note or d.lifecycle_note}"
            self.stdout.write(f"  #{d.pk} {d}: {d.findings.count()} findings, {d.annotations.count()} marks, {inboxes}; {status}")
        self.stdout.write(self.style.SUCCESS("Done. Open http://127.0.0.1:8000/documents/"))
