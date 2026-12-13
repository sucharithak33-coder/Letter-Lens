"""
SNOMED CT codes, from the official list only (RQ3).

## Only from the official list

Each diagnosis or test the model finds is searched for in the imported official terms, and the best
matches are suggested. Nothing types a code number, so no invented code can ever be suggested, and a
person always chooses whether to add one.

## Search

Every official wording — the fully specified name and the synonyms — is in `SnomedTerm`, and on
SQLite also in a full-text index (`snomed_fts`, BM25-ranked, stemmed), which handles the full UK
release (over a million wordings) without loading it into memory. On another database it falls back
to matching every word with LIKE.
"""

import csv
import io
import logging
import math
import re
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction

from ..models import SnomedConcept, SnomedTerm

logger = logging.getLogger(__name__)

_WORD = re.compile(r"[a-z0-9]+")

# The parts of SNOMED CT a GP codes from a letter. Organisms, substances, body structures, devices
# and the like are left out of the RF2 import — they are not what a diagnosis or a test is coded as.
# Morphologic abnormalities ("Scalding injury (morphologic abnormality)") describe tissue, not what a
# GP records, and outrank the disorder a letter actually means — so they are left out.
CLINICAL_TAGS = ("(disorder)", "(finding)", "(procedure)", "(observable entity)", "(situation)",
                 "(regime/therapy)", "(event)")

FSN, SYNONYM = "900000000000003001", "900000000000013009"


def search_text(term):
    return " ".join(_WORD.findall(term.lower()))


def is_installed():
    return SnomedConcept.objects.exists()


def is_official(concept_id):
    return SnomedConcept.objects.filter(concept_id=str(concept_id)).exists()


def _fts(words, joiner, limit):
    match = f" {joiner} ".join(f'"{w}"*' for w in words)
    with connection.cursor() as cur:
        cur.execute("SELECT concept_id, term, bm25(snomed_fts) FROM snomed_fts WHERE snomed_fts MATCH %s "
                    "ORDER BY bm25(snomed_fts) LIMIT %s", [match, limit * 6])
        return cur.fetchall()


# Words that carry no clinical meaning, so a whole selected sentence still finds its concept. This is
# about searching text, not about deciding what is important — that stays with the model.
STOP = set("""a an and are as at be been but by for from had has have he her his i in is it its me my no not of on or
our she that the their them they this to was we were which who will with you your patient patients diagnosis diagnosed
diagnoses confirmed today todays dear dr mr mrs ms please thank thanks known history impression imp possible probable
likely suspected query noted seen reviewed clinic letter""".split())


def _same(word, token):
    """'arthritis' matches 'arthritic', 'kidney' matches 'kidneys' — a shared stem, without a stemmer."""
    if word == token:
        return True
    n = min(len(word), len(token))
    return n >= 4 and word[: max(4, n - 2)] == token[: max(4, n - 2)]


# When two concepts cover the query equally well, the clinical state a letter describes beats the
# admin around it ("Diabetes mellitus type 2" before "Diabetes type 2 review").
TAG_BONUS = {"(disorder)": 0.15, "(finding)": 0.10, "(situation)": 0.05, "(procedure)": 0.05, "(observable entity)": 0.05}


def _rank(words, rows, limit):
    """
    Order candidates by how much of the query they contain, weighted by how rare each word is —
    'osteoarthritis' counts for far more than 'right' — less a little for words the query did not ask for.
    """
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM snomed_fts")
        total = cur.fetchone()[0] or 1
        idf = {}
        for w in set(words):
            cur.execute("SELECT count(*) FROM snomed_fts WHERE snomed_fts MATCH %s", [f'"{w}"*'])
            idf[w] = math.log(total / (1 + cur.fetchone()[0]))
    mean = sum(idf.values()) / len(idf)
    names = dict(SnomedConcept.objects.filter(concept_id__in={r[0] for r in rows}).values_list("concept_id", "term"))

    def part_score(text):
        tokens = _WORD.findall(text.lower().split(" (")[0])
        hit = {w for w in idf if any(_same(w, t) for t in tokens)}
        # Words the query did not ask for count against a term — clinical words a lot, small words a
        # little — so plain "COPD" beats "Suspected COPD" and "Education about COPD".
        extra = sum(1 for t in tokens if t not in STOP and not any(_same(w, t) for w in idf))
        small = sum(1 for t in tokens if t in STOP)
        return sum(idf[w] for w in hit) - 0.12 * mean * extra - 0.05 * mean * small

    scored = {}
    for concept_id, term, _ in rows:
        # "COPD - Chronic obstructive pulmonary disease": an abbreviation and its expansion are two
        # wordings of one thing, so each side is scored on its own.
        score = max(part_score(part) for part in term.split(" - "))
        fsn = names.get(concept_id, "")
        score += mean * next((b for tag, b in TAG_BONUS.items() if fsn.endswith(tag)), 0)
        if score > scored.get(concept_id, (float("-inf"),))[0]:
            scored[concept_id] = (score, term)
    # Equal scores: the shorter wording is the more general concept, which is usually the one meant.
    best = sorted(scored.items(), key=lambda kv: (-kv[1][0], len(kv[1][1])))[:limit]
    return [(cid, term, score) for cid, (score, term) in best]


