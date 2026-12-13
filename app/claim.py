"""Claim state machine + deterministic normalisation for Dhwani.

Design rule (judging): a wrong policy/vehicle number costs double, so IDs are
never trusted from the LLM alone. They are normalised deterministically,
validated against the Indian plate / policy format, and read back character
by character for explicit confirmation before the claim can complete.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

from .datetime_nlu import (
    CANONICAL_MONTH_NAMES,
    NATIVE_DIGIT_MAP,
    format_localized_date,
    format_localized_month_year,
    format_localized_time,
    normalize_datetime_text,
    replace_native_spoken_tokens,
)

DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_DATE_ORDER = "DMY"


def get_ist_timezone():
    """Return Asia/Kolkata tzinfo with fixed +05:30 fallback on minimal Windows/containers."""
    if ZoneInfo is not None:
        try:
            return ZoneInfo(DEFAULT_TIMEZONE)
        except Exception:
            pass
    return timezone(timedelta(hours=5, minutes=30))


def get_reference_now(reference_dt: datetime | None = None) -> datetime:
    ist = get_ist_timezone()
    if reference_dt is None:
        return datetime.now(ist)
    if reference_dt.tzinfo is None:
        return reference_dt.replace(tzinfo=ist)
    return reference_dt.astimezone(ist)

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
    "third_party_vehicle_registration": "Other vehicle registration number",
    "anyone_hurt": "Anyone hurt",
}
FOLLOW_UPS = {
    "policy_number": "What is your policy number? Please say it slowly, character by character.",
    "vehicle_number": "What is your vehicle registration number? For example, K A zero five M X four three two one.",
    "incident_datetime": "When did the accident happen? You can tell me the date and approximate time naturally. For example, you can say January 5th at 3 PM, yesterday evening, or around 10 days ago.",
    "location": "Where did the accident happen? Please tell me the place or nearest landmark.",
    "damaged_parts": "Which parts of your vehicle are damaged?",
    "third_party": "Was another vehicle or person involved?",
    "third_party_vehicle_registration": "Please tell me the registration number of the other vehicle.",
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
    "third_party_vehicle_registration": "For example, KA 05 AB 1234 — or say 'I don't know' if you didn't catch it.",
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
    "third_party_vehicle_registration": "That is the number plate of the other vehicle involved in the accident, if you saw it.",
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
    "third_party_vehicle_registration": ("If you saw or noted the other vehicle's "
                                         "number plate, you can read it out — "
                                         "otherwise just say you don't know it."),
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
    "third_party_vehicle_registration": ("Having the other vehicle's registration "
                                         "number helps the insurer identify the "
                                         "third-party vehicle for claim settlement."),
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
# Native Unicode digits across Devanagari, Malayalam, Tamil, Kannada, Telugu,
# Bengali, Gujarati, and Gurmukhi normalized to ASCII digits.
DEVANAGARI_DIGITS = NATIVE_DIGIT_MAP

FIELD_LABELS_ML = {
    "policy_number": "പോളിസി നമ്പർ",
    "vehicle_number": "വാഹന രജിസ്ട്രേഷൻ നമ്പർ",
    "incident_datetime": "അപകട തീയതിയും സമയവും",
    "location": "അപകട സ്ഥലം",
    "damaged_parts": "കേടുപാടുകൾ സംഭവിച്ച ഭാഗങ്ങൾ",
    "third_party": "മറ്റൊരു വാഹനം ഉൾപ്പെട്ടിട്ടുണ്ടോ",
    "third_party_vehicle_registration": "മറ്റേ വാഹനത്തിന്റെ നമ്പർ",
    "anyone_hurt": "ആർക്കെങ്കിലും പരിക്കേറ്റോ",
}
FOLLOW_UPS_ML = {
    "policy_number": "നിങ്ങളുടെ ഇൻഷുറൻസ് പോളിസി നമ്പർ പറയാമോ? ഓരോ അക്ഷരവും അക്കവും പതുക്കെ പറയൂ.",
    "vehicle_number": "നിങ്ങളുടെ വാഹനത്തിന്റെ രജിസ്ട്രേഷൻ നമ്പർ എന്താണ്? (ഉദാഹരണത്തിന് K A 0 5 M X 4 3 2 1)",
    "incident_datetime": "അപകടം എന്നാണ് നടന്നത്? തീയതിയും ഏകദേശ സമയവും സാധാരണപോലെ പറയാം — ഉദാഹരണത്തിന് 2024 ജനുവരി 5 വൈകുന്നേരം 3 മണി, അല്ലെങ്കിൽ ഇന്നലെ വൈകുന്നേരം.",
    "location": "അപകടം എവിടെയാണ് നടന്നത്? സ്ഥലമോ അടുത്തുള്ള ലാൻഡ്മാർക്കോ പറയാമോ.",
    "damaged_parts": "വാഹനത്തിന്റെ ഏതൊക്കെ ഭാഗങ്ങൾക്കാണ് കേടുപാടുകൾ സംഭവിച്ചത്?",
    "third_party": "മറ്റൊരു വാഹനമോ ആളോ ഇതിൽ ഉൾപ്പെട്ടിട്ടുണ്ടോ?",
    "third_party_vehicle_registration": "മറ്റേ വാഹനത്തിന്റെ രജിസ്ട്രേഷൻ നമ്പർ പറയാമോ?",
    "anyone_hurt": "ആർക്കെങ്കിലും പരിക്കേറ്റിട്ടുണ്ടോ?",
}


def resolve_explicit_ui_lang(language: str | None) -> str:
    raw = (language or "").lower()
    if raw.startswith("ml"):
        return "ml"
    return "en"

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
    tokens = re.findall(r"[a-z0-9]+", replace_native_spoken_tokens(text).translate(DEVANAGARI_DIGITS).lower())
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
    text = replace_native_spoken_tokens(text).translate(DEVANAGARI_DIGITS).lower()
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
        if (key not in FIELDS and key != "third_party_vehicle_registration") or val in (None, "", []):
            continue
        if f"{key}_rejected_format" in notes:
            continue
        stored_val = (
            claim.third_party_vehicle_registration
            if key == "third_party_vehicle_registration"
            else claim.fields.get(key)
        )
        canonical_val = stored_val if stored_val not in (None, "", []) else val
        src = "correction" if is_correction else ("llm" if key in llm_keys else "deterministic")
        conf = "high" if (key == active_field or key in ("policy_number", "vehicle_number", "third_party_vehicle_registration", "anyone_hurt")) else "medium"
        req_conf = key in ("policy_number", "vehicle_number", "third_party_vehicle_registration")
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
    partial_datetime_meta: dict | None = None
    accident_date: str | None = None
    accident_time: str | None = None
    accident_datetime_meta: dict | None = None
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
    third_party_involved: bool | None = None
    third_party_vehicle_registration: str | None = None
    third_party_vehicle_registration_confirmed: bool = False
    third_party_vehicle_skipped: bool = False

    def missing(self) -> list[str]:
        items = [f for f in ASK_ORDER if self.fields.get(f) in (None, "", [])]
        if (
            self.third_party_involved is True
            and not self.third_party_vehicle_registration
            and not self.third_party_vehicle_skipped
            and "third_party" not in self.skipped
        ):
            items.append("third_party_vehicle_registration")
        return items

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
        out: list[str] = []
        if (
            self.third_party_vehicle_registration
            and not self.third_party_vehicle_registration_confirmed
            and "third_party_vehicle_registration" not in self.confirmed_ids
        ):
            out.append("third_party_vehicle_registration")
        for f in ("policy_number", "vehicle_number"):
            if self.fields.get(f) and f not in self.confirmed_ids:
                out.append(f)
        return out

    def next_prompt(self, language: str | None = None) -> str:
        ui_lang = resolve_explicit_ui_lang(language)
        if self.cancelled:
            if ui_lang == "ml":
                return ("ഈ ക്ലെയിം റദ്ദാക്കിയിട്ടുണ്ട്. വീണ്ടും തുടങ്ങണമെങ്കിൽ "
                        "'start over' എന്ന് പറയൂ.")
            return ("This claim has been cancelled. Say 'start over' "
                    "whenever you would like to begin again.")
        if self.paused_for_injury:
            if ui_lang == "ml":
                return ("സുരക്ഷയ്ക്കായി ക്ലെയിം താൽക്കാലികമായി നിർത്തിയിരിക്കുന്നു. "
                        "ദയവായി ആദ്യം 112-ൽ വിളിച്ച് വൈദ്യസഹായം ഉറപ്പാക്കുക. "
                        "സുരക്ഷിതരാണെങ്കിൽ തുടരാൻ 'continue' എന്ന് പറയൂ.")
            return ("I have paused your claim. Please call 112 first and make "
                    "sure everyone gets medical help. When you are safe, say "
                    "'continue' and we will finish the claim.")
        askable = self.askable_missing()
        if askable:
            fk = askable[0]
            if ui_lang == "ml" and fk in FOLLOW_UPS_ML:
                return FOLLOW_UPS_ML[fk]
            return FOLLOW_UPS[fk]
        skipped = self.skipped_missing()
        if skipped:
            f = skipped[0]
            if ui_lang == "ml":
                return (f"നേരത്തെ ഒഴിവാക്കിയ {FIELD_LABELS_ML.get(f, FIELD_LABELS[f])} "
                        f"ഇപ്പോൾ നൽകാമോ? {FOLLOW_UPS_ML.get(f, FOLLOW_UPS[f])}")
            return (f"Now let's come back to the {FIELD_LABELS[f].lower()} "
                    f"we skipped. {FIELD_WHERE.get(f, '')} {FOLLOW_UPS[f]}").strip()
        unconfirmed = self.unconfirmed_ids()
        if unconfirmed:
            f = unconfirmed[0]
            if f == "third_party_vehicle_registration":
                if ui_lang == "ml":
                    return (
                        f"മറ്റേ വാഹനത്തിന്റെ നമ്പർ {self.third_party_vehicle_registration} "
                        "ആണെന്നാണോ പറഞ്ഞത്? ശരിയാണെങ്കിൽ 'അതെ' എന്ന് പറയൂ."
                    )
                return (
                    f"I heard {self.third_party_vehicle_registration} for the "
                    "other vehicle. Is that correct?"
                )
            if ui_lang == "ml":
                return (f"ദയവായി നിങ്ങളുടെ {FIELD_LABELS_ML.get(f, FIELD_LABELS[f])} "
                        f"സ്ഥിരീകരിക്കുക: {spell_out(self.fields[f])}. "
                        "ശരിയാണെങ്കിൽ 'അതെ' എന്ന് പറയൂ, അല്ലെങ്കിൽ ശരിയായ നമ്പർ പറയൂ.")
            return (f"Please confirm your {FIELD_LABELS[f].lower()}: "
                    f"{spell_out(self.fields[f])}. Say 'correct' if this is "
                    f"right, or say the correct {FIELD_LABELS[f].lower()}.")
        return self.read_back(language=language)

    def read_back(self, language: str | None = None) -> str:
        f = self.fields
        ui_lang = resolve_explicit_ui_lang(language)
        if ui_lang == "ml":
            hurt_ml = "ഉണ്ട്" if f.get("anyone_hurt") else "ഇല്ല"
            dt_ml = format_human_accident_datetime(
                self.accident_date,
                self.accident_time,
                self.accident_datetime_meta,
                fallback_text=f.get("incident_datetime"),
                lang_bucket="ml",
            )
            tp_ml = f.get("third_party")
            if self.third_party_involved is True and self.third_party_vehicle_registration:
                tp_ml = f"അതെ, മറ്റേ വാഹനം {spell_out(self.third_party_vehicle_registration)}"
            elif tp_ml == "No":
                tp_ml = "ഇല്ല"
            elif tp_ml == "Yes":
                tp_ml = "അതെ"
            return (
                "നിങ്ങളുടെ ക്ലെയിം വിവരങ്ങൾ പരിശോധിക്കാം. "
                f"പോളിസി നമ്പർ: {spell_out(f['policy_number'] or '')}. "
                f"വാഹന നമ്പർ: {spell_out(f['vehicle_number'] or '')}. "
                f"അപകട തീയതിയും സമയവും: {dt_ml}. "
                f"സ്ഥലം: {f.get('location')}. "
                f"കേടുപാടുകൾ: {', '.join(f.get('damaged_parts') or [])}. "
                f"മറ്റേ വാഹനം: {tp_ml}. "
                f"ആർക്കെങ്കിലും പരിക്കുണ്ടോ: {hurt_ml}. "
                "ശരിയാണെങ്കിൽ സമർപ്പിക്കാൻ 'submit' എന്ന് പറയൂ, അല്ലെങ്കിൽ തിരുത്തേണ്ടത് പറയൂ."
            )
        hurt = "yes" if f.get("anyone_hurt") else "no"
        dt_read = format_human_accident_datetime(
            self.accident_date,
            self.accident_time,
            self.accident_datetime_meta,
            fallback_text=f.get("incident_datetime"),
        )
        tp_display = f.get("third_party")
        if self.third_party_involved is True and self.third_party_vehicle_registration:
            tp_display = f"Yes, other vehicle {spell_out(self.third_party_vehicle_registration)}"
        return (
            "Here is your claim. "
            f"Policy number: {spell_out(f['policy_number'] or '')}. "
            f"Vehicle number: {spell_out(f['vehicle_number'] or '')}. "
            f"Accident date and time: {dt_read}. "
            f"Location: {f.get('location')}. "
            f"Damaged parts: {', '.join(f.get('damaged_parts') or [])}. "
            f"Third party: {tp_display}. "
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
                           if x in ("policy_number", "vehicle_number", "third_party_vehicle_registration")}
        c.paused_for_injury = bool(d.get("paused_for_injury"))
        c.completed = bool(d.get("completed"))
        c.reference = d.get("reference")
        c.transcript_log = list(d.get("transcript_log") or [])[-50:]
        c.skipped = {x for x in (d.get("skipped") or []) if x in FIELDS or x == "third_party_vehicle_registration"}
        partial = d.get("partial_id")
        c.partial_id = partial if isinstance(partial, dict) \
            and partial.get("field") in ("policy_number", "vehicle_number") \
            and partial.get("value") else None
        c.partial_datetime = d.get("partial_datetime") or None
        p_meta = d.get("partial_datetime_meta")
        c.partial_datetime_meta = dict(p_meta) if isinstance(p_meta, dict) else None
        c.accident_date = d.get("accident_date") or None
        c.accident_time = d.get("accident_time") or None
        dt_meta = d.get("accident_datetime_meta")
        c.accident_datetime_meta = dict(dt_meta) if isinstance(dt_meta, dict) else None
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
                           if x in FIELDS or x == "third_party_vehicle_registration"][-20:]
        c.provisional = d.get("provisional") \
            if isinstance(d.get("provisional"), dict) else {}
        if "third_party_involved" in d:
            tp_inv = d.get("third_party_involved")
            c.third_party_involved = tp_inv if isinstance(tp_inv, bool) else None
            c.third_party_vehicle_registration = d.get("third_party_vehicle_registration") or None
            c.third_party_vehicle_registration_confirmed = bool(
                d.get("third_party_vehicle_registration_confirmed")
                or "third_party_vehicle_registration" in c.confirmed_ids
            )
            c.third_party_vehicle_skipped = bool(d.get("third_party_vehicle_skipped"))
        elif c.fields.get("third_party"):
            _sync_third_party_from_value(c, c.fields["third_party"])
        if c.third_party_vehicle_registration_confirmed:
            c.confirmed_ids.add("third_party_vehicle_registration")
        return c

    def to_dict(self) -> dict:
        d = asdict(self)
        d["confirmed_ids"] = sorted(self.confirmed_ids)
        d["skipped"] = sorted(self.skipped)
        d["missing"] = self.missing()
        d["unconfirmed_ids"] = self.unconfirmed_ids()
        d["third_party_vehicle_registration_confirmed"] = bool(
            self.third_party_vehicle_registration_confirmed
            or "third_party_vehicle_registration" in self.confirmed_ids
        )
        return d


AFFIRM = re.compile(r"\b(correct|yes|haan|ha|right|sahi|theek hai|ok|okay|submit|file|confirm|athe|shari)\b|हाँ|सही|ठीक|അതെ|ശരി|ആണ്")
CORRECTION_HINT = re.compile(r"\b(nahi|nahin|not|wrong|galat|correction|change|alla|thettu)\b|नहीं|गलत|അല്ല|തെറ്റ്|മാറ്റണം")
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
    tokens = re.findall(r"[a-z0-9]+", replace_native_spoken_tokens(raw_text).translate(DEVANAGARI_DIGITS).lower())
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
    if key == "third_party" and pending_field == "third_party_vehicle_registration":
        return True
    field_cues = {
        "policy_number": r"\b(policy|pol)\b",
        "vehicle_number": r"\b(vehicle|car|bike|scooter|plate|registration|reg)\b",
        "incident_datetime": r"\b(date|time|when|yesterday|today|morning|evening|afternoon|night)\b",
        "location": r"\b(location|place|road|signal|junction|where|street|highway)\b",
        "damaged_parts": r"\b(damage|damaged|part|parts|bumper|headlight|mirror|door|bonnet|mudguard|tyre|wheel|dent|scratch)\b",
        "third_party": r"\b(third\s*party|other\s*(vehicle|car|person|bike)|another)\b",
        "third_party_vehicle_registration": r"\b(third\s*party|other\s*(vehicle|car|person|bike)|another)\b",
        "anyone_hurt": r"\b(hurt|injur|injured|safe)\b",
    }
    if key in field_cues and re.search(field_cues[key], low):
        return True
    # Short single-field corrections like "nahi, MX nahi, MK" where old value shares tokens/prefix.
    if extracted_count == 1 and key in ("policy_number", "vehicle_number", "third_party_vehicle_registration"):
        return True
    if old_val:
        old_tokens = re.findall(r"[A-Za-z0-9]{2,}", str(old_val).upper())
        if any(tok in raw_text.upper() for tok in old_tokens):
            return True
    return False


def _find_plate_in_text(text: str) -> str | None:
    if not text:
        return None
    for m in PLATE_IN_TEXT.finditer(text):
        fmt, ok = normalize_vehicle_number(m.group(0))
        if ok and fmt:
            return fmt
    bm = re.search(r"\b\d{2}[\s-]*BH[\s-]*\d{4}[\s-]*[A-Za-z]{1,2}\b", text, re.I)
    if bm:
        fmt, ok = normalize_vehicle_number(bm.group(0))
        if ok and fmt:
            return fmt
    return None


def _sync_third_party_from_value(claim: Claim, raw_val: Any) -> None:
    """Keep third_party summary and structured third-party vehicle fields in sync."""
    if isinstance(raw_val, bool):
        if raw_val:
            claim.third_party_involved = True
            claim.third_party_vehicle_skipped = False
            claim.fields["third_party"] = "Yes"
        else:
            claim.third_party_involved = False
            claim.third_party_vehicle_registration = None
            claim.third_party_vehicle_registration_confirmed = False
            claim.confirmed_ids.discard("third_party_vehicle_registration")
            claim.third_party_vehicle_skipped = False
            claim.fields["third_party"] = "No"
        return

    sval = str(raw_val or "").strip()
    if not sval:
        return
    low = sval.lower()
    if re.fullmatch(r"(no|none|no one|nobody|nope|nahi|nahin)", low) or low.startswith("no ") or "no third party" in low or "no other vehicle" in low:
        claim.third_party_involved = False
        claim.third_party_vehicle_registration = None
        claim.third_party_vehicle_registration_confirmed = False
        claim.confirmed_ids.discard("third_party_vehicle_registration")
        claim.third_party_vehicle_skipped = False
        claim.fields["third_party"] = "No"
        return

    plate = _find_plate_in_text(sval)
    if plate:
        prev_plate = claim.third_party_vehicle_registration
        claim.third_party_involved = True
        claim.third_party_vehicle_registration = plate
        claim.third_party_vehicle_skipped = False
        if prev_plate != plate:
            claim.third_party_vehicle_registration_confirmed = False
            claim.confirmed_ids.discard("third_party_vehicle_registration")
        claim.fields["third_party"] = (
            sval if plate in sval else f"Yes, other vehicle {plate}"
        )
        return

    if re.search(r"\b(unknown|not sure|dont know|don't know|didn'?t see|did not see|not known|not provided|fled|ran away|hit and run|pedestrian)\b", low):
        claim.third_party_involved = False if low == "not sure" else True
        claim.third_party_vehicle_skipped = True
        claim.fields["third_party"] = sval
        return

    claim.third_party_involved = True
    claim.third_party_vehicle_skipped = False
    claim.fields["third_party"] = sval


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

    if strict_target_only and (pending_field in FIELDS or pending_field == "third_party_vehicle_registration"):
        # When caller explicitly targeted a field (e.g., clicked a field chip on
        # Review/Follow-up), reject unrelated fields unless clearly compatible.
        allowed = {pending_field}
        if pending_field in ("policy_number", "vehicle_number"):
            allowed.update(("policy_number", "vehicle_number"))
        elif pending_field == "third_party_vehicle_registration":
            allowed.update(("third_party_vehicle_registration", "third_party", "vehicle_number"))
        extracted = {k: v for k, v in extracted.items() if k in allowed}

    unconfirmed_before = claim.unconfirmed_ids()
    confirming_tp_plate = bool(
        not claim.missing()
        and unconfirmed_before
        and unconfirmed_before[0] == "third_party_vehicle_registration"
        and not own_id_explicit
    )
    tp_plate_ctx = pending_field in ("third_party", "third_party_vehicle_registration") or confirming_tp_plate

    # --- Active-field routing for third_party / third_party_vehicle_registration:
    #     never overwrite caller's own vehicle_number or policy_number.
    if tp_plate_ctx and not own_id_explicit:
        for id_key in ("vehicle_number", "policy_number"):
            if extracted.get(id_key):
                cand_fmt, cand_ok = normalize_vehicle_number(str(extracted[id_key]))
                extracted.pop(id_key)
                if cand_ok and cand_fmt:
                    if pending_field == "third_party_vehicle_registration" or confirming_tp_plate:
                        extracted["third_party_vehicle_registration"] = cand_fmt
                    else:
                        existing_tp = str(extracted.get("third_party") or "").strip()
                        if not existing_tp or existing_tp.lower() in ("yes", "no"):
                            extracted["third_party"] = f"Yes, other vehicle {cand_fmt}"
                        elif cand_fmt not in existing_tp:
                            extracted["third_party"] = f"{existing_tp} ({cand_fmt})"

    if pending_field == "third_party_vehicle_registration":
        # Any third_party plate string extracted for this question updates
        # third_party_vehicle_registration directly.
        if extracted.get("third_party") and "third_party_vehicle_registration" not in extracted:
            tp_plate = _find_plate_in_text(str(extracted["third_party"]))
            if tp_plate:
                extracted["third_party_vehicle_registration"] = tp_plate
        if "third_party_vehicle_registration" not in extracted:
            cand = bare_id_candidate(raw_text)
            if cand:
                fmt, ok = normalize_vehicle_number(cand)
                if ok and fmt:
                    extracted["third_party_vehicle_registration"] = fmt
                elif not _looks_like_prose(raw_text):
                    notes.append("third_party_vehicle_rejected_format")
            elif (
                not _looks_like_prose(raw_text)
                and not AFFIRM.search(raw_text.lower())
                and not re.search(r"^\s*(no|nope|nahi|nahin)\s*$", raw_text.lower())
                and any(c.isdigit() for c in raw_text)
            ):
                notes.append("third_party_vehicle_rejected_format")

    if confirming_tp_plate:
        if "third_party" in extracted and "third_party_vehicle_registration" not in extracted:
            tp_plate = _find_plate_in_text(str(extracted["third_party"]))
            if tp_plate:
                extracted["third_party_vehicle_registration"] = tp_plate
        if (
            "third_party_vehicle_registration" not in extracted
            and (NO_RE.search(raw_text.lower()) or is_corr)
        ):
            cand = bare_id_candidate(raw_text)
            if cand and normalize_vehicle_number(cand)[1]:
                extracted["third_party_vehicle_registration"] = normalize_vehicle_number(cand)[0]
            elif not cand:
                claim.third_party_vehicle_registration = None
                claim.third_party_vehicle_registration_confirmed = False
                claim.confirmed_ids.discard("third_party_vehicle_registration")
                claim.third_party_vehicle_skipped = False
                claim.fields["third_party"] = "Yes"
                notes.append("third_party_vehicle_rejected_confirmation")
                return notes

    # --- ID disambiguation: active question strictly governs ambiguous IDs.
    if not tp_plate_ctx or own_id_explicit:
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
                           if (k in FIELDS or k == "third_party_vehicle_registration") and v not in (None, "", [])])

    for key, value in extracted.items():
        if (key not in FIELDS and key != "third_party_vehicle_registration") or value in (None, "", []):
            continue
        existing = (
            claim.third_party_vehicle_registration
            if key == "third_party_vehicle_registration"
            else claim.fields.get(key)
        )
        already_filled = existing not in (None, "", [])
        if already_filled:
            if not (is_corr or confirming_tp_plate) or not _is_field_targeted_for_correction(
                key, existing, value, raw_text, pending_field, extracted_count
            ):
                continue

        if key == "third_party_vehicle_registration":
            formatted, valid = normalize_vehicle_number(str(value))
            if not valid or not formatted:
                notes.append("third_party_vehicle_rejected_format")
            else:
                changed = (formatted != claim.third_party_vehicle_registration)
                claim.third_party_involved = True
                claim.third_party_vehicle_skipped = False
                claim.third_party_vehicle_registration = formatted
                claim.fields["third_party"] = f"Yes, other vehicle {formatted}"
                claim.skipped.discard("third_party")
                if changed:
                    claim.third_party_vehicle_registration_confirmed = False
                    claim.confirmed_ids.discard("third_party_vehicle_registration")
                    notes.append("third_party_vehicle_updated")
        elif key == "vehicle_number":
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
        elif key == "third_party":
            _sync_third_party_from_value(claim, value)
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
        if unconfirmed[0] == "third_party_vehicle_registration":
            claim.third_party_vehicle_registration_confirmed = True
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
                    miss_streak: int = 0,
                    language: str | None = None) -> str:
    """What the assistant understood this turn, said before the next question."""
    ui_lang = resolve_explicit_ui_lang(language)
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
            if ui_lang == "ml" and f == "incident_datetime" and claim.accident_date:
                dt_ml = format_human_accident_datetime(
                    claim.accident_date,
                    claim.accident_time,
                    claim.accident_datetime_meta,
                    fallback_text=str(new),
                    lang_bucket="ml",
                )
                new_items.append(f"{FIELD_LABELS_ML['incident_datetime']}: {dt_ml}")
            elif ui_lang == "ml" and f == "anyone_hurt":
                new_items.append("ആർക്കും പരിക്കില്ല" if not new else "പരിക്കുണ്ട്")
            else:
                new_items.append(_ack_item(f, new))
        elif f == "anyone_hurt":
            updated_items.append(_ack_item(f, new))
        elif f == "third_party" and new in ("Yes", "No"):
            updated_items.append(_ack_item(f, new))
        else:
            if ui_lang == "ml" and f == "incident_datetime" and claim.accident_date:
                dt_ml = format_human_accident_datetime(
                    claim.accident_date,
                    claim.accident_time,
                    claim.accident_datetime_meta,
                    fallback_text=str(new),
                    lang_bucket="ml",
                )
                updated_items.append(f"{FIELD_LABELS_ML['incident_datetime']}: {dt_ml}")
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
        sentences.append("സുരക്ഷിതരായതിൽ സന്തോഷം." if ui_lang == "ml" else "Glad you are safe.")
    if new_items == ["no one is hurt"] and not updated_items:
        sentences.append("Understood, no one is hurt.")
    elif ui_lang == "ml" and new_items == ["ആർക്കും പരിക്കില്ല"] and not updated_items:
        sentences.append("ശരി, ആർക്കും പരിക്കില്ലെന്ന് മനസ്സിലായി.")
    elif new_items:
        lead = "രേഖപ്പെടുത്തി" if ui_lang == "ml" else "Got it"
        sentences.append(f"{lead} — {'; '.join(new_items)}.")
    if updated_items:
        lead_u = "തിരുത്തി" if ui_lang == "ml" else "Updated"
        sentences.append(f"{lead_u} — {'; '.join(updated_items)}.")
    if "third_party_vehicle_rejected_confirmation" in notes:
        return (
            "കുഴപ്പമില്ല, മറ്റേ വാഹനത്തിന്റെ രജിസ്ട്രേഷൻ നമ്പർ ശരിയാക്കാം."
            if ui_lang == "ml"
            else "No problem, let's fix the other vehicle registration number."
        )
    for f in ("third_party_vehicle_registration", "policy_number", "vehicle_number"):
        if f"{f}_confirmed" in notes:
            if ui_lang == "ml":
                sentences.append(f"നന്ദി — {FIELD_LABELS_ML.get(f, FIELD_LABELS[f])} സ്ഥിരീകരിച്ചു.")
            else:
                sentences.append(f"Thank you — {FIELD_LABELS[f].lower()} confirmed.")
    if "third_party_vehicle_rejected_format" in notes and not new_items:
        sentences.append(
            "മറ്റേ വാഹനത്തിന്റെ നമ്പർ വ്യക്തമായില്ല. പതുക്കെ വീണ്ടും പറയാമോ, അല്ലെങ്കിൽ അറിയില്ലെങ്കിൽ 'skip' എന്ന് പറയൂ."
            if ui_lang == "ml"
            else "I couldn't clearly understand the other vehicle's registration number. Could you repeat it slowly? For example, KA 05 AB 1234 — or say 'I don't know' if you didn't catch it."
        )
    if "vehicle_number_rejected_format" in notes and not new_items:
        sentences.append("Sorry, that does not look like a valid vehicle "
                         "registration number. " + FIELD_EXAMPLES["vehicle_number"])
    if "policy_number_rejected_format" in notes and not new_items:
        sentences.append("Sorry, that does not look like a valid policy "
                         "number. " + FIELD_EXAMPLES["policy_number"])
    if not sentences and "third_party_vehicle_updated" in notes and claim.third_party_vehicle_registration:
        sentences.append(f"Got it — other vehicle {claim.third_party_vehicle_registration}.")
    if not sentences:
        if ui_lang == "ml":
            sentences.append("ക്ഷമിക്കണം, അത് വ്യക്തമായില്ല. ദയവായി വീണ്ടും വ്യക്തമായി പറയാമോ.")
        else:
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
    "third_party_vehicle_registration": "Please say the other vehicle's registration number, like KA 05 AB 1234 — or say 'I don't know'.",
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
    prompt_language: str | None = None,
) -> tuple[str, list[str]]:
    """Answer an intent and return (agent_text, notes). Never dead-ends and
    never promises approval, amount or fault."""
    notes = [f"intent_{intent}"]
    label = FIELD_LABELS[pending_field].lower() if pending_field else "that"
    p_lang = prompt_language if prompt_language is not None else language
    nxt = claim.next_prompt(language=p_lang)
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
            if f == "third_party_vehicle_registration":
                claim.third_party_vehicle_registration = None
                claim.third_party_vehicle_registration_confirmed = False
                claim.confirmed_ids.discard("third_party_vehicle_registration")
                claim.fields["third_party"] = "Yes"
                return ("No problem — please say the correct registration number "
                        "of the other vehicle, slowly, character by character."), notes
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
        if resolve_explicit_ui_lang(p_lang) == "ml":
            return ("ഞാൻ ധ്വനി (DHWANI) ആണ് — ശബ്ദത്തിലൂടെ മോട്ടോർ ഇൻഷുറൻസ് ക്ലെയിം "
                    f"വിവരങ്ങൾ രേഖപ്പെടുത്തുന്ന ഓട്ടോമേറ്റഡ് അസിസ്റ്റന്റ്. {nxt}"), notes
        return ("I'm DHWANI, an automated assistant that records motor "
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
        return f"{ans} {claim.next_prompt(language=p_lang)}", notes
    if intent in ("dont_know", "skip"):
        if pending_field == "anyone_hurt":
            if resolve_explicit_ui_lang(p_lang) == "ml":
                return ("കുഴപ്പമില്ല — ആർക്കെങ്കിലും പരിക്കേറ്റിട്ടുണ്ടോ എന്ന് ഒന്ന് പരിശോധിക്കൂ. "
                        "ആർക്കെങ്കിലും പരിക്കുണ്ടെങ്കിൽ ആദ്യം 112-ൽ വിളിക്കുക. "
                        "ആർക്കെങ്കിലും പരിക്കുണ്ടോ? അതെ അല്ലെങ്കിൽ ഇല്ല എന്ന് പറയൂ."), notes
            return ("That's okay — please take a moment to check if anyone "
                    "is hurt. If someone is, call 112 first. "
                    "Is anyone hurt, yes or no?"), notes
        if pending_field == "third_party_vehicle_registration":
            claim.third_party_involved = True
            claim.third_party_vehicle_skipped = True
            if not claim.fields.get("third_party") or claim.fields.get("third_party") == "Yes":
                claim.fields["third_party"] = "Yes, vehicle number unknown"
            claim.miss_streak = 0
            notes.append("third_party_vehicle_skipped")
            if resolve_explicit_ui_lang(p_lang) == "ml":
                return (
                    "കുഴപ്പമില്ല — മറ്റൊരു വാഹനം ഉൾപ്പെട്ടിട്ടുണ്ടെന്ന് രേഖപ്പെടുത്തി, "
                    "നമ്പർ ഇപ്പോൾ ഒഴിവാക്കിയിട്ടുണ്ട്. "
                    f"{claim.next_prompt(language=p_lang)}"
                ), notes
            return (
                "No problem at all — I have noted that another vehicle was involved "
                "and skipped the registration number. "
                f"{claim.next_prompt(language=p_lang)}"
            ), notes
        if pending_field is None:
            return ("No problem. " + claim.next_prompt(language=p_lang)), notes
        revisit_stage = pending_field in claim.skipped \
            and not claim.askable_missing()
        if revisit_stage:
            lead = ("No problem, take your time." if intent == "dont_know"
                    else "I understand.")
            return (f"{lead} We still need the {label} before the claim "
                    f"can be submitted. {FIELD_WHERE[pending_field]} "
                    f"You can type it below when you find it. "
                    f"{claim.next_prompt(language=p_lang)}"), notes + ["revisit_pending"]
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
        return f"{lead.strip()} {claim.next_prompt(language=p_lang)}", notes
    if intent == "why":
        why = FIELD_WHY.get(pending_field or "",
                            "Each detail helps the insurer process your claim.")
        return f"{why} {claim.next_prompt(language=p_lang)}", notes
    if intent == "repeat":
        simple = SIMPLE_PROMPTS.get(pending_field or "") if claim.slow_mode else None
        return f"Of course. {simple or claim.next_prompt(language=p_lang)}", notes
    if intent == "help":
        return ("I will ask you a few questions about the accident, one at "
                "a time — just answer in your own words, in any language. "
                "If you don't remember something, say so and we will skip "
                "it and come back later. You can also type below instead "
                f"of speaking. {claim.next_prompt(language=p_lang)}"), notes
    # greeting / smalltalk
    return f"Hello! I hope you are safe. {claim.next_prompt(language=p_lang)}", notes


def partial_id_candidate(text: str, pending_field: str | None) -> str | None:
    """Half-spelled ID fragment ('m', 'em ex') for the pending ID field."""
    if pending_field not in ("policy_number", "vehicle_number"):
        return None
    if _looks_like_prose(text):
        return None
    tokens = re.findall(r"[a-z0-9]+",
                        replace_native_spoken_tokens(text).translate(DEVANAGARI_DIGITS).lower())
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
YES_RE = re.compile(r"^\s*(yes|yeah|yep|haan|ha|ji haan|correct|athe|shari|undu)\b|हाँ|അതെ|ശരി|ഉണ്ട്", re.I)
NO_RE = re.compile(r"^\s*(no|nope|nahi|nahin|not really|alla|illa)\b|नहीं|അല്ല|ഇല്ല", re.I)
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

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
MONTH_ALT = "|".join(sorted(MONTH_MAP, key=len, reverse=True))
WEEKDAY_MAP = {
    "monday": 0, "somvar": 0, "thingal": 0,
    "tuesday": 1, "mangalvar": 1, "chovva": 1,
    "wednesday": 2, "budhvar": 2, "budhan": 2,
    "thursday": 3, "guruvar": 3, "vyazham": 3,
    "friday": 4, "shukravar": 4, "velli": 4,
    "saturday": 5, "shanivar": 5, "shani": 5,
    "sunday": 6, "ravivar": 6, "njayar": 6,
}
WEEKDAY_ALT = "|".join(sorted(WEEKDAY_MAP, key=len, reverse=True))
COUNT_WORDS = {
    "a": 1, "an": 1, "one": 1, "ek": 1, "onnu": 1,
    "two": 2, "do": 2, "randu": 2,
    "three": 3, "teen": 3, "moonnu": 3,
    "four": 4, "chaar": 4, "char": 4, "naalu": 4,
    "five": 5, "paanch": 5, "panch": 5, "anju": 5,
    "six": 6, "chhe": 6, "aaru": 6,
    "seven": 7, "saat": 7, "ezhu": 7,
    "eight": 8, "aath": 8, "ettu": 8,
    "nine": 9, "nau": 9, "onpathu": 9,
    "ten": 10, "das": 10, "pathu": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "pandrah": 15, "twenty": 20, "bees": 20, "thirty": 30,
}
COUNT_ALT = "|".join(sorted(COUNT_WORDS, key=len, reverse=True))
EXTRA_MIN_WORDS = {
    **MINUTE_WORDS,
    **{k: v for k, v in COUNT_WORDS.items() if isinstance(v, int) and 1 <= v <= 30},
}


def _ordinal(n: int) -> str:
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    return f"{n}{['th', 'st', 'nd', 'rd', 'th'][min(n % 10, 4)]}"


def format_human_accident_datetime(
    accident_date: str | None,
    accident_time: str | None,
    meta: dict | None = None,
    fallback_text: str | None = None,
    lang_bucket: str = "en",
) -> str:
    """Human-friendly date and time string for read-back confirmation."""
    m = meta or {}
    if lang_bucket in ("ml", "hi") and (accident_date or accident_time or m.get("time_period")):
        date_part = format_localized_date(accident_date, lang_bucket) if accident_date else ""
        time_part = format_localized_time(accident_time, m, lang_bucket)
        if date_part and time_part:
            return f"{date_part}, {time_part}"
        if date_part:
            return date_part
        if time_part:
            return time_part
    date_part = ""
    if accident_date:
        try:
            dt_obj = date.fromisoformat(accident_date)
            date_part = f"{_ordinal(dt_obj.day)} {dt_obj.strftime('%B %Y')}"
        except ValueError:
            date_part = accident_date
    time_part = ""
    if accident_time and re.fullmatch(r"\d{2}:\d{2}", accident_time):
        hh, mm = map(int, accident_time.split(":"))
        suffix = "AM" if hh < 12 else "PM"
        h12 = hh % 12 or 12
        clock_str = f"{h12}:{mm:02d} {suffix}"
        time_part = (
            f"at approximately {clock_str}"
            if m.get("time_is_approximate")
            else f"at {clock_str}"
        )
    elif m.get("time_period"):
        time_part = f"in the {m['time_period']} (approx)"
    if date_part and time_part:
        return f"{date_part}, {time_part}"
    if date_part:
        return date_part
    if time_part:
        return time_part
    return str(fallback_text or "")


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
    # Noon / Midnight special anchors
    if re.search(r"\b(?:around\s+)?midnight\b", low):
        return 0, 0, "am"
    if re.search(r"\b(?:around\s+)?noon\b|\bmidday\b", low):
        return 12, 0, "pm"
    # N minutes past/to H (e.g., "10 minutes past 4", "ten minutes past four")
    m = re.search(
        rf"\b(\d{{1,2}}|{COUNT_ALT})\s+(?:minutes?|mins?)\s+(past|to)\s+"
        rf"([a-z]+|\d{{1,2}})\b",
        low,
    )
    if m and (m.group(3) in HOUR_WORDS or m.group(3).isdigit()):
        mins = int(m.group(1)) if m.group(1).isdigit() else EXTRA_MIN_WORDS.get(m.group(1))
        h = HOUR_WORDS.get(m.group(3)) or int(m.group(3))
        if mins is not None and 0 <= mins <= 59 and 1 <= h <= 23:
            if m.group(2) == "to":
                h, mins = (h - 1 or 12), 60 - mins
            mer = re.search(rf"\b{MERIDIEM_RE}\b", low)
            return h, mins, _meridiem(mer.group(1) if mer else None, None)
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
    # Digit hour only: "10 am", "10 aam", "10 baje", "10 o clock", "3 PM in the evening", "2 in the afternoon".
    m = re.search(
        rf"\b(\d{{1,2}})\s*(?:o\s?clock|baje|mani|(?:in\s+the\s+|at\s+)?{MERIDIEM_RE})\b",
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


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _resolve_month_day_no_year(
    month: int,
    day: int,
    expr: str,
    today: date,
    lang_bucket: str = "en",
) -> tuple[str | None, str | None, str | None, dict | None]:
    """Resolve Month+Day without year only if unambiguous vs today."""
    if day < 1 or day > 31 or (month in (4, 6, 9, 11) and day > 30) or (month == 2 and day > 29):
        clar = (
            f"{expr} എന്നത് ശരിയായ തീയതിയല്ല. ദയവായി ശരിയായ തീയതി പറയാമോ?"
            if lang_bucket == "ml"
            else f"{expr} is not a valid calendar date. Could you check the date and say it again?"
        )
        return None, "invalid_date", clar, None
    cand_this = _safe_date(today.year, month, day)
    cand_prev = _safe_date(today.year - 1, month, day)
    if cand_this is None and cand_prev is not None:
        return cand_prev.isoformat(), None, None, None
    if cand_this is None:
        clar = (
            f"{expr} എന്നത് ശരിയായ തീയതിയല്ല. ദയവായി ശരിയായ തീയതി പറയാമോ?"
            if lang_bucket == "ml"
            else f"{expr} is not a valid calendar date. Could you check the date and say it again?"
        )
        return None, "invalid_date", clar, None
    if cand_this > today:
        # Future calendar day in the current year cannot be a past accident.
        return (
            cand_prev.isoformat() if cand_prev else None,
            None,
            None,
            None,
        )
    if (today - cand_this).days <= 60:
        return cand_this.isoformat(), None, None, None
    if lang_bucket == "ml":
        m_yr_this = format_localized_month_year(month, today.year, "ml")
        m_yr_prev = format_localized_month_year(month, today.year - 1, "ml")
        clar = f"അത് ഈ വർഷത്തെ ({m_yr_this}) ആണോ, അതോ കഴിഞ്ഞ വർഷത്തെ ({m_yr_prev}) ആണോ?"
    else:
        clar = f"Was that {expr} this year ({today.year}) or last year ({today.year - 1})?"
    return (
        None,
        "ambiguous_year",
        clar,
        {"month": month, "day": day},
    )


def _detect_time_contradiction(low: str) -> str | None:
    has_am = bool(re.search(r"\b(?:a\.?\s?m\.?|aam|aa\s?m|eh\s?em|e\s?em)\b", low))
    has_pm = bool(re.search(r"\b(?:p\.?\s?m\.?|pee\s?em|p\s?em)\b", low))
    has_morning = bool(re.search(r"\b(?:morning|early morning|subah|ravile)\b", low))
    has_aft_eve = bool(
        re.search(r"\b(?:afternoon|evening|late evening|shaam|sham|vaikunneram|dopahar)\b", low)
    )
    if has_am and has_pm:
        return "You mentioned both AM and PM — could you confirm whether it was morning or afternoon/evening?"
    if has_am and has_aft_eve:
        hm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:a\.?\s?m\.?|aam)\b", low)
        if hm:
            h_txt = f"{hm.group(1)}:{hm.group(2) or '00'}"
            return f"Just to check — you said {h_txt} AM in the afternoon/evening. Did it happen at {h_txt} AM or {h_txt} PM?"
        return "Just to check — you mentioned AM together with afternoon/evening. Was it in the morning (AM) or afternoon/evening (PM)?"
    if has_pm and has_morning:
        hm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:p\.?\s?m\.?|pee\s?em)\b", low)
        if hm:
            h_txt = f"{hm.group(1)}:{hm.group(2) or '00'}"
            return f"Just to check — you said {h_txt} PM in the morning. Did it happen at {h_txt} AM or {h_txt} PM?"
        return "Just to check — you mentioned PM together with morning. Was it in the morning (AM) or evening (PM)?"
    return None


def _detect_time_period(low: str) -> str | None:
    for pat, label in (
        (r"\bearly\s+morning\b", "early morning"),
        (r"\blate\s+evening\b", "late evening"),
        (r"\blate\s+night\b", "late night"),
        (r"\bmidnight\b", "midnight"),
        (r"\bmorning\b|\bsubah\b|\bravile\b", "morning"),
        (r"\bafternoon\b|\bdopahar\b|\buchaykku\b", "afternoon"),
        (r"\bevening\b|\bshaam\b|\bsham\b|\bvaikunneram\b", "evening"),
        (r"\bnight\b|\braat\b|\brathri\b|\blast\s+night\b", "night"),
    ):
        if re.search(pat, low):
            return label
    return None


def _invalid_date_result(expr: str, span: tuple[int, int] | None, lang_bucket: str) -> dict:
    clar = (
        f"{expr} എന്നത് കലണ്ടറിൽ ശരിയായ തീയതിയല്ല. ദയവായി ശരിയായ തീയതി പറയാമോ?"
        if lang_bucket == "ml"
        else f"{expr} is not a valid calendar date. Could you check the day, month, and year and tell me again?"
    )
    return {
        "accident_date": None,
        "date_expression": expr,
        "date_is_relative": False,
        "status": "invalid_date",
        "clarification": clar,
        "span": span,
        "ambig_meta": None,
    }


def _date_result_ok(dt_obj: date, expr: str, span: tuple[int, int] | None, rel: bool = False) -> dict:
    return {
        "accident_date": dt_obj.isoformat(),
        "date_expression": expr,
        "date_is_relative": rel,
        "status": None,
        "clarification": None,
        "span": span,
        "ambig_meta": {
            "date_components": {
                "year": dt_obj.year,
                "month": dt_obj.month,
                "month_name": CANONICAL_MONTH_NAMES[dt_obj.month],
                "day": dt_obj.day,
            }
        },
    }


def _parse_date_structured(
    t: str,
    today: date,
    date_order: str = DEFAULT_DATE_ORDER,
    prior_partial: dict | None = None,
    lang_bucket: str = "en",
) -> dict:
    """Resolve explicit, relative, or ambiguous/broad calendar dates against `today`."""
    low = t.lower()

    # 0) Follow-ups for ambiguous year ("this year", "last year", "2025")
    if prior_partial and prior_partial.get("status") == "ambiguous_year":
        pm, pd = prior_partial.get("month"), prior_partial.get("day")
        if pm and pd:
            chosen_year = None
            ym = re.search(r"\b(19\d{2}|20\d{2})\b", low)
            if ym:
                chosen_year = int(ym.group(1))
            elif re.search(r"\b(last\s+year|previous\s+year|pichle\s+saal|karanja\s+varsham)\b", low):
                chosen_year = today.year - 1
            elif re.search(r"\b(this\s+year|current\s+year|is\s+saal|ee\s+varsham)\b", low):
                chosen_year = today.year
            if chosen_year:
                resolved = _safe_date(chosen_year, int(pm), int(pd))
                if resolved:
                    return _date_result_ok(
                        resolved,
                        f"{prior_partial.get('date_expression', '')} ({chosen_year})".strip(),
                        None,
                    )
                return _invalid_date_result(
                    f"{CANONICAL_MONTH_NAMES[int(pm)]} {pd}, {chosen_year}",
                    None,
                    lang_bucket,
                )

    # 0b) Follow-up day for Month+Year partial (e.g. after "January 2024" -> "5th")
    if prior_partial and prior_partial.get("partial_month") and prior_partial.get("partial_year"):
        pm = int(prior_partial["partial_month"])
        py = int(prior_partial["partial_year"])
        # Only interpret as day reply if the utterance itself has no month/relative keyword
        if not re.search(rf"\b({MONTH_ALT})\b", low) and not re.search(
            r"\b(today|yesterday|day\s+before|days?\s+ago|weeks?\s+ago)\b", low
        ):
            m_day_only = re.search(r"^\s*(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\b", low)
            if m_day_only:
                d_val = int(m_day_only.group(1))
                resolved = _safe_date(py, pm, d_val)
                if resolved:
                    return _date_result_ok(resolved, m_day_only.group(0).strip(), m_day_only.span())
                return _invalid_date_result(
                    f"{d_val} {CANONICAL_MONTH_NAMES[pm]} {py}",
                    m_day_only.span(),
                    lang_bucket,
                )

    # 1) Broad / non-specific date expressions (do not invent a day)
    m_broad_month = re.search(
        rf"\b(?:(?:around\s+)?the\s+)?(beginning|start|middle|mid|end)\s+of\s+({MONTH_ALT})\b"
        rf"|\b(?:early|mid|late)\s+({MONTH_ALT})\b",
        low,
    )
    if m_broad_month:
        mon_tok = m_broad_month.group(2) or m_broad_month.group(3)
        m_num = MONTH_MAP[mon_tok.lower()]
        clar = (
            f"{format_localized_month_year(m_num, None, 'ml')}-ൽ കൃത്യമായി ഏത് തീയതിയിലാണ് അപകടം നടന്നത്?"
            if lang_bucket == "ml"
            else f"Which exact date or day in {mon_tok.title()} did the accident happen?"
        )
        return {
            "accident_date": None,
            "date_expression": t[m_broad_month.start():m_broad_month.end()].strip(),
            "date_is_relative": False,
            "status": "broad_date",
            "clarification": clar,
            "span": m_broad_month.span(),
            "ambig_meta": None,
        }
    m_weekend = re.search(r"\b(last\s+weekend|this\s+weekend|pichle\s+weekend)\b", low)
    if m_weekend:
        clar = (
            "ശനിയാഴ്ചയാണോ ഞായറാഴ്ചയാണോ അപകടം നടന്നത്?"
            if lang_bucket == "ml"
            else "You mentioned the weekend — did the accident happen on Saturday or Sunday?"
        )
        return {
            "accident_date": None,
            "date_expression": m_weekend.group(0),
            "date_is_relative": True,
            "status": "broad_date",
            "clarification": clar,
            "span": m_weekend.span(),
            "ambig_meta": None,
        }
    m_broad_rel = re.search(
        r"\b(last\s+month|pichle\s+mahine|kazhinja\s+maasam|last\s+year|few\s+months?\s+ago)\b",
        low,
    )
    if m_broad_rel:
        clar = (
            "അപകടം നടന്ന കൃത്യമായ തീയതി പറയാമോ?"
            if lang_bucket == "ml"
            else f"Could you tell me the specific date or day ({m_broad_rel.group(0)}) when the accident happened?"
        )
        return {
            "accident_date": None,
            "date_expression": m_broad_rel.group(0),
            "date_is_relative": True,
            "status": "broad_date",
            "clarification": clar,
            "span": m_broad_rel.span(),
            "ambig_meta": None,
        }
    m_last_week = re.search(r"\b(last\s+week|pichle\s+hafte|kazhinja\s+aazhcha)\b", low)
    if m_last_week:
        clar = (
            "കഴിഞ്ഞ ആഴ്ച ഏത് ദിവസമാണ് അപകടം നടന്നത്?"
            if lang_bucket == "ml"
            else "Which day last week did the accident happen?"
        )
        return {
            "accident_date": None,
            "date_expression": m_last_week.group(0),
            "date_is_relative": True,
            "status": "broad_date",
            "clarification": clar,
            "span": m_last_week.span(),
            "ambig_meta": None,
        }

    # 2) Explicit ISO date YYYY-MM-DD
    m_iso = re.search(r"\b(19\d{2}|20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m_iso:
        dt_obj = _safe_date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        if dt_obj:
            return _date_result_ok(dt_obj, m_iso.group(0), m_iso.span())
        return _invalid_date_result(m_iso.group(0), m_iso.span(), lang_bucket)

    # 3a) Explicit Year + Month + Day ("2024 January 5" — very common in Malayalam: "2024 ജനുവരി 5")
    m_ymd = re.search(
        rf"\b(19\d{{2}}|20\d{{2}})[,\s]+({MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
        t,
        re.I,
    )
    if m_ymd:
        y_num = int(m_ymd.group(1))
        m_num = MONTH_MAP[m_ymd.group(2).lower()]
        d_num = int(m_ymd.group(3))
        dt_obj = _safe_date(y_num, m_num, d_num)
        if dt_obj:
            return _date_result_ok(dt_obj, m_ymd.group(0).strip(), m_ymd.span())
        return _invalid_date_result(m_ymd.group(0).strip(), m_ymd.span(), lang_bucket)

    # 3b) Day + Month + [Year] ("5 January 2024", "5th of January 2024", "32 January 2024", "5th January")
    m_dm = re.search(
        rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH_ALT})(?:,?\s+(19\d{{2}}|20\d{{2}}))?\b",
        t,
        re.I,
    )
    if m_dm:
        d_num = int(m_dm.group(1))
        m_num = MONTH_MAP[m_dm.group(2).lower()]
        y_str = m_dm.group(3)
        if y_str:
            dt_obj = _safe_date(int(y_str), m_num, d_num)
            if dt_obj:
                return _date_result_ok(dt_obj, m_dm.group(0).strip(), m_dm.span())
            return _invalid_date_result(m_dm.group(0).strip(), m_dm.span(), lang_bucket)
        iso, st, clar, meta = _resolve_month_day_no_year(
            m_num, d_num, m_dm.group(0).strip(), today, lang_bucket=lang_bucket
        )
        if st == "invalid_date":
            return _invalid_date_result(m_dm.group(0).strip(), m_dm.span(), lang_bucket)
        if iso or st:
            return {
                "accident_date": iso,
                "date_expression": m_dm.group(0).strip(),
                "date_is_relative": False,
                "status": st,
                "clarification": clar,
                "span": m_dm.span(),
                "ambig_meta": meta,
            }

    # 3c) Month + Day + [Year] ("January 5, 2024", "January 5th")
    m_md = re.search(
        rf"\b({MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(19\d{{2}}|20\d{{2}}))?\b",
        t,
        re.I,
    )
    if m_md:
        m_num = MONTH_MAP[m_md.group(1).lower()]
        d_num = int(m_md.group(2))
        y_str = m_md.group(3)
        if y_str:
            dt_obj = _safe_date(int(y_str), m_num, d_num)
            if dt_obj:
                return _date_result_ok(dt_obj, m_md.group(0).strip(), m_md.span())
            return _invalid_date_result(m_md.group(0).strip(), m_md.span(), lang_bucket)
        iso, st, clar, meta = _resolve_month_day_no_year(
            m_num, d_num, m_md.group(0).strip(), today, lang_bucket=lang_bucket
        )
        if st == "invalid_date":
            return _invalid_date_result(m_md.group(0).strip(), m_md.span(), lang_bucket)
        if iso or st:
            return {
                "accident_date": iso,
                "date_expression": m_md.group(0).strip(),
                "date_is_relative": False,
                "status": st,
                "clarification": clar,
                "span": m_md.span(),
                "ambig_meta": meta,
            }

    # 3d) Month + Year without day ("January 2024", "2024 ജനുവരി"): retain month & year, ask exact day
    m_my = re.search(
        rf"\b(?:(19\d{{2}}|20\d{{2}})\s+({MONTH_ALT})|({MONTH_ALT}),?\s+(19\d{{2}}|20\d{{2}}))\b",
        t,
        re.I,
    )
    if m_my:
        y_val = int(m_my.group(1) or m_my.group(4))
        mon_tok = (m_my.group(2) or m_my.group(3)).lower()
        m_num = MONTH_MAP[mon_tok]
        loc_my = format_localized_month_year(m_num, y_val, lang_bucket)
        clar = (
            f"{loc_my}-ൽ ഏത് തീയതിയിലാണ് അപകടം നടന്നത്?"
            if lang_bucket == "ml"
            else f"Got it — {loc_my}. Which exact date or day in {loc_my} did the accident happen?"
        )
        return {
            "accident_date": None,
            "date_expression": m_my.group(0).strip(),
            "date_is_relative": False,
            "status": "broad_date",
            "clarification": clar,
            "span": m_my.span(),
            "ambig_meta": {"partial_month": m_num, "partial_year": y_val},
        }

    # 4) Numeric DD/MM/YYYY or DD/MM (using configured Indian DMY format by default)
    m_num_dt = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m_num_dt:
        a, b = int(m_num_dt.group(1)), int(m_num_dt.group(2))
        y_raw = m_num_dt.group(3)
        if date_order == "MDY":
            m_num, d_num = (a, b) if 1 <= a <= 12 and 1 <= b <= 31 else (b, a)
        else:
            d_num, m_num = (a, b) if 1 <= b <= 12 and 1 <= a <= 31 else (b, a)
        if 1 <= m_num <= 12 and 1 <= d_num <= 31:
            if y_raw:
                yr = int(y_raw)
                if yr < 100:
                    yr += 2000
                dt_obj = _safe_date(yr, m_num, d_num)
                if dt_obj:
                    return _date_result_ok(dt_obj, m_num_dt.group(0), m_num_dt.span())
                return _invalid_date_result(m_num_dt.group(0), m_num_dt.span(), lang_bucket)
            iso, st, clar, meta = _resolve_month_day_no_year(
                m_num, d_num, m_num_dt.group(0), today, lang_bucket=lang_bucket
            )
            if st == "invalid_date":
                return _invalid_date_result(m_num_dt.group(0), m_num_dt.span(), lang_bucket)
            if iso or st:
                return {
                    "accident_date": iso,
                    "date_expression": m_num_dt.group(0),
                    "date_is_relative": False,
                    "status": st,
                    "clarification": clar,
                    "span": m_num_dt.span(),
                    "ambig_meta": meta,
                }
        elif y_raw:
            return _invalid_date_result(m_num_dt.group(0), m_num_dt.span(), lang_bucket)

    # 5) Relative numeric / word offsets ("10 days ago", "2 days ago", "one week ago", "do din pehle")
    m_days_ago = re.search(
        rf"\b(\d{{1,3}}|{COUNT_ALT})\s+(?:days?|din|divasam)\s+(?:ago|back|before|pehle|munpu|munne)\b",
        low,
    )
    if m_days_ago:
        n = int(m_days_ago.group(1)) if m_days_ago.group(1).isdigit() else COUNT_WORDS.get(m_days_ago.group(1), 0)
        if n > 0:
            return {
                "accident_date": (today - timedelta(days=n)).isoformat(),
                "date_expression": t[m_days_ago.start():m_days_ago.end()].strip(),
                "date_is_relative": True,
                "status": None,
                "clarification": None,
                "span": m_days_ago.span(),
                "ambig_meta": None,
            }

    m_weeks_ago = re.search(
        rf"\b(\d{{1,2}}|{COUNT_ALT})\s+(?:weeks?|hafta|hafte|aazhcha)\s+(?:ago|back|before|pehle|munpu|munne)\b",
        low,
    )
    if m_weeks_ago:
        n = int(m_weeks_ago.group(1)) if m_weeks_ago.group(1).isdigit() else COUNT_WORDS.get(m_weeks_ago.group(1), 0)
        if n > 0:
            return {
                "accident_date": (today - timedelta(days=7 * n)).isoformat(),
                "date_expression": t[m_weeks_ago.start():m_weeks_ago.end()].strip(),
                "date_is_relative": True,
                "status": None,
                "clarification": None,
                "span": m_weeks_ago.span(),
                "ambig_meta": None,
            }

    # 6) Named weekday ("last Sunday", "last Friday", "Monday"): strictly past occurrence
    # Documented rule: most recent past weekday -> (today.weekday() - target) % 7 or 7
    m_wd = re.search(rf"\b(?:(?:last|this\s+past|previous|on|pichle|karanja)\s+)?({WEEKDAY_ALT})\b", low)
    if m_wd:
        wd = WEEKDAY_MAP[m_wd.group(1)]
        days_back = (today.weekday() - wd) % 7 or 7
        return {
            "accident_date": (today - timedelta(days=days_back)).isoformat(),
            "date_expression": t[m_wd.start():m_wd.end()].strip(),
            "date_is_relative": True,
            "status": None,
            "clarification": None,
            "span": m_wd.span(),
            "ambig_meta": None,
        }

    # 7) Day-before-yesterday / yesterday / today (English, Hindi, Malayalam)
    m_dby = re.search(r"\b(day\s+before\s+yesterday|parso|mininjaannu)\b|परसों", low)
    if m_dby:
        return {
            "accident_date": (today - timedelta(days=2)).isoformat(),
            "date_expression": m_dby.group(0),
            "date_is_relative": True,
            "status": None,
            "clarification": None,
            "span": m_dby.span(),
            "ambig_meta": None,
        }

    m_yest = re.search(
        r"\b(yesterday|last\s+night|kal\s+raat|kal\s+shaam|kal\s+subah|kal|innale(?:\s+(?:ravile|vaikunneram|rathri))?)\b|कल|ഇന്നലെ",
        low,
    )
    if m_yest:
        return {
            "accident_date": (today - timedelta(days=1)).isoformat(),
            "date_expression": m_yest.group(0),
            "date_is_relative": True,
            "status": None,
            "clarification": None,
            "span": m_yest.span(),
            "ambig_meta": None,
        }

    m_today = re.search(
        r"\b(today|this\s+morning|this\s+afternoon|this\s+evening|tonight|just\s+now|"
        r"few\s+minutes\s+ago|few\s+hours\s+ago|an\s+hour\s+ago|half\s+an\s+hour\s+ago|"
        r"aaj(?:\s+(?:subah|shaam))?|abhi\s+abhi|innu(?:\s+(?:ravile|vaikunneram))?)\b|आज|ഇന്ന്",
        low,
    )
    if m_today:
        return {
            "accident_date": today.isoformat(),
            "date_expression": m_today.group(0),
            "date_is_relative": True,
            "status": None,
            "clarification": None,
            "span": m_today.span(),
            "ambig_meta": None,
        }

    return {
        "accident_date": None,
        "date_expression": None,
        "date_is_relative": False,
        "status": None,
        "clarification": None,
        "span": None,
        "ambig_meta": None,
    }


def parse_accident_datetime(
    text: str,
    pending_field: str | None = None,
    reference_dt: datetime | None = None,
    date_order: str = DEFAULT_DATE_ORDER,
    prior_partial: dict | None = None,
    language: str = "en-IN",
) -> dict[str, Any]:
    """Structured natural-language accident date & time extraction in Asia/Kolkata."""
    now_ist = get_reference_now(reference_dt)
    today = now_ist.date()
    ui_lang = resolve_explicit_ui_lang(language)
    norm_info = normalize_datetime_text(text or "", language=language)
    t = norm_info["normalized_expression"]
    low = t.lower()

    date_res = _parse_date_structured(
        t, today, date_order=date_order, prior_partial=prior_partial, lang_bucket=ui_lang
    )
    span = date_res.get("span")
    time_source = f"{t[:span[0]]} {t[span[1]:]}".strip() if span else t
    time_source_low = time_source.lower()

    contradiction = _detect_time_contradiction(time_source_low or low)
    period = _detect_time_period(time_source_low or low)
    approx = bool(
        re.search(r"\b(around|about|approx|approximately|nearly|roughly|lagbhag|kareeb|midnight)\b", low)
    )

    accident_time: str | None = None
    time_expr: str | None = None
    if not contradiction:
        parsed_time = _parse_spoken_time(time_source)
        if parsed_time:
            h, minute, mer = parsed_time
            if not mer and period in ("morning", "early morning"):
                mer = "am"
            elif not mer and period in ("afternoon", "evening", "late evening", "night", "late night"):
                mer = "pm"
            if mer == "pm" and 1 <= h <= 11:
                h24 = h + 12
            elif mer == "am" and h == 12:
                h24 = 0
            else:
                h24 = h
            accident_time = f"{h24:02d}:{minute:02d}"
            time_expr = time_source.strip() or t
        elif period:
            # Coarse period only (e.g., "yesterday evening", "early morning", "late evening")
            approx = True
            time_expr = time_source.strip() or period

    # Merge any partial context preserved from previous clarifying turns
    acc_date = date_res["accident_date"]
    date_expr = date_res["date_expression"]
    date_rel = date_res["date_is_relative"]
    if prior_partial:
        if not acc_date and prior_partial.get("accident_date") and date_res.get("status") not in (
            "ambiguous_year", "broad_date", "invalid_date"
        ):
            acc_date = prior_partial["accident_date"]
            date_expr = date_expr or prior_partial.get("date_expression")
            date_rel = bool(prior_partial.get("date_is_relative"))
        if not accident_time and prior_partial.get("accident_time") and not contradiction:
            accident_time = prior_partial["accident_time"]
            approx = approx or bool(prior_partial.get("time_is_approximate"))
            time_expr = time_expr or prior_partial.get("time_expression")
        if not period and prior_partial.get("time_period"):
            period = prior_partial["time_period"]

    status = "none"
    clarification = date_res.get("clarification")
    if contradiction:
        status = "contradictory_time"
        clarification = contradiction
        accident_time = None
    elif date_res.get("status") in ("invalid_date", "ambiguous_year", "broad_date"):
        status = date_res["status"]
    elif acc_date and accident_time:
        status = "complete"
    elif acc_date and not accident_time:
        status = "needs_time"
        if ui_lang == "ml":
            ml_date = format_localized_date(acc_date, "ml")
            ml_period = format_localized_time(None, {"time_period": period}, "ml") if period else ""
            if ml_period:
                clarification = (
                    f"{ml_date} ({ml_period}) എന്നാണോ ഉദ്ദേശിച്ചത്? "
                    "ശരിയാണെങ്കിൽ അപകടം ഏകദേശം എത്ര മണിക്കാണ് നടന്നത് എന്ന് പറയാമോ?"
                )
            else:
                clarification = (
                    f"{ml_date} എന്നാണോ ഉദ്ദേശിച്ചത്? "
                    "ശരിയാണെങ്കിൽ അപകടം ഏകദേശം എത്ര മണിക്കാണ് നടന്നത് എന്ന് പറയാമോ?"
                )
        else:
            human_d = format_human_accident_datetime(acc_date, None)
            clarification = (
                f"Got it — {human_d} ({period}). Around what time did it happen?"
                if period
                else f"Got it — {human_d}. Around what time did the accident happen?"
            )
    elif accident_time and not acc_date:
        status = "needs_date"
        if ui_lang == "ml":
            ml_time = format_localized_time(accident_time, {"time_is_approximate": approx}, "ml")
            clarification = f"സമയം {ml_time} ആണെന്ന് മനസ്സിലായി. അപകടം നടന്ന തീയതി കൂടി പറയാമോ?"
        else:
            human_t = format_human_accident_datetime(
                None, accident_time, {"time_is_approximate": approx}
            )
            clarification = f"I understood the time {human_t}. Could you confirm the accident date?"
    elif period and not acc_date and not accident_time:
        status = "needs_date"
        if ui_lang == "ml":
            ml_period = format_localized_time(None, {"time_period": period}, "ml")
            clarification = f"{ml_period} സമയത്താണെന്ന് മനസ്സിലായി. ഏത് തീയതിയിലാണ്, ഏകദേശം എത്ര മണിക്കാണ് നടന്നത്?"
        else:
            clarification = f"I understood it was in the {period}. Could you tell me which date and approximate time it happened?"

    date_components = (date_res.get("ambig_meta") or {}).get("date_components")
    if acc_date and not date_components:
        try:
            d_obj = date.fromisoformat(acc_date)
            date_components = {
                "year": d_obj.year,
                "month": d_obj.month,
                "month_name": CANONICAL_MONTH_NAMES[d_obj.month],
                "day": d_obj.day,
            }
        except ValueError:
            pass

    meta_out: dict[str, Any] = {
        "accident_date": acc_date,
        "accident_time": accident_time,
        "original_transcript": norm_info["original_transcript"],
        "normalized_expression": norm_info["normalized_expression"],
        "date_components": date_components,
        "date_expression": date_expr,
        "time_expression": time_expr,
        "date_is_relative": date_rel,
        "time_is_approximate": bool(approx or (period and not accident_time)),
        "time_period": period,
        "timezone": DEFAULT_TIMEZONE,
        "reference_date": today.isoformat(),
        "status": status,
        "clarification": clarification,
    }
    if date_res.get("ambig_meta"):
        for k, v in date_res["ambig_meta"].items():
            if k != "date_components":
                meta_out[k] = v
    return meta_out


def _deterministic_datetime(
    text: str,
    pending_field: str | None,
    reference_dt: datetime | None = None,
) -> str | None:
    t = normalize_datetime_text(text or "")["normalized_expression"]
    low = t.lower()
    # Respect genuinely contradictory meridiem phrases (do not auto-accept as valid time)
    if _detect_time_contradiction(low):
        return None
    day = next((d for d in sorted(DAY_PHRASES, key=len, reverse=True)
                if re.search(rf"\b{re.escape(d)}\b", low)), None)
    approx = bool(re.search(r"\b(around|about|approx|approximately|"
                            r"lagbhag|kareeb)\b", low))
    # Explicit calendar dates (YYYY-MM-DD, DD/MM, YYYY Month DD, DD Month YYYY, Month DD YYYY)
    m = re.search(r"\b(19\d{2}|20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if not m:
        m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
        if m:
            d1, d2 = int(m.group(1)), int(m.group(2))
            if not ((1 <= d1 <= 31 and 1 <= d2 <= 12) or (1 <= d1 <= 12 and 1 <= d2 <= 31)):
                m = None
    if not m:
        m = re.search(
            rf"\b(19\d{{2}}|20\d{{2}})[,\s]+(?:{MONTH_ALT})\s+\d{{1,2}}(?:st|nd|rd|th)?\b",
            t, re.I)
    if not m:
        m = re.search(
            rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{MONTH_ALT})"
            r"(?:,?\s+\d{2,4})?\b", t, re.I)
    if not m:
        m = re.search(
            rf"\b(?:{MONTH_ALT})\s+"
            r"\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?\b", t, re.I)
    if m:
        base = m.group(0).strip()
        rest_t = f"{t[:m.start()]} {t[m.end():]}"
        rest_time = _parse_spoken_time(rest_t)
        if rest_time:
            h, minute, mer = rest_time
            if not mer:
                cue = re.search(
                    r"\b(morning|evening|night|afternoon|subah|ravile|"
                    r"shaam|sham|vaikunneram|raat|rathri)\b", rest_t.lower())
                mer = _meridiem(cue.group(1) if cue else None, day)
            return f"{base} {'around ' if approx else ''}{h}:{minute:02d}" \
                   f"{' ' + mer if mer else ''}"
        return base

    # Relative day/week offsets ("10 days ago", "1 week ago", "last Sunday")
    now_ist = get_reference_now(reference_dt)
    rel_date = _parse_date_structured(t, now_ist.date())
    if rel_date["accident_date"] and rel_date["span"] and rel_date["date_expression"]:
        sp = rel_date["span"]
        rest_t = f"{t[:sp[0]]} {t[sp[1]:]}"
        rest_time = _parse_spoken_time(rest_t)
        expr_clean = rel_date["date_expression"].strip()
        if rest_time:
            h, minute, mer = rest_time
            if not mer:
                cue = re.search(
                    r"\b(morning|evening|night|afternoon|subah|ravile|"
                    r"shaam|sham|vaikunneram|raat|rathri)\b", rest_t.lower())
                mer = _meridiem(cue.group(1) if cue else None, day)
            parts = [day or expr_clean]
            if approx:
                parts.append("around")
            parts.append(f"{h}:{minute:02d}" + (f" {mer}" if mer else ""))
            return " ".join(parts)
        if not day:
            return expr_clean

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
    r"\b(?:i|im|i'm|my|me|we|you|is|are|was|were|am|have|has|had|do|does|did|"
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
    # Never mistake a standalone vehicle plate or policy number for a place name.
    if PLATE_IN_TEXT.fullmatch(t) or BH_PLATE_RE.fullmatch(re.sub(r"[\s-]+", "", t).upper()):
        return None
    if bare_id_candidate(t) and (normalize_vehicle_number(t)[1] or normalize_policy_number(t)[1]):
        return None
    # Strip leading non-place filler ("it happened at MG Road").
    t_clean = re.sub(r"\b(?:happened|occurred|took place|it was|was)\b", " ", t, flags=re.I)
    t_clean = re.sub(r"\s+", " ", t_clean).strip(" ,.-")

    if pending_field != "incident_datetime":
        for pm in _LOC_PREP_RE.finditer(t_clean):
            cand = pm.group(1).strip(" ,.-")
            # "at 4:00 pm near Kaloor" — the time is not the place; keep
            # scanning for the real location phrase after it.
            if re.match(r"\d", cand) or re.search(
                    r"\b(am|pm|aam|pee em|baje|o'clock)\b", cand, re.I):
                continue
            if cand.lower() not in ("the", "a", "an", "morning", "evening", "night",
                                    "afternoon") and not _NON_LOCATION_WORD_RE.search(cand):
                if cand.lower().startswith("the "):
                    return pm.group(0).strip(" ,.-")
                return cand

    for lm in _LANDMARK_RE.finditer(t_clean):
        cand = lm.group(0).strip(" ,.-")
        # Trim leading time/filler words the greedy match may swallow
        # ("10:30 am near MG Road" -> "MG Road").
        for _ in range(5):
            trimmed = re.sub(
                r"^(?:\d[\d:.]*|am|pm|aam|near|at|in|on|around|about)\s+",
                "", cand, flags=re.I)
            if trimmed == cand:
                break
            cand = trimmed
        if cand and not _NON_LOCATION_WORD_RE.search(cand):
            return cand

    # Bare Indian street/city/town name without prepositions when location is asked.
    if pending_field == "location":
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'.-]*", t_clean)
        if 1 <= len(words) <= 5 and not _NON_LOCATION_WORD_RE.search(t_clean):
            cand = " ".join(words)
            if cand.lower() not in ("the", "a", "an") and any(c.isalpha() for c in cand) and len(cand) >= 3:
                return cand
    return None


def deterministic_extract(text: str,
                          pending_field: str | None = None) -> dict:
    out: dict = {}
    t = replace_native_spoken_tokens(text).translate(DEVANAGARI_DIGITS)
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
    tp_plate_ctx = (
        pending_field in ("third_party", "third_party_vehicle_registration")
        and not is_own_corr
    ) or any(
        w in low for w in ("other vehicle", "another car", "other car",
                           "another vehicle", "third party", "his car",
                           "her car", "their car")
    )

    # Vehicle plates, written or spoken. A one-shot voice note can carry
    # BOTH plates ("my vehicle KL 07 AB 1234, the other vehicle KA 05 MX
    # 4321") — classify each by its surrounding words instead of letting
    # an "other vehicle" mention anywhere steal the caller's own plate.
    own_plate: str | None = None
    tp_plate: str | None = None
    skip_unlabelled_plate = (
        pending_field == "policy_number" and not VEHICLE_MENTION.search(t)
    )
    if not skip_unlabelled_plate:
        seen: set[str] = set()
        for m in PLATE_IN_TEXT.finditer(t):
            compact = "".join(m.groups()).replace(" ", "").replace("-", "")
            fmt, valid = normalize_vehicle_number(compact)
            if not valid or not fmt or fmt in seen:
                continue
            seen.add(fmt)
            before = t[max(0, m.start() - 70):m.start()].lower()
            is_other = bool(re.search(
                r"\b(other|another|his|her|their|third[- ]party|uski|unki|"
                r"doosri|dusri)\b[^.]*$", before))
            if pending_field == "third_party_vehicle_registration" and tp_plate is None:
                tp_plate = fmt
            elif is_other and tp_plate is None:
                tp_plate = fmt
            elif own_plate is None and pending_field != "third_party":
                own_plate = fmt
            elif tp_plate is None:
                tp_plate = fmt
        if own_plate is None and tp_plate is None and not is_prose_guard and (
            pending_field in ("vehicle_number", "third_party",
                              "third_party_vehicle_registration")
            or VEHICLE_MENTION.search(t)
            or (len(low.split()) <= 8 and pending_field != "policy_number")
            or len(low.split()) >= 10  # long narrative: spoken plate inside
        ):
            compact = spoken_to_alnum(t)
            spoken_plates = []
            for cand in re.findall(r"[A-Z]{2}\d{2}[A-Z]{1,3}\d{4}", compact):
                fmt, valid = normalize_vehicle_number(cand)
                if valid and fmt and fmt not in spoken_plates:
                    spoken_plates.append(fmt)
            if spoken_plates:
                if pending_field in ("third_party",
                                     "third_party_vehicle_registration"):
                    tp_plate = spoken_plates[0]
                else:
                    own_plate = spoken_plates[0]
                    if len(spoken_plates) > 1:
                        tp_plate = spoken_plates[1]
    if own_plate:
        # Compact form, as before; apply_extraction formats for display.
        out["vehicle_number"] = own_plate.replace(" ", "")
    if tp_plate and not re.search(
            r"\b(no other (vehicle|car|person)|no third party)\b", low):
        if pending_field == "third_party_vehicle_registration":
            out["third_party_vehicle_registration"] = tp_plate
        else:
            out["third_party"] = f"Yes, other vehicle {tp_plate}"
            out["third_party_vehicle_registration"] = tp_plate

    # Policy number, labelled.
    pm = re.search(
        r"policy(?: number| no\.?)?\s*(?:is|hai|expired)?\s*[:#,]?\s*(.+)$", t, re.I)
    if pm and not CLARIFICATION_QUESTION_RE.search(t) and pending_field not in ("third_party", "third_party_vehicle_registration"):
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
            and "third_party_vehicle_registration" not in out \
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
            elif pending_field == "third_party_vehicle_registration":
                if normalize_vehicle_number(candidate)[1]:
                    fmt, _ = normalize_vehicle_number(candidate)
                    out["third_party_vehicle_registration"] = fmt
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
                 r"no one is hurt|sab theek|everyone is (fine|ok|safe))\b|ആർക്കുമില്ല|പരിക്കില്ല",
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
    # Location: when asked, or inside a long one-shot narrative
    # ("...today at 4 pm near Kaloor signal, Kochi. Front bumper...").
    if "location" not in out and not is_prose_guard and (
        pending_field == "location" or len(low.split()) >= 8
    ):
        loc = _extract_location(
            t, "location" if pending_field == "location" else None)
        if loc:
            loc = re.split(
                r"[.;]|\b(?:front|rear|bumper|headlight|damaged|damage|"
                r"no other|other vehicle|policy|vehicle number)\b",
                loc, flags=re.I)[0].strip(" ,.-")
            if len(loc) >= 3 and not any(c.isdigit() for c in loc):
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
            loc = re.split(
                r"[.;]|\b(?:front|rear|bumper|headlight|damaged|damage|"
                r"no other|other vehicle|policy|vehicle number)\b",
                loc, flags=re.I)[0].strip(" ,.-")
            if len(loc) >= 3:
                out["location"] = loc
    return out
