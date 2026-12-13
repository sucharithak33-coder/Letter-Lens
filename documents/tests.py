import os
from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from patients.models import Patient

from .automations import plan
from .models import AutomationPolicy, Document, DocumentAnnotation, DocumentStream, SnomedConcept
from .services import ingest, matching, pipeline, placement, reader, render, snomed

LETTER = """Patient: Mr Alex Sample
DOB: 01/02/1960
NHS number: 943 476 5919

I saw Mr Sample in clinic. He has been diagnosed with atrial fibrillation. I have started apixaban 5 mg
twice daily. Please arrange a full blood count in 4 weeks. Already referred to cardiology by our team.
"""

# What the fake models "find" in LETTER, as the trained NER model would: (words, kind).
FOUND = [("atrial fibrillation", "diagnosis"), ("I have started apixaban 5 mg twice daily", "medication"),
         ("Please arrange a full blood count in 4 weeks", "investigation"),
         ("Already referred to cardiology by our team", "already_done")]


class FakeReader(reader.Reader):
    """The trained models' interface with fixed answers, so tests do not need training first."""

    def __init__(self, probabilities=None):
        self.info, self.routing_kind, self.name = {}, "tfidf", "test models"
        self.probabilities = probabilities or {}
        self.certainty = mock.Mock(predict=lambda xs: ["confirmed"] * len(xs))

    def spans(self, text):
        return [(*reader.find_span(text, words), kind) for words, kind in FOUND if reader.find_span(text, words)]

    def route_probabilities(self, text):
        return {i: self.probabilities.get(i, 0.0) for i in reader.ROUTED}


