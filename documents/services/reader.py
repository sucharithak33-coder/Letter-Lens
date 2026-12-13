"""
Read a letter with the models trained on the annotated dataset.

    findings   a spaCy named entity recognition (NER) model marks the words that are a diagnosis, a
               medicine (to act on or not), a test, a referral or something already done elsewhere
    certainty  a small classifier marks each diagnosis confirmed, possible ("Imp:") or suspected ("?")
    routing    a text classifier gives the chance that the letter belongs in each routed inbox

Every finding is a span of the letter's own words, so the models cannot invent a detail, and the span
is where the highlight is drawn. The routing chances are compared with the practice's thresholds in
Settings, so a practice decides how sure the model must be before a letter goes to an inbox.

The models are trained in `notebooks/02_training.ipynb` and saved in `MODELS_DIR`. Without them a letter
is not read — it lands in the practice inbox, unread, and says why.
"""

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

CODED_KINDS = ("diagnosis", "investigation")
ROUTED = ("safeguarding", "mental-health", "referral", "results")

# The dataset's answer-key fields, and the kind of finding each one is in LetterLens.
KIND_FROM_KEY = {"diagnoses": "diagnosis", "action": "medication", "no_action": "medication_no_action",
                 "tests": "investigation", "referrals": "referral_request", "not_for_us": "already_done"}

_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})


def fold(text):
    return unicodedata.normalize("NFKC", text or "").translate(_FOLD)


def normalise(value):
    return re.sub(r"\s+", " ", fold(value)).strip().lower()


# --- helpers shared with the notebooks (02_training.ipynb), so both treat text the same way ----------


def find_span(text, phrase):
    """Where `phrase` sits in `text`, allowing any whitespace (line breaks) between its words."""
    words = fold(phrase).split()
    if not words:
        return None
    pattern = r"\s+".join(re.escape(w) for w in words)
    m = re.search(pattern, fold(text), flags=re.IGNORECASE)
    return (m.start(), m.end()) if m else None


def certainty_context(text, start, end):
    """What a diagnosis's certainty is decided from: the words just before it, and the diagnosis itself."""
    return normalise(text[max(0, start - 40):start]) + " [dx] " + normalise(text[start:end])


# --- reading a letter -------------------------------------------------------------------------------


@dataclass
class RawFinding:
    kind: str
    label: str
    quote: str
    reason: str = ""
    confidence: str = "strong"
    certainty: str = ""
    snomed_search: str = ""


@dataclass
class RouteHit:
    inbox: str
    quote: str
    confidence: str
    reason: str
    probability: float = 0.0


@dataclass
class Analysis:
    model: str
    answered: bool = True
    note: str = ""
    summary: str = ""
    findings: list = field(default_factory=list)
    inboxes: list = field(default_factory=list)
    probabilities: dict = field(default_factory=dict)


REASONS = {
    "diagnosis": "A diagnosis given in the letter.",
    "medication": "A medicine the practice is asked to act on.",
    "medication_no_action": "A medicine that needs nothing from the practice.",
    "investigation": "A test the practice is asked to arrange.",
    "referral_request": "A referral the practice is asked to make.",
    "already_done": "Somebody else has already done this.",
}


