"""
What the practice asks LetterLens to do to a letter the moment it arrives, before anybody opens it.

## One table, because three places need the same list

The settings screen and the pipeline both need to know which automations exist, which of them draw on
the letter, and in what colour. Written out twice those copies drift, so they are all built from
`AUTOMATIONS`. Adding an automation is one entry here.

## Detection and highlighting are separate switches

You cannot colour in a diagnosis nobody looked for, so a highlight switch `depends_on` its finder.
A practice that wants the diagnoses listed but not the page covered in yellow is a real practice.

## Nothing here decides what is important

These switches say which kinds of finding to keep and which inboxes to use. Whether a sentence is a
diagnosis, a test the practice must do or a medicine needing no action is decided by the models
trained on the annotated dataset (`services/reader.py`) — there are no keyword rules in LetterLens.

## Routed inboxes are off until the practice turns them on

Including safeguarding, and it is stated because it is the one with a cost: with the switch off, a
safeguarding letter reaches the practice inbox and nobody else.
"""

# Offered rather than enforced. Practices already have conventions ("yellow means chase") and the
# colour of every highlighting automation can be changed. All light enough to read black text through.
PALETTE = [
    ("#FFF176", "Yellow"),
    ("#A5D6A7", "Green"),
    ("#F48FB1", "Pink"),
    ("#90CAF9", "Blue"),
    ("#FFCC80", "Orange"),
    ("#CE93D8", "Purple"),
]

# The kinds of finding the NER model is trained to find, one per kind of item in the dataset's answer keys.
KINDS = {
    "diagnosis": {"title": "Diagnosis",
                  "detail": "A condition the letter gives for the patient, marked confirmed, possible (\"Imp:\") or suspected (\"?\")."},
    "investigation": {"title": "Test to do", "detail": "A test the letter asks the practice to arrange, do or repeat."},
    "referral_request": {"title": "Referral to make", "detail": "A referral the letter asks the practice to make."},
    "already_done": {"title": "Already done elsewhere",
                     "detail": "A referral, test or follow-up somebody else has already arranged — nothing to do."},
    "medication": {"title": "Medication — practice to act",
                   "detail": "A medicine the practice must start, stop, change, add to repeats or review."},
    "medication_no_action": {"title": "Medication — no action needed",
                             "detail": "A medicine continued unchanged or managed elsewhere."},
}

FINDING_TYPES = list(KINDS)

# The routed inboxes. Every letter is always in the practice inbox; these are additional. The first
# four are decided by the routing model; bloods and pharmacy are opened from the findings.
INBOXES = {
    "safeguarding": {"title": "Safeguarding",
                     "detail": "A safeguarding concern about a child or an adult at risk."},
    "mental-health": {"title": "Mental health",
                      "detail": "An overdose, self-harm, suicidal thoughts, someone found unsafe, or a mental health review."},
    "referral": {"title": "Referrals", "detail": "The practice is asked to make a referral."},
    "results": {"title": "Results", "detail": "Results the practice has to act on."},
    "bloods": {"title": "Bloods", "detail": "Opened from the 'test to do' findings.", "from_finding": "investigation"},
    "pharmacy": {"title": "Pharmacy", "detail": "Opened from the 'medication — practice to act' findings.",
                 "from_finding": "medication"},
}