class Base(TestCase):
    def setUp(self):
        # Tests never depend on the models trained on this computer; a test that needs reading uses FakeReader.
        patcher = mock.patch("documents.services.reader.get_reader", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patient = Patient.objects.create(nhs_number="9434765919", first_name="Alex", last_name="Sample",
                                              date_of_birth=date(1960, 2, 1), sex="male")
        self.user = User.objects.create_user("reviewer", password="pw-for-tests-123")
        self.other = User.objects.create_user("colleague", password="pw-for-tests-123")
        SnomedConcept.objects.create(concept_id="49436004", term="Atrial fibrillation (disorder)", search_text="atrial fibrillation disorder")

    def ingest(self, data=None, name="letter.pdf", mime="application/pdf"):
        data = data or render.text_to_pdf(LETTER)
        msg = ingest.Message(message_id="m1", sender="clinic@test", subject="Clinic letter", received_at=timezone.now(),
                             attachments=[ingest.Attachment(name, mime, data)])
        return ingest.ingest_message(msg, Document.SourceKind.UPLOAD)


class MatchingTests(Base):
    def test_matches_beyond_doubt(self):
        self.assertEqual(matching.match(LETTER).patient, self.patient)

    def test_nhs_number_alone_is_not_enough(self):
        self.assertIn("date of birth", matching.match(LETTER.replace("DOB: 01/02/1960\n", "")).blocked_by)

    def test_wrong_dob_and_ocr_block(self):
        self.assertIsNone(matching.match(LETTER.replace("01/02/1960", "02/01/1960")).patient)
        self.assertIsNone(matching.match(LETTER, ocr_used=True).patient)


class ReaderTests(TestCase):
    def test_a_label_is_found_across_a_line_break(self):
        start, end = reader.find_span(LETTER, "I have started apixaban 5 mg twice daily")
        self.assertIn("\n", LETTER[start:end])

    def test_findings_are_the_letters_own_words_and_only_kinds_switched_on(self):
        read = FakeReader().read(LETTER, ["diagnosis", "medication"], [])
        self.assertEqual([f.kind for f in read.findings], ["diagnosis", "medication"])
        self.assertTrue(all(f.quote in LETTER for f in read.findings))
        self.assertEqual(read.findings[0].certainty, "confirmed")

    def test_an_inbox_opens_only_at_or_above_its_threshold(self):
        fake = FakeReader({"safeguarding": 0.4, "referral": 0.4})
        read = fake.read(LETTER, [], ["safeguarding", "referral"], {"safeguarding": 0.3, "referral": 0.5})
        self.assertEqual([h.inbox for h in read.inboxes], ["safeguarding"])

    def test_the_summary_is_built_from_the_findings(self):
        read = FakeReader().read(LETTER, list(reader.REASONS), [])
        self.assertIn("Diagnoses: atrial fibrillation", read.summary)
        self.assertIn("For the practice:", read.summary)


class PlacementTests(TestCase):
    def test_quote_across_a_line_break_is_placed_once(self):
        pages = placement.page_words(placement.open_pdf(render.text_to_pdf(LETTER)))
        page, boxes = placement.locate(pages, "I have started apixaban 5 mg twice daily")
        self.assertEqual(page, 1)
        self.assertEqual(len(boxes), 2)  # two lines
        self.assertTrue(all(0 <= b["x"] <= 1 and 0 <= b["y"] <= 1 for b in boxes))

    def test_short_quotes_are_not_placed(self):
        pages = placement.page_words(placement.open_pdf(render.text_to_pdf(LETTER)))
        self.assertIsNone(placement.locate(pages, "Sample"))


class SnomedImportTests(TestCase):
    def test_rf2_snapshot_keeps_clinical_concepts_and_synonyms(self):
        import io
        import tempfile
        import zipfile
        from pathlib import Path

        concepts = "id\teffectiveTime\tactive\tmoduleId\tdefinitionStatusId\n195967001\t2020\t1\tm\td\n410607006\t2020\t1\tm\td\n1\t2020\t0\tm\td\n"
        head = "id\teffectiveTime\tactive\tmoduleId\tconceptId\tlanguageCode\ttypeId\tterm\tcaseSignificanceId\n"
        rows = [("195967001", "900000000000003001", "Asthma (disorder)"), ("195967001", "900000000000013009", "Bronchial asthma"),
                ("410607006", "900000000000003001", "Organism (organism)")]
        descriptions = head + "".join(f"{i}\t2020\t1\tm\t{c}\ten\t{t}\t{term}\tx\n" for i, (c, t, term) in enumerate(rows))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "release.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("R/Snapshot/Terminology/sct2_Concept_Snapshot_INT.txt", concepts)
                z.writestr("R/Snapshot/Terminology/sct2_Description_Snapshot-en_INT.txt", descriptions)
            self.assertEqual(snomed.import_rf2(path), (1, 2))  # the organism is left out
        self.assertEqual([r["concept_id"] for r in snomed.search("bronchial asthma")], ["195967001"])


class ExtractTests(TestCase):
    def test_scrambled_text_is_unreadable_but_normal_text_is_fine(self):
        from .services import extract
        self.assertTrue(extract.unreadable("\x00P\x00P\x00R\x00O\x00\x12\x00/\n\x00!\x00\x03" * 50))
        self.assertFalse(extract.unreadable(LETTER))


class SettingsTests(TestCase):
    def test_highlight_needs_its_finder(self):
        steps = plan({"findDiagnoses": {"enabled": False}})
        self.assertNotIn("diagnosis", steps["detect"])
        self.assertNotIn("diagnosis", steps["marks"])

    def test_inboxes_are_off_until_switched_on(self):
        self.assertEqual(plan({})["ask_inboxes"], [])
        self.assertIn("safeguarding", plan({"routeSafeguarding": {"enabled": True}})["ask_inboxes"])


class PipelineTests(Base):
    def test_without_trained_models_the_letter_is_not_read_and_says_why(self):
        (doc, _), = self.ingest()
        with mock.patch("documents.services.reader.get_reader", return_value=None):
            pipeline.process(doc)
        self.assertIs(doc.read_by_model, False)
        self.assertIn("02_training.ipynb", doc.read_note)
        self.assertTrue(doc.streams.filter(stream="practice", state="new").exists())

    def test_model_reading_draws_automatic_marks_and_routes(self):
        AutomationPolicy.objects.create(tasks={"routeSafeguarding": {"enabled": True}, "routeReferrals": {"enabled": True}})
        (doc, _), = self.ingest()
        fake = FakeReader({"safeguarding": 0.9, "referral": 0.35})
        with mock.patch("documents.services.reader.get_reader", return_value=fake):
            pipeline.process(doc)
        self.assertTrue(doc.read_by_model)
        self.assertEqual(doc.findings.count(), 4)
        self.assertTrue(doc.annotations.filter(source="automatic").exists())
        self.assertEqual(doc.patient, self.patient)
        self.assertTrue(doc.streams.filter(stream="safeguarding", opened_by="model").exists())
        # Referral is below its 50% threshold but close, so it is offered rather than opened.
        self.assertFalse(doc.streams.filter(stream="referral").exists())
        self.assertEqual([s["inbox"] for s in doc.suggested_inboxes], ["referral"])
        self.assertEqual(doc.route_probabilities["safeguarding"], 0.9)

    def test_duplicate_is_suppressed_and_counted(self):
        data = render.text_to_pdf(LETTER)
        (doc, created), = self.ingest(data)
        (again, created_again), = self.ingest(data, "FINAL letter.pdf")
        again.refresh_from_db()
        self.assertEqual((created, created_again, again.pk, again.duplicate_count), (True, False, doc.pk, 1))

    def test_marks_comments_codes_save_at_once_and_who_may_delete(self):
        (doc, _), = self.ingest()
        pipeline.process(doc)
        pipeline.claim(doc, self.user)
        pipeline.save_entry(doc, self.user, {"type": "annotation", "kind": "highlight", "page": 1, "text": "atrial fibrillation",
                                             "rects": [{"x": .1, "y": .1, "width": .2, "height": .02}, {"x": .1, "y": .13, "width": .1, "height": .02}]})
        pipeline.save_entry(doc, self.user, {"type": "comment", "body": "Rang the ward"})
        pipeline.save_entry(doc, self.user, {"type": "code", "concept_id": "49436004", "page": 1, "box": {"x": .1, "y": .1, "width": .2, "height": .05}})
        self.assertEqual(doc.annotations.filter(kind="highlight", source="person").count(), 2)  # one per line
        self.assertEqual(doc.codes.get().annotation.kind, "rectangle")
        with self.assertRaises(pipeline.ActionError):
            pipeline.save_entry(doc, self.user, {"type": "code", "concept_id": "123456"})  # not in the official list
        mark = doc.annotations.filter(kind="highlight").first()
        with self.assertRaises(pipeline.ActionError):
            pipeline.delete_annotation(mark, self.other)  # only the author
        pipeline.delete_annotation(mark, self.user)
        self.assertTrue(doc.events.filter(action="annotation_removed").exists())

    def test_filing_needs_the_patient_matched_first(self):
        (doc, _), = self.ingest()  # not processed, so no patient yet
        with self.assertRaises(pipeline.ActionError):
            pipeline.claim(doc, self.user)
        pipeline.match_manually(doc, self.patient, self.user)
        pipeline.claim(doc, self.user)

    def test_marking_up_needs_filing_started(self):
        (doc, _), = self.ingest()
        pipeline.process(doc)
        with self.assertRaises(pipeline.ActionError):
            pipeline.save_entry(doc, self.user, {"type": "comment", "body": "Looking at this"})
        pipeline.claim(doc, self.user)
        pipeline.save_entry(doc, self.user, {"type": "comment", "body": "Looking at this"})
        with self.assertRaises(pipeline.ActionError):
            pipeline.claim(doc, self.other)  # somebody else is filing it
        pipeline.claim(doc, self.other, take_over=True)
        doc.refresh_from_db()
        self.assertEqual(doc.assigned_to, self.other)

    def test_routed_inbox_can_be_worked_without_filing(self):
        (doc, _), = self.ingest()
        pipeline.add_stream(doc, "safeguarding", self.user)
        pipeline.save_entry(doc, self.other, {"type": "comment", "body": "Safeguarding lead read this"})

    def test_sent_once_and_each_inbox_finishes_its_own_copy(self):
        (doc, _), = self.ingest()
        pipeline.add_stream(doc, "safeguarding", self.user)
        with self.assertRaises(pipeline.ActionError):
            pipeline.add_stream(doc, "safeguarding", self.user)  # already there
        pipeline.complete_stream(doc, "safeguarding", self.other)
        with self.assertRaises(pipeline.ActionError):
            pipeline.add_stream(doc, "safeguarding", self.user)  # already dealt with there
        self.assertTrue(doc.streams.filter(stream="practice", state="new").exists())  # reception's copy untouched
        self.assertTrue(doc.events.filter(action="stream_opened", detail__icontains="Sent to the Safeguarding").exists())

    def test_history_holds_only_what_happened(self):
        (doc, _), = self.ingest()
        pipeline.process(doc)  # no API key: not read
        self.assertFalse(doc.events.filter(action__in=["not_read", "unmatched"]).exists())

    def test_complete_files_and_finishes(self):
        (doc, _), = self.ingest()
        pipeline.process(doc)
        self.assertTrue(any("Date of birth" in line for line in doc.match_details))
        pipeline.complete(doc, self.user)
        doc.refresh_from_db()
        self.assertIsNotNone(doc.filed_at)
        self.assertEqual(doc.streams.get(stream="practice").state, DocumentStream.State.COMPLETED)

    def test_complete_can_require_the_nhs_number(self):
        AutomationPolicy.objects.create(workflow={"confirmNhsOnComplete": True})
        (doc, _), = self.ingest()
        pipeline.process(doc)
        with self.assertRaises(pipeline.ActionError):
            pipeline.complete(doc, self.user, "9434765918")
        pipeline.complete(doc, self.user, "943 476 5919")

    def test_routing_is_additive_and_rejection_needs_a_reason(self):
        (doc, _), = self.ingest()
        pipeline.add_stream(doc, "safeguarding", self.user)
        with self.assertRaises(pipeline.ActionError):
            pipeline.reject_stream(doc, "safeguarding", self.user, "")
        with self.assertRaises(pipeline.ActionError):
            pipeline.reject_stream(doc, "practice", self.user, "not ours")
        pipeline.reject_stream(doc, "safeguarding", self.user, "About the mother, not the child")
        self.assertTrue(doc.streams.filter(stream="practice", state="new").exists())

    def test_unreadable_scan_becomes_exception(self):
        import fitz
        text_pdf = fitz.open(stream=render.text_to_pdf(LETTER), filetype="pdf")
        scan = fitz.open()
        page = scan.new_page()
        page.insert_image(page.rect, stream=text_pdf[0].get_pixmap(dpi=80).tobytes("png"))
        (doc, _), = self.ingest(scan.tobytes(), "scan.pdf")
        pipeline.process(doc)
        self.assertTrue(doc.lifecycle == Document.Lifecycle.EXCEPTION or doc.ocr_used)

    def test_word_letter_gets_a_viewing_pdf(self):
        import io

        import docx
        d = docx.Document()
        for line in LETTER.splitlines():
            d.add_paragraph(line)
        buf = io.BytesIO()
        d.save(buf)
        (doc, _), = self.ingest(buf.getvalue(), "letter.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        pipeline.process(doc)
        self.assertTrue(doc.view_file)
        self.assertEqual(doc.patient, self.patient)

    def test_automatic_mark_can_be_cleared_by_anyone(self):
        (doc, _), = self.ingest()
        mark = DocumentAnnotation.objects.create(document=doc, page=1, kind="highlight", x=0, y=0, width=.1, height=.1, source="automatic")
        pipeline.delete_annotation(mark, self.other)
        self.assertFalse(DocumentAnnotation.objects.filter(pk=mark.pk).exists())


class ImportDatasetTests(TestCase):
    """The Kaggle dataset's layout: patients.csv, letters.csv and letters/*.pdf, possibly inside a folder."""

    def test_imports_patients_and_letters_once(self):
        import csv
        import tempfile
        from pathlib import Path

        from django.core.management import call_command

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "synthetic-uk-gp-hospital-letters"
            (root / "letters").mkdir(parents=True)
            (root / "letters" / "L0001.pdf").write_bytes(render.text_to_pdf(LETTER))
            with (root / "patients.csv").open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["patient_id", "nhs_number", "first_name", "last_name", "date_of_birth", "sex", "address_line", "city", "postcode"])
                w.writerow(["P0001", "9434765919", "Alex", "Sample", "1960-02-01", "male", "1 High Street", "Redcar", "TS10 1AB"])
            with (root / "letters.csv").open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["letter_id", "file", "letter_type", "case", "sender", "subject", "letter_date"])
                w.writerow(["L0001", "letters/L0001.pdf", "outpatient_letter", "normal", "clinic@hospital.example", "Clinic letter", "2026-10-01"])
            call_command("import_dataset", tmp, stdout=open(os.devnull, "w"))
            call_command("import_dataset", tmp, stdout=open(os.devnull, "w"))  # again: nothing doubled
        self.assertEqual(Patient.objects.filter(nhs_number="9434765919").count(), 1)
        doc = Document.objects.get()
        self.assertEqual((doc.sender, doc.subject, doc.source_kind), ("clinic@hospital.example", "Clinic letter", "dataset"))
        self.assertTrue(doc.streams.filter(stream="practice").exists())
