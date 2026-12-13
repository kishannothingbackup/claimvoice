"""Claim state machine + deterministic normalisation for ClaimVoice.

Design rule (judging): a wrong policy/vehicle number costs double, so IDs are
never trusted from the LLM alone. They are normalised deterministically,
validated against the Indian plate / policy format, and read back character
by character for explicit confirmation before the claim can complete.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any

FIELDS = [
    "policy_number", "vehicle_number", "incident_datetime", "location",
    "damaged_parts", "third_party", "anyone_hurt",
]
FIELD_LABELS = {
    "policy_number": "Policy number",
    "vehicle_number": "Vehicle number",
    "incident_datetime": "Date and time of accident",
    "location": "Location",
    "damaged_parts": "Damaged parts",
    "third_party": "Third party involved",
    "anyone_hurt": "Anyone hurt",
}
FOLLOW_UPS = {
    "policy_number": "What is your policy number? Please say it slowly, character by character.",
    "vehicle_number": "What is your vehicle registration number? For example, K A zero five M X four three two one.",
    "incident_datetime": "When did the accident happen? Please tell me the date and time.",
    "location": "Where did the accident happen? Please tell me the place or nearest landmark.",
    "damaged_parts": "Which parts of your vehicle are damaged?",
    "third_party": "Was another vehicle or person involved? If yes, please tell me their vehicle number if you have it.",
    "anyone_hurt": "Is anyone hurt?",
}
# Ask about safety first (matches the greeting), then IDs, then details.
ASK_ORDER = ["anyone_hurt", "policy_number", "vehicle_number",
             "incident_datetime", "location", "damaged_parts", "third_party"]
FIELD_EXAMPLES = {
    "policy_number": "It usually looks like MX456789 — letters and numbers together.",
    "vehicle_number": "It usually looks like KL 07 AB 1234.",
    "incident_datetime": "For example, 'today around 1:30 pm' or 'yesterday at 9:40 pm'.",
    "location": "For example, 'near Kaloor signal, Kochi'.",
    "damaged_parts": "For example, 'front bumper and headlight'.",
    "third_party": "A simple yes or no is fine.",
    "anyone_hurt": "A simple yes or no is fine.",
}
# Clear explanation of what each field is (used when caller asks "What is ...?")
FIELD_WHAT = {
    "policy_number": "Your policy number is the 6 to 20 character alphanumeric ID on your motor insurance certificate, policy SMS, or insurer app.",
    "vehicle_number": "Your vehicle registration number is the license plate number printed on your vehicle's front and rear plates and RC card.",
    "incident_datetime": "That is the approximate date and time when the accident took place.",
    "location": "That is the road, junction, town, or nearest landmark where the accident happened.",
    "damaged_parts": "Those are the parts of your vehicle that were hit, dented, scratched, or broken.",
    "third_party": "Third party means any other vehicle, pedestrian, or property involved in the accident.",
    "anyone_hurt": "I am checking whether any driver, passenger, or bystander needs medical help.",
}
# Where to find each detail when the caller doesn't remember it.
FIELD_WHERE = {
    "policy_number": ("Your policy number is usually on your policy document, "
                      "in the insurer's email or app, or on the insurance "
                      "card kept in your vehicle."),
    "vehicle_number": ("Your vehicle number is on the number plate itself, "
                       "and also on the RC book or card and your insurance "
                       "document."),
    "incident_datetime": ("You can check the time from a call or photo you "
                          "took around then, or just give me your best guess."),
    "location": ("The nearest junction, signal, shop or landmark is enough — "
                 "it does not have to be exact."),
    "damaged_parts": ("When it is safe, a quick look at the vehicle is "
                      "enough — bumper, headlight, mirror, door, and so on."),
    "third_party": ("I only need to know whether another vehicle or person "
                    "was involved."),
    "anyone_hurt": "Please take a moment to check everyone with you.",
}
FIELD_WHY = {
    "policy_number": ("I need the policy number to link this claim to your "
                      "insurance policy — without it the insurer cannot find "
                      "your cover."),
    "vehicle_number": ("I need the vehicle number to identify the insured "
                       "vehicle on the claim."),
    "incident_datetime": ("The date and time tell the insurer when the "
                          "accident happened, which they check against the "
                          "policy period."),
    "location": ("The location helps the insurer understand where it "
                 "happened and arrange inspection if needed."),
    "damaged_parts": ("Knowing which parts are damaged helps the insurer "
                      "assess the repair before inspection."),
    "third_party": ("If another vehicle or person was involved, the insurer "
                    "needs to know for the other party's claim as well."),
    "anyone_hurt": ("Safety comes first — if anyone is hurt, getting medical "
                    "help matters more than the claim."),
}

# Strict vs homophone spoken digit words: homophones ("for", "to", "too", "won",
# "oh", "now") are only converted in explicit ID-spelling contexts, never in prose.
STRICT_DIGIT_WORDS = {
    "zero": "0", "shunya": "0", "sunya": "0", "poojyam": "0", "sunnam": "0",
    "one": "1", "ek": "1", "onnu": "1", "oru": "1",
    "two": "2", "do": "2", "randu": "2", "rendu": "2",
    "three": "3", "teen": "3", "tin": "3", "moonnu": "3", "moonru": "3",
    "four": "4", "chaar": "4", "char": "4", "naalu": "4", "naangu": "4",
    "five": "5", "paanch": "5", "panch": "5", "paach": "5", "anju": "5", "aindhu": "5",
    "six": "6", "chhe": "6", "chhah": "6", "che": "6", "aaru": "6",
    "seven": "7", "saat": "7", "sat": "7", "ezhu": "7",
    "eight": "8", "aath": "8", "ath": "8", "ettu": "8",
    "nine": "9", "nau": "9", "onpathu": "9", "onbadhu": "9",
    "pathu": "10",
}
HOMOPHONE_DIGIT_WORDS = {
    "oh": "0", "won": "1", "to": "2", "too": "2", "for": "4", "now": "9",
}
DIGIT_WORDS = {
    **STRICT_DIGIT_WORDS,
    **HOMOPHONE_DIGIT_WORDS,
    "double": None,  # handled specially
}
LETTER_WORDS = {
    "ay": "A", "bee": "B", "cee": "C", "see": "C", "dee": "D", "ee": "E", "ef": "F",
    "gee": "G", "jee": "G", "aitch": "H", "eye": "I", "jay": "J", "kay": "K", "el": "L",
    "em": "M", "en": "N", "pee": "P", "cue": "Q", "queue": "Q", "ar": "R", "aar": "R",
    "ess": "S", "es": "S", "tee": "T", "you": "U", "vee": "V", "doubleyou": "W",
    "ex": "X", "why": "Y", "zee": "Z", "zed": "Z",
}
# Ordinary conversational English/Indic words that must never fold into IDs.
NON_ID_PROSE_WORDS = {
    "know", "dont", "don", "remember", "recall", "forgot", "forgotten",
    "available", "unavailable", "have", "has", "had", "not", "with", "me",
    "ariyilla", "enikku", "pata", "nahi", "nahin", "yaad", "maloom", "theriyadhu",
    "theriyala", "gottilla", "teliyadu", "jani", "skip", "later", "sorry",
    "what", "where", "why", "how", "when", "which", "who", "mean", "meaning",
    "enthaanu", "entha", "kya", "hota", "hai", "kaise", "kahan", "please",
    "help", "lost", "missing", "none", "nothing", "weather", "raining",
    "hungry", "battery", "phone", "home", "car", "bike", "because", "really",
}
# Devanagari/Malayalam/Tamil digits that may appear in STT output.
DEVANAGARI_DIGITS = str.maketrans(
    "०१२३४५६७८९"   # Devanagari
    "൦൧൨൩൪൫൬൭൮൯"   # Malayalam
    "௦௧௨௩௪௫௬௭௮௯",  # Tamil
    "0123456789" * 3)

PLATE_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$")
# BH-series plates: 22BH1234AA
BH_PLATE_RE = re.compile(r"^(\d{2})BH(\d{4})([A-Z]{1,2})$")


def _looks_like_prose(text: str) -> bool:
    """True when text is clearly conversational prose rather than an ID."""
    if not text:
        return True
    if (
        DONT_KNOW_RE.search(text)
        or SKIP_RE.search(text)
        or CLARIFICATION_QUESTION_RE.search(text)
        or WHY_RE.search(text)
    ):
        return True
    tokens = re.findall(r"[a-z0-9]+", text.translate(DEVANAGARI_DIGITS).lower())
    if not tokens:
        return True
    # If text contains explicit prose words and no compact mixed alphanumeric token
    # (like "MX456789" or "KL07AB1234"), treat it as prose.
    has_mixed_alnum = any(
        any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok)
        for tok in tokens
    )
    if not has_mixed_alnum and any(tok in NON_ID_PROSE_WORDS for tok in tokens):
        return True
    return False


def spoken_to_alnum(text: str) -> str:
    """Convert a spoken ID ('K A zero five em ex 4321', 'teen chaar') to alnum."""
    if not text:
        return ""
    text = text.translate(DEVANAGARI_DIGITS).lower()
    tokens = re.findall(r"[a-z0-9]+", text)
    # Only allow homophone digit words ("for", "to", "now", "oh", "won") when the
    # utterance is short/ID-like and contains no prose words.
    allow_homophones = not any(tok in NON_ID_PROSE_WORDS for tok in tokens)
    id_context = any(tok in STRICT_DIGIT_WORDS or tok.isdigit() for tok in tokens)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "double" and i + 1 < len(tokens):
            nxt = DIGIT_WORDS.get(tokens[i + 1]) or (
                tokens[i + 1] if tokens[i + 1].isdigit() else None)
            if nxt:
                out.append(nxt * 2)
                i += 2
                continue
        if tok in STRICT_DIGIT_WORDS:
            out.append(STRICT_DIGIT_WORDS[tok])
        elif allow_homophones and tok in HOMOPHONE_DIGIT_WORDS:
            out.append(HOMOPHONE_DIGIT_WORDS[tok])
        elif tok in LETTER_WORDS and (allow_homophones or id_context
                                        or tok not in ("you", "why", "eye")):
            out.append(LETTER_WORDS[tok])
        elif len(tok) == 1:
            out.append(tok.upper())
        elif tok.isdigit():
            out.append(tok)
        elif tok.isalpha() and len(tok) <= 3 and tok not in NON_ID_PROSE_WORDS:
            out.append(tok.upper())  # letter chunk e.g. "ka", "mx", "pol"
        elif re.fullmatch(r"[a-z]{2}\d{1,2}[a-z]{1,3}\d{1,4}", tok):
            out.append(tok.upper())  # already a compact plate
        elif re.fullmatch(r"[a-z0-9]+", tok) and any(c.isdigit() for c in tok):
            out.append(tok.upper())  # mixed chunk e.g. policy segment "mx4321"
        i += 1
    return "".join(out)


def _repair_plate_confusions(compact: str) -> str:
    """Fix O/0 and I/1 confusions by plate position: KAO5MX432I -> KA05MX4321.
    Only applied when it yields a valid plate; read-back still confirms it."""
    if PLATE_RE.match(compact) or BH_PLATE_RE.match(compact):
        return compact
    chars = list(compact)
    for series_len in (1, 2, 3):
        if len(chars) < 4 + series_len + 1:
            continue
        trial = chars[:]
        digit_slots = [2, 3] + list(range(4 + series_len, len(trial)))
        letter_slots = [0, 1] + list(range(4, 4 + series_len))
        for i in digit_slots:
            trial[i] = {"O": "0", "I": "1", "L": "1"}.get(trial[i], trial[i])
        for i in letter_slots:
            trial[i] = {"0": "O", "1": "I"}.get(trial[i], trial[i])
        candidate = "".join(trial)
        if PLATE_RE.match(candidate):
            return candidate
    return compact


def normalize_vehicle_number(raw: str) -> tuple[str | None, bool]:
    """Return (formatted plate 'KA 05 MX 4321', is_valid)."""
    if not raw or _looks_like_prose(str(raw)):
        return None, False
    compact = _repair_plate_confusions(spoken_to_alnum(raw))
    m = PLATE_RE.match(compact)
    if m:
        state, rto, series, num = m.groups()
        return f"{state} {rto.zfill(2)} {series} {num.zfill(4)}", True
    m = BH_PLATE_RE.match(compact)
    if m:
        return f"{m.group(1)} BH {m.group(2)} {m.group(3)}", True
    return (compact or None), False


def normalize_policy_number(raw: str) -> tuple[str | None, bool]:
    if not raw or _looks_like_prose(str(raw)):
        return None, False
    compact = spoken_to_alnum(raw)
    # Reject strings that have no real digit/alnum policy structure
    # (e.g. English words with spaces turned into letters only).
    valid = (
        6 <= len(compact) <= 20
        and any(c.isdigit() for c in compact)
        and bool(re.fullmatch(r"[A-Z0-9]+", compact))
    )
    return (compact or None), valid


def spell_out(value: str) -> str:
    """'KA 05 MX 4321' -> 'K, A, 0, 5, M, X, 4, 3, 2, 1' for TTS read-back."""
    return ", ".join(c for c in value if c.isalnum())


INJURY_PATTERNS = [
    r"\bhurt\b", r"\binjur", r"\bbleed", r"\bblood\b", r"\bambulance\b",
    r"\bhospital\b", r"\bunconscious\b", r"\bfracture\b", r"\bbroken bone\b",
    r"chot", r"ghayal", r"khoon", r"dard", r"behosh",
    r"चोट", r"घायल", r"खून", r"अस्पताल", r"बेहोश",
]
NEGATION = re.compile(r"\b(no|not|nahi|nahin|koi nahi|nobody|none|theek|thik|fine|ok)\b|नहीं|कोई नहीं")


def detect_injury(text: str) -> bool:
    """Conservative: injury mention without a clear negation => treat as hurt.

    Safety-first for judging: a false pause is recoverable, a missed injury
    instruction is not.
    """
    t = text.lower()
    # Interrogative mentions ("is anyone hurt?") are questions, not injuries.
    t = re.sub(r"\b(is|are|was|were) (anyone|anybody|someone|he|she|they) "
               r"(hurt|injured)\b", "", t)
    for pat in INJURY_PATTERNS:
        for m in re.finditer(pat, t):
            window = t[max(0, m.start() - 30):m.end() + 10]
            if not NEGATION.search(window):
                return True
    return False


EMERGENCY_PATTERNS = [
    r"\bfire\b", r"\bsmoke\b", r"\btrapped\b", r"stuck in (the )?car",
    r"fuel (leak|leaking)", r"\bdanger\b", r"call (the )?police",
    r"need (an )?ambulance", r"aag lag", r"धुआं", r"आग",
]


def detect_emergency(text: str) -> bool:
    """Fire/trapped/danger mid-flow: same 112-first pause as injury."""
    t = text.lower()
    return any(re.search(pat, t) for pat in EMERGENCY_PATTERNS)


SENSITIVE_RE = re.compile(
    r"\b(otp|password|passcode|cvv|pin|bank account|card number)\b", re.I)


def redact_sensitive(text: str) -> tuple[str, bool]:
    """Never store spoken OTPs/passwords: redact digit runs near keywords."""
    if not SENSITIVE_RE.search(text or ""):
        return text, False
    redacted = re.sub(r"\d[\d\s-]{2,}\d", "[redacted]", text)
    return redacted, redacted != text or bool(SENSITIVE_RE.search(text))


@dataclass
class ExtractionResult:
    """Validated field extraction bound to a target claim field."""
    target_field: str
    extracted_value: Any
    confidence: str = "high"  # "high" | "medium" | "low"
    requires_confirmation: bool = False
    source: str = "deterministic"  # "deterministic" | "llm" | "correction"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_extraction_results(
    claim: Claim,
    extracted: dict[str, Any],
    notes: list[str],
    active_field: str | None = None,
    llm_fields: dict[str, Any] | None = None,
    is_correction: bool = False,
) -> list[dict[str, Any]]:
    """Produce structured, auditable ExtractionResult entries matching stored claim values."""
    llm_keys = set((llm_fields or {}).keys())
    results: list[dict[str, Any]] = []
    for key, val in (extracted or {}).items():
        if key not in FIELDS or val in (None, "", []):
            continue
        if f"{key}_rejected_format" in notes:
            continue
        stored_val = claim.fields.get(key)
        canonical_val = stored_val if stored_val not in (None, "", []) else val
        src = "correction" if is_correction else ("llm" if key in llm_keys else "deterministic")
        conf = "high" if (key == active_field or key in ("policy_number", "vehicle_number", "anyone_hurt")) else "medium"
        req_conf = key in ("policy_number", "vehicle_number")
        results.append(
            ExtractionResult(
                target_field=key,
                extracted_value=canonical_val,
                confidence=conf,
                requires_confirmation=req_conf,
                source=src,
            ).to_dict()
        )
    return results


@dataclass
class Claim:
    fields: dict = field(default_factory=lambda: {f: None for f in FIELDS})
    confirmed_ids: set = field(default_factory=set)
    paused_for_injury: bool = False
    completed: bool = False
    reference: str | None = None
    transcript_log: list = field(default_factory=list)
    # Fields the caller asked to skip / couldn't remember: revisited at the
    # end, and the claim cannot submit until they are filled.
    skipped: set = field(default_factory=set)
    # Half-spelled ID in progress: {"field": ..., "value": "M"}.
    partial_id: dict | None = None
    partial_datetime: str | None = None
    miss_streak: int = 0
    last_miss_field: str | None = None
    history: list = field(default_factory=list)  # [{user, agent}] last turns
    context: dict = field(default_factory=dict)  # borrowed/expired/human/...
    preferred_language: str | None = None
    slow_mode: bool = False
    cancelled: bool = False
    last_updated_field: str | None = None
    field_history: list = field(default_factory=list)
    provisional: dict = field(default_factory=dict)  # vague location/damage

    def missing(self) -> list[str]:
        return [f for f in ASK_ORDER if self.fields.get(f) in (None, "", [])]

    def askable_missing(self) -> list[str]:
        """Missing fields not skipped — what to ask about next."""
        return [f for f in self.missing() if f not in self.skipped]

    def skipped_missing(self) -> list[str]:
        return [f for f in self.missing() if f in self.skipped]

    def pending_field(self) -> str | None:
        askable = self.askable_missing()
        if askable:
            return askable[0]
        skipped = self.skipped_missing()
        return skipped[0] if skipped else None

    def unconfirmed_ids(self) -> list[str]:
        return [f for f in ("policy_number", "vehicle_number")
                if self.fields.get(f) and f not in self.confirmed_ids]

    def next_prompt(self) -> str:
        if self.cancelled:
            return ("This claim has been cancelled. Say 'start over' "
                    "whenever you would like to begin again.")
        if self.paused_for_injury:
            return ("I have paused your claim. Please call 112 first and make "
                    "sure everyone gets medical help. When you are safe, say "
                    "'continue' and we will finish the claim.")
        askable = self.askable_missing()
        if askable:
            return FOLLOW_UPS[askable[0]]
        skipped = self.skipped_missing()
        if skipped:
            f = skipped[0]
            return (f"Now let's come back to the {FIELD_LABELS[f].lower()} "
                    f"we skipped. {FIELD_WHERE[f]} {FOLLOW_UPS[f]}")
        unconfirmed = self.unconfirmed_ids()
        if unconfirmed:
            f = unconfirmed[0]
            return (f"Please confirm your {FIELD_LABELS[f].lower()}: "
                    f"{spell_out(self.fields[f])}. Say 'correct' if this is "
                    f"right, or say the correct {FIELD_LABELS[f].lower()}.")
        return self.read_back()

    def read_back(self) -> str:
        f = self.fields
        hurt = "yes" if f.get("anyone_hurt") else "no"
        return (
            "Here is your claim. "
            f"Policy number: {spell_out(f['policy_number'] or '')}. "
            f"Vehicle number: {spell_out(f['vehicle_number'] or '')}. "
            f"Accident date and time: {f.get('incident_datetime')}. "
            f"Location: {f.get('location')}. "
            f"Damaged parts: {', '.join(f.get('damaged_parts') or [])}. "
            f"Third party: {f.get('third_party')}. "
            f"Anyone hurt: {hurt}. "
            "Say 'submit' to file this claim, or tell me what to correct."
        )

    @classmethod
    def from_dict(cls, d: dict | None) -> "Claim":
        """Restore from client-held state (serverless: no sticky sessions)."""
        c = cls()
        if not isinstance(d, dict):
            return c
        fields = d.get("fields") or {}
        for f in FIELDS:
            if f in fields:
                val = fields[f]
                if isinstance(val, list):
                    c.fields[f] = [str(x).strip() for x in val if str(x).strip()]
                elif isinstance(val, str):
                    c.fields[f] = val.strip() or None
                else:
                    c.fields[f] = val
        c.confirmed_ids = {x for x in (d.get("confirmed_ids") or [])
                           if x in ("policy_number", "vehicle_number")}
        c.paused_for_injury = bool(d.get("paused_for_injury"))
        c.completed = bool(d.get("completed"))
        c.reference = d.get("reference")
        c.transcript_log = list(d.get("transcript_log") or [])[-50:]
        c.skipped = {x for x in (d.get("skipped") or []) if x in FIELDS}
        partial = d.get("partial_id")
        c.partial_id = partial if isinstance(partial, dict) \
            and partial.get("field") in ("policy_number", "vehicle_number") \
            and partial.get("value") else None
        c.partial_datetime = d.get("partial_datetime") or None
        try:
            c.miss_streak = int(d.get("miss_streak") or 0)
        except (TypeError, ValueError):
            c.miss_streak = 0
        c.last_miss_field = d.get("last_miss_field") or None
        c.history = [h for h in (d.get("history") or [])
                     if isinstance(h, dict)][-12:]
        c.context = d.get("context") if isinstance(d.get("context"), dict) else {}
        c.preferred_language = d.get("preferred_language") or None
        c.slow_mode = bool(d.get("slow_mode"))
        c.cancelled = bool(d.get("cancelled"))
        c.last_updated_field = d.get("last_updated_field") or None
        c.field_history = [x for x in (d.get("field_history") or [])
                           if x in FIELDS][-20:]
        c.provisional = d.get("provisional") \
            if isinstance(d.get("provisional"), dict) else {}
        return c

    def to_dict(self) -> dict:
        d = asdict(self)
        d["confirmed_ids"] = sorted(self.confirmed_ids)
        d["skipped"] = sorted(self.skipped)
        d["missing"] = self.missing()
        d["unconfirmed_ids"] = self.unconfirmed_ids()
        return d


AFFIRM = re.compile(r"\b(correct|yes|haan|ha|right|sahi|theek hai|ok|okay|submit|file|confirm)\b|हाँ|सही|ठीक")
CORRECTION_HINT = re.compile(r"\b(nahi|nahin|not|wrong|galat|correction|change)\b|नहीं|गलत")
POLICY_MENTION = re.compile(r"\bpolicy\b", re.I)
VEHICLE_MENTION = re.compile(
    r"\b(vehicle|car|bike|scooter|gaadi|vandi|registration|reg\.?\s*no|number plate|plate)\b",
    re.I,
)
# Words that may surround a bare ID answer without being part of the ID.
ID_FILLER = {
    "my", "the", "is", "hai", "policy", "vehicle", "registration", "number",
    "no", "plate", "mera", "meri", "yeh", "ye", "it", "its", "this", "that",
}


def bare_id_candidate(raw_text: str) -> str | None:
    """ID from a bare answer ('MX456789', 'em ex four five...'), else None.

    Only fires when every token is ID-like or known filler, and never on
    conversational prose ('I don't know', 'not available', 'ariyilla').
    """
    if not raw_text or _looks_like_prose(raw_text):
        return None
    tokens = re.findall(r"[a-z0-9]+", raw_text.translate(DEVANAGARI_DIGITS).lower())
    core = [t for t in tokens if t not in ID_FILLER]
    if not core:
        return None
    for tok in core:
        if tok in NON_ID_PROSE_WORDS:
            return None
        if tok in STRICT_DIGIT_WORDS or tok in LETTER_WORDS or len(tok) == 1 \
                or tok.isdigit() or any(c.isdigit() for c in tok) \
                or (tok.isalpha() and len(tok) <= 3):
            continue
        return None
    candidate = spoken_to_alnum(" ".join(core))
    if not (6 <= len(candidate) <= 20 and any(c.isdigit() for c in candidate)):
        return None
    return candidate


def _is_field_targeted_for_correction(
    key: str,
    old_val,
    new_val,
    raw_text: str,
    pending_field: str | None,
    extracted_count: int,
) -> bool:
    low = (raw_text or "").lower()
    if pending_field == key:
        return True
    field_cues = {
        "policy_number": r"\b(policy|pol)\b",
        "vehicle_number": r"\b(vehicle|car|bike|scooter|plate|registration|reg)\b",
        "incident_datetime": r"\b(date|time|when|yesterday|today|morning|evening|afternoon|night)\b",
        "location": r"\b(location|place|road|signal|junction|where|street|highway)\b",
        "damaged_parts": r"\b(damage|damaged|part|parts|bumper|headlight|mirror|door|bonnet|mudguard|tyre|wheel|dent|scratch)\b",
        "third_party": r"\b(third\s*party|other\s*(vehicle|car|person|bike)|another)\b",
        "anyone_hurt": r"\b(hurt|injur|injured|safe)\b",
    }
    if key in field_cues and re.search(field_cues[key], low):
        return True
    # Short single-field corrections like "nahi, MX nahi, MK" where old value shares tokens/prefix.
    if extracted_count == 1 and key in ("policy_number", "vehicle_number"):
        return True
    if old_val:
        old_tokens = re.findall(r"[A-Za-z0-9]{2,}", str(old_val).upper())
        if any(tok in raw_text.upper() for tok in old_tokens):
            return True
    return False


def apply_extraction(claim: Claim, extracted: dict, raw_text: str,
                     pending_field: str | None = None,
                     is_correction: bool = False,
                     strict_target_only: bool = False) -> list[str]:
    """Merge LLM/regex-extracted fields into claim. Returns notes for UI."""
    notes = []
    extracted = dict(extracted or {})
    if pending_field is None:
        pending_field = claim.pending_field()
    # Injury/emergency: deterministic check on raw words beats the LLM.
    if detect_injury(raw_text) or detect_emergency(raw_text):
        if detect_injury(raw_text):
            claim.fields["anyone_hurt"] = True
            notes.append("injury_detected")
        else:
            notes.append("emergency_detected")
        claim.paused_for_injury = True
        return notes
    if claim.paused_for_injury:
        if re.search(r"\b(continue|resume|aage|safe|theek|ok)\b|ठीक|सुरक्षित", raw_text.lower()):
            claim.paused_for_injury = False
            notes.append("resumed")
        else:
            return notes

    is_corr = bool(is_correction or CORRECTION_HINT.search(raw_text.lower()))
    own_id_explicit = bool(
        is_corr and (
            POLICY_MENTION.search(raw_text)
            or re.search(r"\bmy\s+(?:own\s+)?(?:vehicle|car|bike|policy)\b", raw_text, re.I)
        )
    )

    if strict_target_only and pending_field in FIELDS:
        # When caller explicitly targeted a field (e.g., clicked a field chip on
        # Review/Follow-up), reject unrelated fields unless clearly compatible.
        allowed = {pending_field}
        if pending_field in ("policy_number", "vehicle_number"):
            allowed.update(("policy_number", "vehicle_number"))
        extracted = {k: v for k, v in extracted.items() if k in allowed}

    # --- Active-field routing for third_party: never overwrite caller's own
    #     vehicle_number or policy_number when answering third-party question.
    if pending_field == "third_party" and not own_id_explicit:
        for id_key in ("vehicle_number", "policy_number"):
            if extracted.get(id_key):
                cand_fmt, cand_ok = normalize_vehicle_number(str(extracted[id_key]))
                extracted.pop(id_key)
                if cand_ok:
                    existing_tp = str(extracted.get("third_party") or "").strip()
                    if not existing_tp or existing_tp.lower() in ("yes", "no"):
                        extracted["third_party"] = f"Yes, other vehicle {cand_fmt}"
                    elif cand_fmt not in existing_tp:
                        extracted["third_party"] = f"{existing_tp} ({cand_fmt})"

    # --- ID disambiguation: active question strictly governs ambiguous IDs.
    if pending_field != "third_party" or own_id_explicit:
        veh_raw, pol_raw = extracted.get("vehicle_number"), extracted.get("policy_number")
        if veh_raw and not pol_raw:
            _, veh_valid = normalize_vehicle_number(str(veh_raw))
            _, pol_valid = normalize_policy_number(str(veh_raw))
            if pending_field == "policy_number" and not VEHICLE_MENTION.search(raw_text) \
                    and pol_valid and (not claim.fields["policy_number"] or is_corr):
                extracted["policy_number"] = extracted.pop("vehicle_number")
                notes.append("id_reclassified_to_policy")
            elif not claim.fields["policy_number"] and not VEHICLE_MENTION.search(raw_text) \
                    and not CORRECTION_HINT.search(raw_text.lower()) \
                    and pol_valid and not veh_valid:
                extracted["policy_number"] = extracted.pop("vehicle_number")
                notes.append("id_reclassified_to_policy")
        elif pol_raw and not veh_raw:
            _, veh_valid = normalize_vehicle_number(str(pol_raw))
            if pending_field == "vehicle_number" and not POLICY_MENTION.search(raw_text):
                # Do NOT assign an unlabelled reply to policy_number when asking vehicle_number.
                reclassified = extracted.pop("policy_number")
                if veh_valid:
                    extracted["vehicle_number"] = reclassified
                    notes.append("id_reclassified_to_vehicle")
                else:
                    notes.append("vehicle_number_rejected_format")
        if pending_field in ("policy_number", "vehicle_number") \
                and not extracted.get("policy_number") \
                and not extracted.get("vehicle_number") \
                and (not claim.fields[pending_field] or is_corr):
            candidate = bare_id_candidate(raw_text)
            if candidate:
                if pending_field == "policy_number" \
                        and normalize_policy_number(candidate)[1]:
                    extracted["policy_number"] = candidate
                elif pending_field == "vehicle_number" \
                        and normalize_vehicle_number(candidate)[1]:
                    extracted["vehicle_number"] = candidate

    extracted_count = len([k for k, v in extracted.items()
                           if k in FIELDS and v not in (None, "", [])])

    for key, value in extracted.items():
        if key not in FIELDS or value in (None, "", []):
            continue
        existing = claim.fields.get(key)
        already_filled = existing not in (None, "", [])
        if already_filled:
            if not (is_corr and _is_field_targeted_for_correction(
                key, existing, value, raw_text, pending_field, extracted_count
            )):
                continue

        if key == "vehicle_number":
            formatted, valid = normalize_vehicle_number(str(value))
            if not valid:
                notes.append("vehicle_number_rejected_format")
            elif formatted != claim.fields[key]:
                claim.fields[key] = formatted
                claim.confirmed_ids.discard(key)
                notes.append("vehicle_number_updated")
        elif key == "policy_number":
            formatted, valid = normalize_policy_number(str(value))
            if not valid:
                notes.append("policy_number_rejected_format")
            elif formatted != claim.fields[key]:
                claim.fields[key] = formatted
                claim.confirmed_ids.discard(key)
                notes.append("policy_number_updated")
        elif key == "anyone_hurt":
            claim.fields[key] = bool(value)
            if value:
                claim.paused_for_injury = True
                notes.append("injury_detected")
        elif key == "damaged_parts":
            parts = value if isinstance(value, list) else [value]
            cleaned = [str(p).strip() for p in parts if str(p).strip()]
            if cleaned:
                if already_filled and is_corr:
                    claim.fields[key] = list(dict.fromkeys(cleaned))
                else:
                    merged = list(dict.fromkeys((claim.fields[key] or []) + cleaned))
                    claim.fields[key] = merged
        elif key == "third_party" and isinstance(value, bool):
            claim.fields[key] = "Yes" if value else "No"
        else:
            sval = str(value).strip()
            if sval:
                claim.fields[key] = sval

    for f in FIELDS:
        if claim.fields.get(f) not in (None, "", []):
            claim.skipped.discard(f)

    # Confirmation of an ID that was just read back.
    unconfirmed = claim.unconfirmed_ids()
    if (unconfirmed and not claim.missing()
            and AFFIRM.search(raw_text.lower())
            and not CORRECTION_HINT.search(raw_text.lower())
            and not any(n.endswith("_updated") for n in notes)):
        claim.confirmed_ids.add(unconfirmed[0])
        notes.append(f"{unconfirmed[0]}_confirmed")
    return notes


# --- Acknowledgement: say what was understood before the next question ------
ACK_ORDER = ["anyone_hurt", "policy_number", "vehicle_number",
             "incident_datetime", "location", "damaged_parts", "third_party"]


def _ack_item(field_name: str, value) -> str:
    """One understood item, phrased for speech: 'policy number MX456789'."""
    if field_name == "anyone_hurt":
        return "someone is hurt" if value else "no one is hurt"
    if field_name == "third_party":
        if value == "No":
            return "no third party was involved"
        if value == "Yes":
            return "a third party was involved"
        return f"third party: {value}"
    if field_name == "damaged_parts":
        return f"damaged parts: {', '.join(value or [])}"
    if field_name in ("policy_number", "vehicle_number"):
        return f"{FIELD_LABELS[field_name].lower()} {value}"
    return f"{FIELD_LABELS[field_name].lower()}: {value}"


def _miss_message(pending_field: str | None, miss_streak: int) -> str:
    """A re-ask that never repeats verbatim: example first, then where to
    find it, then the skip/type escape hatch."""
    example = FIELD_EXAMPLES.get(pending_field or "", "")
    if miss_streak <= 0:
        return f"Sorry, I didn't catch that. {example}".strip()
    if miss_streak == 1:
        where = FIELD_WHERE.get(pending_field or "", "")
        skip = ("" if pending_field == "anyone_hurt" else
                " Or say 'I don't remember' and we will skip it for now "
                "and come back to it later.")
        return f"No problem, let's try that once more. {where}{skip}".strip()
    if pending_field == "anyone_hurt":
        return ("That's alright. I just need a yes or no — is anyone hurt? "
                "If someone is, please call 112 first.")
    return ("That's alright — you can type it below instead, or say 'skip' "
            "and we will come back to it before submitting.")


def acknowledgement(before: dict, claim: Claim, notes: list[str],
                    extracted: dict | None = None,
                    pending_field: str | None = None,
                    miss_streak: int = 0) -> str:
    """What the assistant understood this turn, said before the next question."""
    if claim.paused_for_injury and (
            "injury_detected" in notes or "emergency_detected" in notes):
        return ""
    new_items, updated_items = [], []
    for f in ACK_ORDER:
        old, new = before.get(f), claim.fields.get(f)
        if new in (None, "", []) or new == old:
            continue
        if f == "damaged_parts" and old:
            added = [p for p in new if p not in old]
            if added:
                updated_items.append(f"damaged parts added: {', '.join(added)}")
        elif old in (None, "", []):
            new_items.append(_ack_item(f, new))
        elif f == "anyone_hurt":
            updated_items.append(_ack_item(f, new))
        elif f == "third_party" and new in ("Yes", "No"):
            updated_items.append(_ack_item(f, new))
        else:
            updated_items.append(
                f"{FIELD_LABELS[f].lower()} changed to "
                f"{', '.join(new) if isinstance(new, list) else new}")
    if not new_items and not updated_items and extracted:
        for f in ACK_ORDER:
            if f in extracted and claim.fields.get(f) not in (None, "", []):
                new_items.append(_ack_item(f, claim.fields[f]))
    sentences = []
    if "resumed" in notes:
        sentences.append("Glad you are safe.")
    if new_items == ["no one is hurt"] and not updated_items:
        sentences.append("Understood, no one is hurt.")
    elif new_items:
        sentences.append(f"Got it — {'; '.join(new_items)}.")
    if updated_items:
        sentences.append(f"Updated — {'; '.join(updated_items)}.")
    for f in ("policy_number", "vehicle_number"):
        if f"{f}_confirmed" in notes:
            sentences.append(f"Thank you — {FIELD_LABELS[f].lower()} confirmed.")
    if "vehicle_number_rejected_format" in notes and not new_items:
        sentences.append("Sorry, that does not look like a valid vehicle "
                         "registration number. " + FIELD_EXAMPLES["vehicle_number"])
    if "policy_number_rejected_format" in notes and not new_items:
        sentences.append("Sorry, that does not look like a valid policy "
                         "number. " + FIELD_EXAMPLES["policy_number"])
    if not sentences:
        sentences.append(_miss_message(pending_field, miss_streak))
    return " ".join(sentences)


# --- Conversational intent: handled before any extraction -------------------
DONT_KNOW_RE = re.compile(
    r"(don'?t|do not|dont|cannot|can'?t|cant|haven'?t|have not|havent)\s+"
    r"(know|remember|recall|have|got|find)"
    r"|\bnot\s+(available|sure|with me|handy)\b|\bunavailable\b"
    r"|\bno\s+idea\b|\bforgot\b|\bforgotten\b|\blost\s+(it|the|my)\b"
    r"|yaad\s+nahi|pata\s+nahi|nahi\s+pata|maloom\s+nahi|nahi\s+hai|"
    r"mere\s+paas\s+nahi|bhool\s+gaya|bhool\s+gayi|याद नहीं|पता नहीं|नहीं है"
    r"|ormayilla|ariyilla|ariyathilla|kayyil\s+illa|kittiyilla|അറിയില്ല|കൈയ്യിലില്ല"
    r"|theriyadhu|theriyala|gottilla|teliyadu|jani\s+na|माहित नाही",
    re.I,
)
SKIP_RE = re.compile(
    r"^\s*(please\s+)?(skip|later|next question|next|baad mein|baad me|"
    r"chhodo|chod do|leave it|move on)\b"
    r"|\bskip\s+(it|this|for now|policy|vehicle|that)\b|\bcome back\s+(to it\s+)?later\b",
    re.I,
)
CLARIFICATION_QUESTION_RE = re.compile(
    r"\bwhat\s+(is|are|does)\s+(a\s+|an\s+|the\s+|my\s+)?(policy|vehicle|"
    r"registration|third[\s-]?party|damaged|location|claim|rc|number)"
    r"|\b(meaning|mean)\s+of\b|\bwhat\s+does\s+.{1,25}\s+mean\b"
    r"|\bwhere\s+(can|do|should|will)\s+i\s+(find|get|see|check|look)\b"
    r"|\bwhere\s+is\s+(my|the)\s+(policy|vehicle|registration)"
    r"|\bhow\s+(do|can)\s+i\s+(find|get|check)\b"
    r"|\b(enthaanu|entha|ennanu|kya\s+hota\s+hai|kya\s+hai|kahan\s+milega)\b"
    r"|എന്താണ്|कहाँ मिलेगा|क्या होता है",
    re.I,
)
WHY_RE = re.compile(
    r"\bwhy\b.*\b(need|needed|asking|ask|required|want)\b|\bwhy\?\s*$"
    r"|kyun chahiye|iski kya zarurat|क्यों चाहिए",
    re.I,
)
REPEAT_RE = re.compile(
    r"\b(repeat|say (it )?again|come again|pardon|phir se|dobara|"
    r"didn'?t understand|do not understand|samajh nahi|"
    r"what did you (say|ask))\b|समझ नहीं",
    re.I,
)
HELP_RE = re.compile(
    r"^\s*(help|madad)\b|\bhelp me\b|\bwhat (do i|should i) (do|say)\b"
    r"|\bhow does this work\b|\bwhat are my options\b",
    re.I,
)
GREETING_WORDS = {
    "hi", "hello", "hey", "namaste", "namaskar", "good", "morning",
    "afternoon", "evening", "thank", "thanks", "you", "how", "are",
    "there", "sir", "madam", "ji", "fine", "i", "am", "ok", "okay",
}
INTENT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("start_over", re.compile(
        r"\b(start over|start again|restart|reset|new claim|"
        r"from (the )?beginning|shuru se)\b", re.I)),
    ("cancel", re.compile(
        r"^\s*cancel(\s+(the\s+|this\s+)?(claim|this|it))?\s*$"
        r"|\bcancel (my|the) claim\b|\bstop (the )?claim\b", re.I)),
    ("go_back", re.compile(
        r"\b(go back|previous question|last question|back one|"
        r"change (my )?previous answer)\b", re.I)),
    ("wrong", re.compile(
        r"^\s*(that'?s|thats|it'?s|this is)\s+(wrong|incorrect|not right)\b"
        r"|^\s*(wrong|incorrect|galat hai|not correct)\s*$", re.I)),
    ("duplicate", re.compile(
        r"\b(already (filed|claimed|submitted|registered)|duplicate claim|"
        r"second claim|filed (it )?already)\b", re.I)),
    ("uninsured", re.compile(
        r"\b(no policy|no insurance|not insured|uninsured|"
        r"policy (nahi|illa)|insurance illa|insurance nahi)\b", re.I)),
    ("expired", re.compile(
        r"\b(policy (is )?expired|expired policy|policy lapse|lapsed)\b", re.I)),
    ("borrowed", re.compile(
        r"\b(not my (car|vehicle|bike)|borrowed|rented|rental|"
        r"friend'?s (car|vehicle|bike)|brother'?s (car|bike)|"
        r"someone else'?s (car|vehicle))\b", re.I)),
    ("document", re.compile(
        r"\b(in (the|my) (document|photo|screenshot|rc book|papers)|"
        r"i have (a|the) (photo|document|screenshot)|"
        r"photo (mein|il) (hai|undu)|document il undu)\b", re.I)),
    ("amount", re.compile(
        r"\b(how much|amount|compensation|will (i|we) get|"
        r"claim (approve|approved|approval)|will it be approved|"
        r"whose fault|who is at fault|guarantee|promise)\b", re.I)),
    ("human", re.compile(
        r"\b(human|real person|agent|customer care|call me|"
        r"talk to someone|speak to someone|representative)\b", re.I)),
    ("privacy", re.compile(
        r"\b(privacy|personal data|is this safe|data safe|"
        r"why.*(personal|my) (data|details|information)|"
        r"share my (data|details|number))\b", re.I)),
    ("angry", re.compile(
        r"\b(stupid|useless|waste of time|frustrated|frustrating|angry|"
        r"annoying|fed up|ridiculous|bakwas|already told you)\b", re.I)),
    ("slower", re.compile(
        r"\b(slow down|speak slowly|too fast|slowly please|"
        r"dheere bolo|pathukke)\b", re.I)),
    ("language", re.compile(
        r"\b(speak|talk|bolo|parayu|pesu).{0,20}"
        r"\b(malayalam|hindi|tamil|kannada|telugu|bengali|marathi|"
        r"gujarati|punjabi|english)\b"
        r"|\b(malayalam|hindi|tamil) (mein|il|la) (bolo|parayu|pesu)\b", re.I)),
    ("identity", re.compile(
        r"\b(who are you|are you (a )?(robot|ai|human|bot)|your name|"
        r"what are you)\b", re.I)),
    ("joke", re.compile(
        r"\b(tell (me )?a joke|joke|funny|make me laugh)\b", re.I)),
    ("confusion", re.compile(
        r"^\s*(what|huh|eh|pardon)\s*\??\s*$"
        r"|\b(i'?m confused|confusing|didn'?t get (it|that))\b", re.I)),
    ("ambiguous", re.compile(
        r"^\s*(maybe|probably|possibly|i think so|i guess|"
        r"not certain|hmm+|umm+)\s*\.?\s*$", re.I)),
]
LANGUAGE_NAMES = ["malayalam", "hindi", "tamil", "kannada", "telugu",
                  "bengali", "marathi", "gujarati", "punjabi", "english"]
LANGUAGE_PHRASES = {
    "malayalam": "Sheri, Malayalam-il samsaarikkaam.",
    "hindi": "Theek hai, Hindi mein baat karte hain.",
    "tamil": "Sari, Tamil-il pesalaam.",
    "kannada": "Sari, Kannada-dalli maatadona.",
    "telugu": "Sare, Telugu-lo matladukundaam.",
}
SIMPLE_PROMPTS = {
    "anyone_hurt": "Is anyone injured? Please say yes or no.",
    "policy_number": "Please say your policy number, like MX456789.",
    "vehicle_number": "Please say your vehicle number, like KL 07 AB 1234.",
    "incident_datetime": "When did it happen? For example, today at 1:30 pm.",
    "location": "Where did it happen? A nearby landmark is enough.",
    "damaged_parts": "What is damaged? For example, bumper or headlight.",
    "third_party": "Was another vehicle involved? Please say yes or no.",
}

SKIP_TRANSLATIONS = {
    "ml": lambda label: (
        f"Kozhappamilla, {label} ippol skip cheyyaam, pinneedaam. "
    ),
    "hi": lambda label: (
        f"Koi baat nahi, abhi {label} skip karte hain aur baad mein dekhenge. "
    ),
    "ta": lambda label: (
        f"Paravaillai, {label} ippo skip pannalaam, appuram paarkkalaam. "
    ),
    "kn": lambda label: (
        f"Parvagilla, {label} eega skip maadona, aamele nodona. "
    ),
    "te": lambda label: (
        f"Parvaledu, {label} ippudu skip cheddam, tarvata chuddam. "
    ),
}

QUESTION_TRANSLATIONS = {
    "ml": lambda f: (
        f"{FIELD_WHAT.get(f, '')} {FIELD_WHERE.get(f, '')} "
        "Ippol kayyil undo, atho skip cheyyano?"
    ).strip(),
    "hi": lambda f: (
        f"{FIELD_WHAT.get(f, '')} {FIELD_WHERE.get(f, '')} "
        "Kya yeh abhi aapke paas hai, ya abhi skip karein?"
    ).strip(),
}


def resolve_lang_bucket(language: str | None, preferred: str | None = None) -> str:
    """Map language code ('ml-IN', 'hi-IN') or preferred name to short bucket."""
    raw = (language or "").lower()
    pref = (preferred or "").lower()
    for code, bucket in (
        ("ml", "ml"), ("malayalam", "ml"),
        ("hi", "hi"), ("hindi", "hi"),
        ("ta", "ta"), ("tamil", "ta"),
        ("kn", "kn"), ("kannada", "kn"),
        ("te", "te"), ("telugu", "te"),
    ):
        if raw.startswith(code) or pref == code:
            return bucket
    return "en"


def detect_intent(text: str) -> str | None:
    """Conversational intent, checked before extraction."""
    t = (text or "").strip().lower()
    if not t:
        return "silence"
    for name, pattern in INTENT_PATTERNS:
        if pattern.search(t):
            return name
    if CLARIFICATION_QUESTION_RE.search(t):
        return "question"
    if DONT_KNOW_RE.search(t):
        return "dont_know"
    if SKIP_RE.search(t):
        return "skip"
    if WHY_RE.search(t):
        return "why"
    if REPEAT_RE.search(t):
        return "repeat"
    if HELP_RE.search(t):
        return "help"
    tokens = re.findall(r"[a-z]+", t)
    if tokens and len(tokens) <= 5 and all(w in GREETING_WORDS for w in tokens):
        return "greeting"
    return None


def handle_intent(
    claim: Claim,
    intent: str,
    pending_field: str | None,
    language: str | None = None,
) -> tuple[str, list[str]]:
    """Answer an intent and return (agent_text, notes). Never dead-ends and
    never promises approval, amount or fault."""
    notes = [f"intent_{intent}"]
    label = FIELD_LABELS[pending_field].lower() if pending_field else "that"
    nxt = claim.next_prompt()
    lang_bucket = resolve_lang_bucket(language, claim.preferred_language)

    if intent == "silence":
        claim.miss_streak += 1
        if claim.miss_streak <= 1:
            return ("I didn't hear anything. Please hold the mic button, "
                    f"speak, then release — or type below. {nxt}"), notes
        return ("Still nothing coming through. You can type your answer "
                f"below instead. {nxt}"), notes
    if intent == "start_over":
        history = claim.history
        fresh = Claim()
        claim.__dict__.update(fresh.__dict__)
        claim.history = history
        return ("No problem, let's start fresh. Hello, I will help you file "
                "your motor insurance claim. First, is anyone hurt?"), notes
    if intent == "cancel":
        claim.cancelled = True
        return ("Okay, I have cancelled this claim and nothing will be "
                "submitted. Say 'start over' anytime if you would like to "
                "begin again."), notes
    if intent == "go_back":
        target = None
        while claim.field_history:
            cand = claim.field_history.pop()
            if claim.fields.get(cand) not in (None, "", []):
                target = cand
                break
        if target is None:
            return f"We are at the first question. {nxt}", notes
        claim.fields[target] = None
        claim.confirmed_ids.discard(target)
        claim.skipped.discard(target)
        claim.last_updated_field = None
        return (f"Sure, let's redo the {FIELD_LABELS[target].lower()}. "
                f"{FOLLOW_UPS[target]}"), notes + [f"go_back_{target}"]
    if intent == "wrong":
        unconfirmed = claim.unconfirmed_ids()
        if unconfirmed and not claim.missing():
            f = unconfirmed[0]
            return (f"Thank you for catching that. Please say the correct "
                    f"{FIELD_LABELS[f].lower()}, slowly, character by "
                    f"character."), notes
        if claim.last_updated_field and claim.fields.get(
                claim.last_updated_field) not in (None, "", []):
            f = claim.last_updated_field
            claim.fields[f] = None
            claim.confirmed_ids.discard(f)
            claim.last_updated_field = None
            return (f"Sorry about that. Let's fix the "
                    f"{FIELD_LABELS[f].lower()}. {FOLLOW_UPS[f]}"), notes
        return ("Sorry about that. Which detail is wrong — policy number, "
                "vehicle number, date, location, damage, or third party? "
                "Tell me the correct one and I will update it."), notes
    if intent == "duplicate":
        claim.context["duplicate_claim"] = True
        return ("Thank you for telling me. If this is the same accident you "
                "already filed, please do not submit a second claim — the "
                "insurer will use your first reference number. If this is a "
                f"different accident, we can continue. {nxt}"), notes
    if intent == "uninsured":
        claim.context["uninsured"] = True
        if pending_field == "policy_number":
            claim.skipped.add("policy_number")
            return ("I understand. Without an active policy, a motor "
                    "insurance claim usually cannot be filed, and I cannot "
                    "promise otherwise. Let me still record the accident "
                    "details, and please also consider informing the police "
                    f"and the other party. {claim.next_prompt()}"), notes
        return ("I understand — I have noted there may be no active policy. "
                "I cannot promise a claim can be filed without one, but let "
                f"me record the details. {nxt}"), notes
    if intent == "expired":
        claim.context["policy_expired"] = True
        return ("Thank you for telling me. I have noted the policy may be "
                "expired — the insurer will verify the policy period, and I "
                f"cannot promise the outcome. Let's record the details. {nxt}"), notes
    if intent == "borrowed":
        claim.context["vehicle_borrowed"] = True
        return ("That's fine — the claim is normally made under the "
                "vehicle's own policy, so I will need that policy number "
                f"and the vehicle number. {nxt}"), notes
    if intent == "document":
        return ("I can't read a photo or document here, but you can read "
                f"the number out to me, or type it below. "
                f"{FIELD_WHERE.get(pending_field or '', '')} {nxt}").strip(), notes
    if intent == "amount":
        return ("I understand wanting to know. I cannot promise approval, "
                "the amount, or who was at fault — the insurer decides that "
                "after inspection and checking the policy. What I can do is "
                f"record everything accurately. {nxt}"), notes
    if intent == "human":
        claim.context["human_requested"] = True
        return ("I understand. I am an automated assistant and cannot "
                "transfer you to a person from here, but I have noted that "
                "you would like a human to follow up. If we finish recording "
                "the details now, the insurer's team will have everything "
                f"they need. {nxt}"), notes
    if intent == "privacy":
        return ("That's a fair concern. I only ask for the details needed "
                "for this claim, and you should never share an OTP, "
                "password, PIN or bank details with me or anyone. This demo "
                f"uses synthetic data only. {nxt}"), notes
    if intent == "angry":
        return ("I'm sorry this is frustrating — an accident is stressful "
                "enough. We can take it one small step at a time, skip "
                f"anything you don't remember, or you can type instead. {nxt}"), notes
    if intent == "slower":
        claim.slow_mode = True
        simple = SIMPLE_PROMPTS.get(pending_field or "", nxt)
        return f"Of course. Slowly, then. {simple}", notes
    if intent == "language":
        lang = next((name for name in LANGUAGE_NAMES
                     if name in (claim.transcript_log[-1].lower()
                                 if claim.transcript_log else "")), None)
        claim.preferred_language = lang
        phrase = LANGUAGE_PHRASES.get(lang or "", "Of course.")
        return (f"{phrase} Please also choose "
                f"{(lang or 'your language').title()} in the language "
                f"selector above so my voice matches. {nxt}"), notes
    if intent == "identity":
        return ("I'm ClaimVoice, an automated assistant that records motor "
                f"insurance claim details by voice. {nxt}"), notes
    if intent == "joke":
        return ("Ha — I'll leave the comedy to you; my jokes are not "
                f"insured. Back to your claim: {nxt}"), notes
    if intent == "confusion":
        simple = SIMPLE_PROMPTS.get(pending_field or "", nxt)
        return f"No problem, let me say it simply. {simple}", notes
    if intent == "ambiguous":
        if pending_field == "anyone_hurt":
            return ("Please take a moment to check — if anyone might be "
                    "hurt, call 112 first. Is anyone hurt, yes or no?"), notes
        if pending_field == "third_party":
            claim.fields["third_party"] = "Not sure"
            claim.field_history.append("third_party")
            return ("That's alright, I have noted 'not sure' for the third "
                    f"party — the insurer can check. {claim.next_prompt()}"), notes
        return (f"No rush. {SIMPLE_PROMPTS.get(pending_field or '', nxt)} "
                "Or say 'I don't remember' and we will skip it for now."), notes
    if intent == "question":
        f_key = pending_field or "policy_number"
        if lang_bucket in QUESTION_TRANSLATIONS:
            ans = QUESTION_TRANSLATIONS[lang_bucket](f_key)
        else:
            what = FIELD_WHAT.get(f_key, "")
            where = FIELD_WHERE.get(f_key, "")
            ans = (
                f"{what} {where} Do you have it handy, or should we skip it for now?"
            ).strip()
        return f"{ans} {nxt}", notes
    if intent in ("dont_know", "skip"):
        if pending_field == "anyone_hurt":
            return ("That's okay — please take a moment to check if anyone "
                    "is hurt. If someone is, call 112 first. "
                    "Is anyone hurt, yes or no?"), notes
        if pending_field is None:
            return ("No problem. " + claim.next_prompt()), notes
        revisit_stage = pending_field in claim.skipped \
            and not claim.askable_missing()
        if revisit_stage:
            lead = ("No problem, take your time." if intent == "dont_know"
                    else "I understand.")
            return (f"{lead} We still need the {label} before the claim "
                    f"can be submitted. {FIELD_WHERE[pending_field]} "
                    f"You can type it below when you find it. "
                    f"{FOLLOW_UPS[pending_field]}"), notes + ["revisit_pending"]
        claim.skipped.add(pending_field)
        if claim.partial_id and claim.partial_id.get("field") == pending_field:
            claim.partial_id = None
        claim.miss_streak = 0
        notes.append(f"{pending_field}_skipped")
        if lang_bucket in SKIP_TRANSLATIONS:
            lead = SKIP_TRANSLATIONS[lang_bucket](label)
        elif intent == "dont_know":
            lead = (f"No problem at all. {FIELD_WHERE[pending_field]} "
                    f"I'll skip the {label} for now and we'll come back "
                    f"to it before submitting.")
        else:
            lead = (f"Sure, we'll skip the {label} for now and come back "
                    f"to it before submitting.")
        return f"{lead.strip()} {claim.next_prompt()}", notes
    if intent == "why":
        why = FIELD_WHY.get(pending_field or "",
                            "Each detail helps the insurer process your claim.")
        return f"{why} {claim.next_prompt()}", notes
    if intent == "repeat":
        simple = SIMPLE_PROMPTS.get(pending_field or "") if claim.slow_mode else None
        return f"Of course. {simple or claim.next_prompt()}", notes
    if intent == "help":
        return ("I will ask you a few questions about the accident, one at "
                "a time — just answer in your own words, in any language. "
                "If you don't remember something, say so and we will skip "
                "it and come back later. You can also type below instead "
                f"of speaking. {claim.next_prompt()}"), notes
    # greeting / smalltalk
    return f"Hello! I hope you are safe. {claim.next_prompt()}", notes


def partial_id_candidate(text: str, pending_field: str | None) -> str | None:
    """Half-spelled ID fragment ('m', 'em ex') for the pending ID field."""
    if pending_field not in ("policy_number", "vehicle_number"):
        return None
    if _looks_like_prose(text):
        return None
    tokens = re.findall(r"[a-z0-9]+",
                        text.translate(DEVANAGARI_DIGITS).lower())
    core = [t for t in tokens if t not in ID_FILLER]
    if not core or len(core) > 5:
        return None
    for tok in core:
        if tok in NON_ID_PROSE_WORDS:
            return None
        if tok in STRICT_DIGIT_WORDS or tok in LETTER_WORDS or len(tok) == 1 \
                or tok.isdigit() or any(c.isdigit() for c in tok) \
                or (tok.isalpha() and len(tok) <= 3):
            continue
        return None
    candidate = spoken_to_alnum(" ".join(core))
    if not candidate:
        return None
    if pending_field == "policy_number" \
            and normalize_policy_number(candidate)[1]:
        return None
    if pending_field == "vehicle_number" \
            and normalize_vehicle_number(candidate)[1]:
        return None
    return candidate if len(candidate) <= 5 else None


# --- Deterministic-first extraction ------------------------------------------
PLATE_IN_TEXT = re.compile(
    r"\b([A-Za-z]{2})[\s-]*(\d{1,2})[\s-]*([A-Za-z](?:[\s-]?[A-Za-z]){0,2})[\s-]*(\d{1,4})\b")
TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm|baje)?\b", re.I)
PART_WORDS = ["mudguard", "bumper", "headlight", "taillight", "tail light",
              "mirror", "door", "bonnet", "windshield", "tyre", "wheel",
              "dent", "scratch", "fender", "indicator", "grille", "roof",
              "boot", "alloy", "suspension"]
YES_RE = re.compile(r"^\s*(yes|yeah|yep|haan|ha|ji haan|correct)\b|हाँ", re.I)
NO_RE = re.compile(r"^\s*(no|nope|nahi|nahin|not really)\b|नहीं", re.I)
# Spoken-time vocabulary. STT renders "am" as aam / aa m / eh em and "pm" as
# pee em; hours/minutes arrive as words ("ten thirty") far more often than
# digits, so the parser must speak that language or it loops forever.
HOUR_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12,
    # Hindi romanised
    "ek": 1, "do": 2, "teen": 3, "chaar": 4, "char": 4, "paanch": 5,
    "panch": 5, "chhe": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "gyarah": 11, "barah": 12,
    # Malayalam romanised
    "onnu": 1, "randu": 2, "moonnu": 3, "naalu": 4, "anju": 5,
    "aaru": 6, "ezhu": 7, "ettu": 8, "onpathu": 9, "pathu": 10,
    "pathinonnu": 11, "panthrandu": 12,
}
MINUTE_WORDS = {
    "zero": 0, "oh": 0, "o": 0, "five": 5, "ten": 10, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "quarter": 15, "half": 30,
}
ONES_WORDS = {w: n for w, n in HOUR_WORDS.items() if n <= 9}
MERIDIEM_RE = (
    r"(a\.?\s?m\.?|aam|aa\s?m|eh\s?em|e\s?em|"
    r"p\.?\s?m\.?|pee\s?em|p\s?em|"
    r"morning|subah|ravile|afternoon|evening|shaam|sham|vaikunneram|"
    r"night|raat|rathri)")
DAY_PHRASES = (
    "day before yesterday", "innale ravile", "innale vaikunneram",
    "innale rathri", "innu ravile", "innu vaikunneram",
    "last night", "this morning", "this afternoon", "this evening", "today",
    "yesterday", "tomorrow", "aaj", "kal", "innale", "innu", "monday",
    "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "kal raat", "aaj subah", "last week", "just now", "few minutes ago",
    "few hours ago", "an hour ago", "half an hour ago", "abhi abhi")


def _meridiem(raw: str | None, day: str | None) -> str:
    if raw:
        r = re.sub(r"[^a-z]", "", raw.lower())
        if r in ("am", "aam", "ehem", "eem", "morning", "subah", "ravile"):
            return "am"
        if r in ("pm", "peeem", "pem", "afternoon", "evening", "shaam",
                 "sham", "vaikunneram", "night", "raat", "rathri"):
            return "pm"
    if day and any(w in day for w in ("morning", "subah", "ravile")):
        return "am"
    if day and any(w in day for w in ("night", "evening", "afternoon",
                                      "raat", "shaam")):
        return "pm"
    return ""


def _parse_spoken_time(t: str) -> tuple[int, int, str] | None:
    """(hour, minute, meridiem) from digit or word time, else None."""
    low = " " + re.sub(r"[^a-z0-9:. ]", " ", t.lower()) + " "
    low = re.sub(r"\s+", " ", low)
    # Hindi fractions: saade das = 10:30, paune gyarah = 10:45,
    # sava das = 10:15, Malayalam ara = half past.
    m = re.search(r"\b(saade|sade|paune|poune|sava|ara)\s+"
                  r"([a-z]+|\d{1,2})\b", low)
    if m and (m.group(2) in HOUR_WORDS or m.group(2).isdigit()):
        h = HOUR_WORDS.get(m.group(2)) or int(m.group(2))
        frac = m.group(1)
        if frac in ("saade", "sade", "ara"):
            minute = 30
        elif frac in ("paune", "poune"):
            minute, h = 45, h - 1 or 12
        else:
            minute = 15
        mer = re.search(rf"\b{MERIDIEM_RE}\b", low)
        return h, minute, _meridiem(mer.group(1) if mer else None, None)
    m = re.search(r"\b([a-z]+|\d{1,2})\s+(ara|arai)\b", low)
    if m and (m.group(1) in HOUR_WORDS or m.group(1).isdigit()):
        h = HOUR_WORDS.get(m.group(1)) or int(m.group(1))
        mer = re.search(rf"\b{MERIDIEM_RE}\b", low)
        return h, 30, _meridiem(mer.group(1) if mer else None, None)
    # Digit time: 10:30 / 10.30 / 10 30, optional meridiem variants.
    m = re.search(rf"\b(\d{{1,2}})[:. ](\d{{2}})\s*(?:in\s+the\s+|at\s+)?{MERIDIEM_RE}?\b", low)
    if m and int(m.group(1)) <= 23 and int(m.group(2)) <= 59:
        return int(m.group(1)), int(m.group(2)), _meridiem(m.group(3), None)
    # Meridiem before digit hour: "morning 9", "ravile 8", "evening around 6:30".
    m = re.search(
        rf"\b{MERIDIEM_RE}\s+(?:around\s+|about\s+|approx\s+|at\s+)?"
        rf"(\d{{1,2}})(?:[:. ](\d{{2}}))?\b", low)
    if m and int(m.group(2)) <= 23 and (not m.group(3) or int(m.group(3)) <= 59):
        return int(m.group(2)), int(m.group(3) or 0), _meridiem(m.group(1), None)
    # Digit hour only: "10 am", "10 aam", "10 baje", "10 o clock", "2 in the afternoon".
    m = re.search(
        rf"\b(\d{{1,2}})\s*(?:o\s?clock|baje|(?:in\s+the\s+|at\s+)?{MERIDIEM_RE})\b",
        low)
    if m and int(m.group(1)) <= 23:
        return int(m.group(1)), 0, _meridiem(m.group(2), None)
    # Word time: ten thirty / ten-thirty / ten oh five / ten fifteen /
    # twenty five past ten / quarter past ten / half past ten.
    m = re.search(
        r"\b(quarter|half|twenty|thirty|forty|fifty|fifteen|ten|five)"
        r"(?:\s+(five|one|two|three|four|six|seven|eight|nine))?\s+"
        r"(past|to)\s+([a-z]+)\b", low)
    if m and m.group(4) in HOUR_WORDS:
        base = MINUTE_WORDS[m.group(1)]
        minute = base + (ONES_WORDS.get(m.group(2), 0) if m.group(2) else 0)
        h = HOUR_WORDS[m.group(4)]
        if m.group(3) == "to":
            h, minute = h - 1 or 12, 60 - minute
        mer = re.search(rf"\b{MERIDIEM_RE}\b", low)
        return h, minute, _meridiem(mer.group(1) if mer else None, None)
    hour_alt = "|".join(sorted(HOUR_WORDS, key=len, reverse=True))
    m = re.search(
        rf"\b({hour_alt})\b(?:\s+(?:baje|o\s?clock))?"
        rf"(?:\s+(thirty|forty|fifty|twenty|fifteen|ten|five|oh|zero)"
        rf"(?:\s+(one|two|three|four|five|six|seven|eight|nine))?)?"
        rf"(?:\s*(?:in\s+the\s+|at\s+)?{MERIDIEM_RE})?\b", low)
    if m:
        # A bare hour word is only a time with meridiem/baje/o'clock or a
        # minute word — otherwise "ten" could be anything.
        has_minute = bool(m.group(2))
        has_meridiem = bool(m.group(4))
        if has_minute or has_meridiem or "baje" in low or "clock" in low \
                or re.search(r"\b(around|about|approx|today|yesterday|"
                             r"tomorrow|night|morning|afternoon|evening|"
                             r"aaj|kal|subah|shaam|ravile|vaikunneram)\b",
                             low):
            minute = 0
            if has_minute:
                minute = MINUTE_WORDS[m.group(2)] + (
                    ONES_WORDS.get(m.group(3), 0) if m.group(3) else 0)
            return HOUR_WORDS[m.group(1)], minute, _meridiem(m.group(4), None)
    return None


def _deterministic_datetime(text: str, pending_field: str | None) -> str | None:
    t = text.translate(DEVANAGARI_DIGITS)
    low = t.lower()
    day = next((d for d in sorted(DAY_PHRASES, key=len, reverse=True)
                if re.search(rf"\b{re.escape(d)}\b", low)), None)
    approx = bool(re.search(r"\b(around|about|approx|approximately|"
                            r"lagbhag|kareeb)\b", low))
    # Explicit calendar dates (DD/MM, DD/MM/YYYY, 13 Dec, Dec 13), with optional time.
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m:
        d1, d2 = int(m.group(1)), int(m.group(2))
        if not ((1 <= d1 <= 31 and 1 <= d2 <= 12) or (1 <= d1 <= 12 and 1 <= d2 <= 31)):
            m = None
    if not m:
        m = re.search(
            r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
            r"[a-z]*(?:\s+\d{2,4})?\b", t, re.I)
    if not m:
        m = re.search(
            r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+"
            r"\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?\b", t, re.I)
    if m:
        base = m.group(0).strip()
        rest_t = f"{t[:m.start()]} {t[m.end():]}"
        rest_time = _parse_spoken_time(rest_t)
        if rest_time:
            h, minute, mer = rest_time
            return f"{base} {'around ' if approx else ''}{h}:{minute:02d}" \
                   f"{' ' + mer if mer else ''}"
        return base
    time = _parse_spoken_time(t)
    if time:
        # A time alone is a datetime answer when asked, or with a day /
        # approx / meridiem cue in any context.
        if pending_field == "incident_datetime" or day or approx or time[2]:
            h, minute, mer = time
            if not mer:
                cue = re.search(
                    r"\b(morning|evening|night|afternoon|subah|ravile|"
                    r"shaam|sham|vaikunneram|raat|rathri)\b", low)
                mer = _meridiem(cue.group(1) if cue else None, day)
            parts = []
            if day:
                parts.append(day)
            if approx:
                parts.append("around")
            parts.append(f"{h}:{minute:02d}" + (f" {mer}" if mer else ""))
            return " ".join(parts)
        return None
    if day:
        # Relative/day phrases are unambiguous in a claim conversation.
        # Bare "today" only counts when datetime is the pending question
        # (caller then asks for the time and merges the two halves).
        if day in ("today", "yesterday", "tomorrow", "aaj", "kal",
                   "innale", "innu") and pending_field != "incident_datetime":
            return None
        return day
    return None


VAGUE_LOCATION_RE = re.compile(
    r"^\s*(near (my|our) (house|home)|on the road|somewhere|"
    r"in (kochi|kerala|india|the city)|nearby|here|there)\s*\.?\s*$", re.I)
VAGUE_DAMAGE_RE = re.compile(
    r"^\s*(car |vehicle |bike )?(is )?(fully |badly |minor |major |some )?"
    r"(damaged|damage|dented|broken)( everywhere| all over)?\s*\.?\s*$"
    r"|\bfull damage\b|\bdamage everywhere\b", re.I)

SPECIFIC_PART_WORDS = [p for p in PART_WORDS if p not in ("dent", "scratch")]


def _extract_part_words(low: str) -> list[str]:
    """Word-boundary match so 'accident'/'incident' never match 'dent'."""
    if not low or VAGUE_DAMAGE_RE.search(low):
        return []
    found = []
    for p in PART_WORDS:
        pat = (rf"\b{re.escape(p)}(?:s|es|ed)?\b" if p in ("dent", "scratch")
               else rf"\b{re.escape(p)}s?\b")
        if re.search(pat, low):
            found.append(p)
    return found


def is_vague_location(text: str) -> bool:
    return bool(VAGUE_LOCATION_RE.search(text or ""))


def is_vague_damage(text: str) -> bool:
    low = (text or "").lower()
    return bool(VAGUE_DAMAGE_RE.search(low)) \
        and not any(re.search(rf"\b{re.escape(p)}s?\b", low) for p in SPECIFIC_PART_WORDS)


_LANDMARK_RE = re.compile(
    r"\b(?:nh|sh)\s*-?\s*\d{1,3}\b"
    r"|\b[A-Za-z0-9][A-Za-z0-9.,'-]*(?:\s+[A-Za-z0-9.,'-]+){0,4}\s+"
    r"(?:road|rd|street|st|lane|signal|junction|circle|chowk|chauraha|bypass|"
    r"highway|expressway|flyover|bridge|underpass|overbridge|toll|plaza|metro|"
    r"station|bus\s*stand|stand|stop|airport|hospital|temple|church|mosque|"
    r"petrol\s*pump|pump|mall|market|nagar|puram|colony|sector|phase|gate|"
    r"cross|more|center|centre)\b",
    re.I,
)
_LOC_PREP_RE = re.compile(
    r"\b(?:at|near|in|on|outside|opposite|beside|towards)\s+"
    r"([A-Za-z0-9][A-Za-z0-9.,'-]*(?:\s+[A-Za-z0-9.,'-]+){0,4})",
    re.I,
)
_NON_LOCATION_WORD_RE = re.compile(
    r"\b(?:i|im|i'm|my|me|we|you|the|is|are|was|were|am|have|has|had|do|does|did|"
    r"getting|feeling|want|need|sorry|hello|thanks|thank|yes|no|yeah|nope|ok|"
    r"okay|skip|blah|hmm|uh|um|weather|battery|phone|raining|rain|lunch|shop|"
    r"closing|started|maybe|sometime|wet|what|why|how|when|who|policy|vehicle|"
    r"hurt|injured|accident)\b",
    re.I,
)


def _extract_location(text: str, pending_field: str | None) -> str | None:
    t = (text or "").strip().strip(".?!")
    if not t or is_vague_location(t):
        return None
    # Strip leading non-place filler ("it happened at MG Road").
    t_clean = re.sub(r"\b(?:happened|occurred|took place|it was|was)\b", " ", t, flags=re.I)
    t_clean = re.sub(r"\s+", " ", t_clean).strip(" ,.-")

    if pending_field != "incident_datetime":
        pm = _LOC_PREP_RE.search(t_clean)
        if pm:
            cand = pm.group(1).strip(" ,.-")
            if cand.lower() not in ("the", "a", "an", "morning", "evening", "night",
                                    "afternoon") and not _NON_LOCATION_WORD_RE.search(cand):
                return cand

    lm = _LANDMARK_RE.search(t_clean)
    if lm:
        cand = lm.group(0).strip(" ,.-")
        if not _NON_LOCATION_WORD_RE.search(cand):
            return cand

    # Bare Indian street/city/town name without prepositions when location is asked.
    if pending_field == "location":
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'.-]*", t_clean)
        if 1 <= len(words) <= 5 and not _NON_LOCATION_WORD_RE.search(t_clean):
            cand = " ".join(words)
            if any(c.isalpha() for c in cand) and len(cand) >= 3:
                return cand
    return None


def deterministic_extract(text: str,
                          pending_field: str | None = None) -> dict:
    out: dict = {}
    t = text.translate(DEVANAGARI_DIGITS)
    low = t.lower()
    is_prose_guard = (
        DONT_KNOW_RE.search(t)
        or SKIP_RE.search(t)
        or CLARIFICATION_QUESTION_RE.search(t)
    )
    is_own_corr = bool(
        CORRECTION_HINT.search(low) and (
            POLICY_MENTION.search(t)
            or re.search(r"\bmy\s+(?:own\s+)?(?:vehicle|car|bike|policy)\b", low)
        )
    )
    tp_plate_ctx = (pending_field == "third_party" and not is_own_corr) or any(
        w in low for w in ("other vehicle", "another car", "other car",
                           "another vehicle", "third party", "his car",
                           "her car", "their car")
    )

    # Vehicle plate, written or spoken.
    plate_found: str | None = None
    skip_unlabelled_plate = (
        pending_field == "policy_number" and not VEHICLE_MENTION.search(t)
    )
    plate_matches = list(PLATE_IN_TEXT.finditer(t))
    m = None
    if plate_matches and not skip_unlabelled_plate:
        cue = re.search(r"\b(vehicle|gaadi|vandi|registration|plate)\b", t, re.I)
        after_cue = [x for x in plate_matches if cue and x.start() > cue.start()]
        m = (after_cue or plate_matches)[-1] if cue else plate_matches[0]
    if m:
        plate_found = "".join(m.groups()).replace(" ", "").replace("-", "")
    elif not is_prose_guard and not skip_unlabelled_plate and (
        pending_field in ("vehicle_number", "third_party") or VEHICLE_MENTION.search(t)
        or (len(low.split()) <= 8 and pending_field != "policy_number")
    ):
        compact = spoken_to_alnum(t)
        m2 = re.search(r"[A-Z]{2}\d{2}[A-Z]{1,3}\d{4}", compact)
        if m2:
            plate_found = m2.group(0)

    if plate_found:
        if tp_plate_ctx and not NO_RE.search(low):
            fmt, valid = normalize_vehicle_number(plate_found)
            if valid:
                out["third_party"] = f"Yes, other vehicle {fmt}"
        elif not tp_plate_ctx:
            out["vehicle_number"] = plate_found

    # Policy number, labelled.
    pm = re.search(
        r"policy(?: number| no\.?)?\s*(?:is|hai|expired)?\s*[:#,]?\s*(.+)$", t, re.I)
    if pm and not CLARIFICATION_QUESTION_RE.search(t) and pending_field != "third_party":
        raw_pol_seg = re.split(
            r",|\band\b|\bvehicle\b|\bgaadi\b|\bregistration\b",
            pm.group(1), flags=re.I)[0]
        if not _looks_like_prose(raw_pol_seg):
            id_tokens = []
            for tok in re.findall(r"[A-Za-z0-9]+", raw_pol_seg.lower()):
                if (tok in STRICT_DIGIT_WORDS or tok in LETTER_WORDS
                        or tok.isdigit() or len(tok) == 1
                        or (any(c.isdigit() for c in tok) and tok.isalnum())):
                    id_tokens.append(tok)
                elif id_tokens:
                    break
            cand = spoken_to_alnum(" ".join(id_tokens))
            if normalize_policy_number(cand)[1]:
                out["policy_number"] = cand

    # Bare ID answer: strictly governed by active/pending question.
    dt_early = _deterministic_datetime(text, pending_field)
    if "policy_number" not in out and "vehicle_number" not in out \
            and "third_party" not in out \
            and not dt_early and pending_field != "incident_datetime":
        candidate = bare_id_candidate(text)
        if candidate:
            if pending_field == "policy_number":
                if normalize_policy_number(candidate)[1]:
                    out["policy_number"] = candidate
            elif pending_field == "vehicle_number":
                if normalize_vehicle_number(candidate)[1]:
                    out["vehicle_number"] = candidate
            elif pending_field == "third_party":
                if normalize_vehicle_number(candidate)[1] and not NO_RE.search(low):
                    fmt, _ = normalize_vehicle_number(candidate)
                    out["third_party"] = f"Yes, other vehicle {fmt}"
            else:
                if normalize_vehicle_number(candidate)[1]:
                    out["vehicle_number"] = candidate

    if dt_early:
        out["incident_datetime"] = dt_early
    parts = _extract_part_words(low)
    if parts:
        out["damaged_parts"] = parts
    # Injury / yes-no, deterministically.
    if re.search(r"\b(no one|nobody|no-one|koi nahi|not hurt|no injury|parikkilla|parikk onnum illa|"
                 r"no one is hurt|sab theek|everyone is (fine|ok|safe))\b",
                 low) or (re.search(r"hurt|injur|chot|theek", low)
                          and re.search(r"\b(nahi|nahin|not|no)\b", low)):
        out["anyone_hurt"] = False
    elif pending_field == "anyone_hurt" and NO_RE.search(low) \
            and len(low.split()) <= 3 and not detect_injury(text):
        out["anyone_hurt"] = False
    elif pending_field == "anyone_hurt" and YES_RE.search(low) \
            and len(low.split()) <= 3:
        out["anyone_hurt"] = True
    elif detect_injury(text) and not NEGATION.search(low):
        out["anyone_hurt"] = True
    # Third party yes/no (preserve vehicle plate detail if already routed).
    if "third_party" not in out:
        if re.search(r"\b(no other (vehicle|car|person)|no third party|"
                     r"single vehicle|hit (a|the) (divider|pole|wall|tree)|"
                     r"koi aur nahi)\b", low):
            out["third_party"] = "No"
        elif pending_field == "third_party" and NO_RE.search(low):
            out["third_party"] = "No"
        elif pending_field == "third_party" and YES_RE.search(low):
            out["third_party"] = "Yes"
        elif re.search(r"\b(another (car|vehicle|bike|truck)|other vehicle|"
                       r"third party)\b", low):
            out["third_party"] = "Yes"
    if pending_field == "location" and "location" not in out and not is_prose_guard:
        loc = _extract_location(t, pending_field)
        if loc:
            out["location"] = loc
    return out


def regex_extract(text: str, pending_field: str | None = None) -> dict:
    """Demo-mode / Evon-unavailable fallback: deterministic + location cue."""
    out = deterministic_extract(text, pending_field)
    is_prose_guard = (
        DONT_KNOW_RE.search(text)
        or SKIP_RE.search(text)
        or CLARIFICATION_QUESTION_RE.search(text)
    )
    if "location" not in out and not is_prose_guard \
            and not out.get("incident_datetime"):
        loc = _extract_location(text, pending_field)
        if loc:
            out["location"] = loc
    return out