AUTOMATIONS = [
    {"key": "routeSafeguarding", "routes": "safeguarding", "label": "Send safeguarding letters to the safeguarding inbox",
     "help": "Decided by what happened, not who sent it — a child protection conference, but equally an A&E letter about "
             "a baby with a burn, neglect, domestic abuse, or an adult at risk. Off means these stay in the practice inbox only.",
     "default": False},
    {"key": "routeMentalHealth", "routes": "mental-health", "label": "Send mental health letters to the mental health inbox",
     "help": "An overdose, self-harm, someone found in an unsafe state, or a crisis — from A&E, the police or a mental "
             "health team. A mental health team writing about something routine is not sent here.",
     "default": False},
    {"key": "routeResults", "routes": "results", "label": "Send results that need acting on to the results inbox",
     "help": "Blood, imaging and other results the practice has to act on. Results that need no action are not sent.",
     "default": False},
    {"key": "routeReferrals", "routes": "referral", "label": "Send letters asking for a referral to the referrals inbox",
     "help": '"Please refer", "consider referral", a returned referral. Not "has been referred" — somebody else did that.',
     "default": False},

    {"key": "findDiagnoses", "finds": "diagnosis", "label": "Find the diagnoses",
     "help": "Lists every diagnosis in the letter, each quoted and marked confirmed, possible (\"Imp:\") or suspected. "
             "It does not code anything and does not write to the record.", "default": True},
    {"key": "highlightDiagnoses", "marks": "diagnosis", "label": "Highlight them on the letter",
     "help": "Marks each diagnosis where it appears — possible and suspected ones too.",
     "default": True, "colour": "#FFF176", "depends_on": "findDiagnoses"},

    {"key": "findInvestigations", "finds": "investigation", "label": "Find tests the practice has to do",
     "help": "Bloods, ECGs, imaging, monitoring the letter asks the practice to do. Not a test the hospital will do.", "default": True},
    {"key": "highlightInvestigations", "marks": "investigation", "label": "Highlight them on the letter",
     "help": "Marks the test and the sentence asking for it, in green like every other piece of work.",
     "default": True, "colour": "#A5D6A7", "depends_on": "findInvestigations"},
    {"key": "sendInvestigationsToInbox", "routes": "bloods", "label": "Put them in the bloods inbox",
     "help": "Opens the bloods inbox on the letter. It stays in the practice inbox as well.",
     "default": False, "depends_on": "findInvestigations"},

    {"key": "findReferralActions", "finds": "referral_request", "label": "Find referrals the practice has to make",
     "help": '"Please refer", "consider referral", a returned referral. Not "has been referred".', "default": True},
    {"key": "highlightReferralActions", "marks": "referral_request", "label": "Highlight them on the letter",
     "help": "Marks the request and the service named in it.",
     "default": True, "colour": "#A5D6A7", "depends_on": "findReferralActions"},

    {"key": "findAlreadyDone", "finds": "already_done", "label": "Find what has already been done elsewhere",
     "help": "Referrals already made, tests already booked, follow-up already arranged — so nobody does it twice.", "default": True},
    {"key": "highlightAlreadyDone", "marks": "already_done", "label": "Highlight them on the letter",
     "help": "Marks them as information, not work.",
     "default": True, "colour": "#FFF176", "depends_on": "findAlreadyDone"},

    {"key": "findMedicationActions", "finds": ["medication", "medication_no_action"], "label": "Find the medication in the letter",
     "help": "Every medicine, sorted into ones the practice must act on and ones it need not.", "default": True},
    {"key": "highlightMedicationActions", "marks": "medication", "label": "Highlight medication the practice has to act on",
     "help": "Marks each medicine that needs the practice to do something. Blue, like every medicine — the practice "
             "convention is yellow for what to read, green for actions, blue for medication.",
     "default": True, "colour": "#90CAF9", "depends_on": "findMedicationActions"},
    {"key": "highlightMedicationNoAction", "marks": "medication_no_action", "label": "Highlight medication that needs no action",
     "help": "Marks medicines continued unchanged or managed elsewhere, in a different colour from the ones that are work.",
     "default": True, "colour": "#90CAF9", "depends_on": "findMedicationActions"},
    {"key": "sendToPharmacist", "routes": "pharmacy", "label": "Send them to the pharmacy inbox",
     "help": "Opens the pharmacy inbox on a letter with medication the practice must act on.",
     "default": False, "depends_on": "findMedicationActions"},

    {"key": "suggestCodes", "codes": True, "label": "Suggest SNOMED CT codes",
     "help": "For each diagnosis and test found, the closest terms in the official SNOMED CT list are suggested. "
             "Suggestions only — a person adds a code.", "default": True},
]

BY_KEY = {a["key"]: a for a in AUTOMATIONS}


def defaults():
    return {a["key"]: {"enabled": a["default"], **({"colour": a["colour"]} if "colour" in a else {})} for a in AUTOMATIONS}


def effective(tasks):
    """The practice's settings laid over the defaults, with a dependent off whenever its parent is."""
    merged = defaults()
    for key, value in (tasks or {}).items():
        if key in merged:
            merged[key].update({k: v for k, v in value.items() if k in ("enabled", "colour")})
    for a in AUTOMATIONS:
        parent = a.get("depends_on")
        merged[a["key"]]["active"] = merged[a["key"]]["enabled"] and (not parent or merged[parent]["enabled"])
    return merged


def plan(tasks):
    """The only translation from "which switches are on" to "what happens"."""
    eff = effective(tasks)
    on = lambda a: eff[a["key"]]["active"]  # noqa: E731
    detect, marks, inboxes = [], {}, []
    for a in AUTOMATIONS:
        if not on(a):
            continue
        for kind in [a["finds"]] if isinstance(a.get("finds"), str) else a.get("finds", []):
            detect.append(kind)
        if a.get("marks"):
            marks[a["marks"]] = eff[a["key"]]["colour"]
        if a.get("routes"):
            inboxes.append(a["routes"])
    return {
        "detect": list(dict.fromkeys(detect)),
        "marks": marks,
        "ask_inboxes": [i for i in inboxes if not INBOXES[i].get("from_finding")],
        "finding_inboxes": {INBOXES[i]["from_finding"]: i for i in inboxes if INBOXES[i].get("from_finding")},
        "suggest_codes": eff["suggestCodes"]["active"],
    }


# --- how letters move between inboxes ---------------------------------------------------------------

WORKFLOW = [
    {"key": "confirmNhsOnComplete", "default": False,
     "label": "Ask for the NHS number to be typed back before completing a letter",
     "help": "An extra check that the letter in front of you is this patient's. Slower; useful while staff are new to the system."},
]


def workflow(settings_):
    return {w["key"]: bool((settings_ or {}).get(w["key"], w["default"])) for w in WORKFLOW}