class Reader:
    """The trained models, loaded once from `MODELS_DIR`."""

    def __init__(self, directory):
        import joblib
        import spacy

        directory = Path(directory)
        self.info = json.loads((directory / "info.json").read_text())
        self.ner = spacy.load(directory / "ner")
        self.certainty = joblib.load(directory / "certainty.joblib")
        self.routing_kind = self.info.get("routing_model", "tfidf")
        if self.routing_kind == "spacy":
            self.routing = spacy.load(directory / "routing_spacy")
        else:
            self.routing = joblib.load(directory / "routing_tfidf.joblib")
        self.name = f"LetterLens models ({self.info.get('trained_at', '')[:10]})"

    def route_probabilities(self, text):
        if self.routing_kind == "spacy":
            cats = self.routing(text).cats
            return {i: float(cats.get(i, 0.0)) for i in ROUTED}
        return {i: float(p) for i, p in zip(ROUTED, self.routing.predict_proba([text])[0])}

    def spans(self, text):
        """[(start, end, kind)] as found by the NER model."""
        return [(ent.start_char, ent.end_char, ent.label_) for ent in self.ner(text).ents]

    def read(self, text, kinds, inboxes, thresholds=None):
        thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        findings, seen = [], set()
        for start, end, kind in self.spans(text):
            if kind not in kinds:
                continue
            quote = text[start:end].strip()
            key = normalise(quote)
            if len(key) < 3 or key in seen:
                continue
            seen.add(key)
            certainty = ""
            if kind == "diagnosis":
                certainty = str(self.certainty.predict([certainty_context(text, start, end)])[0])
            label = re.sub(r"\s+", " ", quote)
            findings.append(RawFinding(kind=kind, label=label[:200], quote=quote[:500], reason=REASONS[kind],
                                       certainty=certainty, snomed_search=label if kind in CODED_KINDS else ""))
        probs = self.route_probabilities(text)
        hits = []
        for inbox in inboxes:
            p = probs.get(inbox, 0.0)
            if p >= thresholds.get(inbox, 0.5):
                hits.append(RouteHit(inbox, _evidence(text, findings, inbox), "strong",
                                     f"The routing model is {p:.0%} sure this letter is for this inbox.", p))
        return Analysis(model=self.name, findings=findings, inboxes=hits, probabilities=probs,
                        summary=summarise(findings))


# How sure the routing model must be before a letter is sent to an inbox. Lower for safeguarding and
# mental health: a letter that never reaches the lead is far worse than one that reaches them wrongly.
DEFAULT_THRESHOLDS = {"safeguarding": 0.3, "mental-health": 0.3, "referral": 0.5, "results": 0.5}


def _evidence(text, findings, inbox):
    """The words shown as the reason a letter went to an inbox: the related finding, or the opening line."""
    wanted = {"referral": "referral_request", "results": "investigation"}.get(inbox)
    for f in findings:
        if f.kind == wanted:
            return f.quote
    first = next((line.strip() for line in text.splitlines() if len(line.strip()) > 20), "")
    return first[:300]


def summarise(findings):
    """A short summary built from the findings — what the letter asks of the practice."""
    parts = []
    dx = [f.label + (f" ({f.certainty})" if f.certainty and f.certainty != "confirmed" else "") for f in findings if f.kind == "diagnosis"]
    if dx:
        parts.append("Diagnoses: " + "; ".join(dx) + ".")
    todo = [f.label for f in findings if f.kind in ("medication", "investigation", "referral_request")]
    if todo:
        parts.append("For the practice: " + "; ".join(todo) + ".")
    elif findings:
        parts.append("Nothing for the practice to do.")
    return " ".join(parts)[:2000]


@lru_cache(maxsize=1)
def _loaded(directory, stamp):
    return Reader(directory)


def get_reader():
    """The trained models, or None when they have not been trained yet."""
    directory = Path(settings.MODELS_DIR)
    info = directory / "info.json"
    if not info.exists():
        return None
    return _loaded(str(directory), info.stat().st_mtime)


def analyse(text, kinds, inboxes, thresholds=None):
    """Read one letter. Never raises: without trained models the letter comes back unread, with the reason."""
    if len(text.strip()) < 40:
        return Analysis(model="", answered=False, note="Too little text to read.")
    if not kinds and not inboxes:
        return Analysis(model="", answered=False, note="Every reading automation is switched off in Settings.")
    reader = get_reader()
    if reader is None:
        return Analysis(model="", answered=False, note="The models have not been trained yet. Run notebooks/02_training.ipynb.")
    return reader.read(text, kinds, inboxes, thresholds)