def search(query, limit=10):
    """[{concept_id, term, matched}] — `term` is the concept's full name, `matched` the wording that hit."""
    query = (query or "").strip()
    if not query:
        return []
    if query.isdigit():
        return [{"concept_id": c.concept_id, "term": c.term, "matched": c.term}
                for c in SnomedConcept.objects.filter(concept_id__startswith=query)[:limit]]
    words = [w for w in _WORD.findall(query.lower()) if w not in STOP][:10] or _WORD.findall(query.lower())[:10]
    if not words:
        return []
    if connection.vendor == "sqlite":
        # Every wording sharing any meaningful word, then ranked by how much of the query each one
        # covers — so a whole selected sentence still finds the concept inside it.
        candidates = _fts(words, "AND", limit)
        for w in words:  # each word's own best matches, so a rare word is never crowded out by common ones
            candidates += _fts([w], "AND", 8)
        rows = _rank(words, candidates, limit)
    else:
        qs = SnomedTerm.objects.all()
        for w in words:
            qs = qs.filter(term__icontains=w)
        rows = [(t.concept_id, t.term, 0) for t in qs[: limit * 6]]
    seen, out = set(), []
    names = {}
    for concept_id, matched, _ in rows:
        if concept_id in seen:
            continue
        seen.add(concept_id)
        out.append({"concept_id": concept_id, "matched": matched})
        if len(out) >= limit:
            break
    names = dict(SnomedConcept.objects.filter(concept_id__in=[o["concept_id"] for o in out]).values_list("concept_id", "term"))
    for o in out:
        o["term"] = names.get(o["concept_id"], o["matched"])
    return out


# --- importing ------------------------------------------------------------------------------------


@transaction.atomic
def _replace(concepts, terms):
    """concepts: {id: (fsn, cluster)}; terms: [(id, wording)]."""
    SnomedConcept.objects.all().delete()
    SnomedTerm.objects.all().delete()
    SnomedConcept.objects.bulk_create(
        [SnomedConcept(concept_id=cid, term=fsn[:500], search_text=search_text(fsn)[:500], cluster=cluster[:300])
         for cid, (fsn, cluster) in concepts.items()], batch_size=5000)
    SnomedTerm.objects.bulk_create([SnomedTerm(concept_id=cid, term=t[:500]) for cid, t in terms], batch_size=5000)
    if connection.vendor == "sqlite":
        with connection.cursor() as cur:
            cur.execute("DELETE FROM snomed_fts")
            cur.execute("INSERT INTO snomed_fts (term, concept_id) SELECT term, concept_id FROM documents_snomedterm")
    return len(concepts), len(terms)


def import_cluster_csv(path):
    """The NHS TRUD primary care cluster file (GPData_Cluster_Refset_*.csv). Fully specified names only."""
    concepts = {}
    with Path(path).open(encoding="cp1252", newline="") as fh:  # the TRUD CSV is Windows-1252
        for row in csv.DictReader(fh):
            if row["Active_Code_Status"] == "1" and row["Active_in_Refset"] == "1":
                concepts.setdefault(row["ConceptId"], (row["ConceptId_Description"], row["Cluster_Desc"]))
    return _replace(concepts, [(cid, fsn) for cid, (fsn, _) in concepts.items()])


def _rf2_files(path):
    """Yield (name, text-stream) for the Snapshot Concept and English Description files, from a folder or a .zip."""
    path = Path(path)
    wanted = lambda n: "/Snapshot/Terminology/" in n.replace("\\", "/") and (  # noqa: E731
        Path(n).name.startswith("sct2_Concept_") or (Path(n).name.startswith("sct2_Description_") and "-en" in Path(n).name))
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if wanted(name):
                    yield name, io.TextIOWrapper(z.open(name), encoding="utf-8")
    else:
        for f in path.rglob("*.txt"):
            if wanted(str(f)):
                yield str(f), f.open(encoding="utf-8")


def import_rf2(path):
    """
    A full SNOMED CT release in RF2 (for example the UK Monolith or UK Clinical Edition Snapshot).

    Active concepts only, in the clinical hierarchies a GP codes from; every active English fully
    specified name and synonym is kept, so "heart attack" finds myocardial infarction.
    """
    files = list(_rf2_files(path))
    concept_files = [f for n, f in files if Path(n).name.startswith("sct2_Concept_")]
    description_files = [f for n, f in files if Path(n).name.startswith("sct2_Description_")]
    if not concept_files or not description_files:
        raise ValueError("No Snapshot/Terminology Concept and Description files found. Use the RF2 Snapshot release.")
    active = set()
    for fh in concept_files:
        for row in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["active"] == "1":
                active.add(row["id"])
    fsn, synonyms = {}, []
    for fh in description_files:
        for row in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["active"] != "1" or row["conceptId"] not in active:
                continue
            if row["typeId"] == FSN:
                fsn[row["conceptId"]] = row["term"]
            elif row["typeId"] == SYNONYM:
                synonyms.append((row["conceptId"], row["term"]))
    keep = {cid: (name, "") for cid, name in fsn.items() if name.endswith(CLINICAL_TAGS)}
    terms = [(cid, name) for cid, (name, _) in keep.items()] + [(cid, t) for cid, t in synonyms if cid in keep]
    return _replace(keep, terms)


# --- suggesting -----------------------------------------------------------------------------------

def suggest_for(findings, limit=None):
    """{finding_index: [candidate]} — the closest official terms for each finding's words."""
    if not findings or not is_installed():
        return {}
    limit = limit or settings.SNOMED_CANDIDATES
    found = {i: search(f.snomed_search or f.label, limit) for i, f in enumerate(findings)}
    return {i: c for i, c in found.items() if c}
