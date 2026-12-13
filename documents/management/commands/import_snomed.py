from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from documents.services import snomed


class Command(BaseCommand):
    help = (
        "Install the official SNOMED CT list that codes are chosen from.\n"
        "  --rf2 PATH   a full RF2 release, Snapshot (a .zip or unzipped folder), e.g. the UK Monolith Edition\n"
        "  --file PATH  the TRUD primary care cluster CSV (smaller; default: the one in data/snomed/)"
    )

    def add_arguments(self, parser):
        parser.add_argument("--rf2", help="RF2 release .zip or folder (Snapshot).")
        parser.add_argument("--file", help="GPData_Cluster_Refset_*.csv")

    def handle(self, *args, **opts):
        try:
            if opts["rf2"]:
                self.stdout.write("Reading the RF2 release — this takes a few minutes for the full UK edition…")
                concepts, terms = snomed.import_rf2(opts["rf2"])
            else:
                path = opts["file"]
                if not path:
                    found = sorted((settings.BASE_DIR / "data" / "snomed").glob("GPData_Cluster_Refset_*.csv"))
                    if not found:
                        raise CommandError("Nothing to import. Pass --rf2 or --file (see README: SNOMED CT).")
                    path = found[-1]
                if not Path(path).exists():
                    raise CommandError(f"{path} not found")
                concepts, terms = snomed.import_cluster_csv(path)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Installed {concepts:,} SNOMED CT concepts ({terms:,} searchable wordings)."))
