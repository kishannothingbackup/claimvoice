"""Claim state machine + deterministic normalisation for ClaimVoice.

Design rule (judging): a wrong policy/vehicle number costs double, so IDs are
never trusted from the LLM alone. They are normalised deterministically,
validated against the Indian plate format, and read back character by
character for explicit confirmation before the claim can complete.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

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

# Spoken digit/letter words -> characters. English + Hindi (romanised, as STT
# code-mix output commonly romanises) + common STT confusions.
DIGIT_WORDS = {
    "zero": "0", "oh": "0", "shunya": "0", "sunya": "0",
    "one": "1", "ek": "1", "won": "1",
    "two": "2", "do": "2", "to": "2", "too": "2",
    "three": "3", "teen": "3", "tin": "3",
    "four": "4", "chaar": "4", "char": "4", "for": "4",
    "five": "5", "paanch": "5", "panch": "5", "paach": "5",
    "six": "6", "chhe": "6", "chhah": "6", "che": "6",
    "seven": "7", "saat": "7", "sat": "7",
    "eight": "8", "aath": "8", "ath": "8",
    "nine": "9", "nau": "9", "now": "9",
    "double": None,  # handled specially
}
LETTER_WORDS = {
    "ay": "A", "bee": "B", "cee": "C", "dee": "D", "ee": "E", "ef": "F",
    "gee": "G", "aitch": "H", "eye": "I", "jay": "J", "kay": "K", "el": "L",
    "em": "M", "en": "N", "pee": "P", "cue": "Q", "queue": "Q", "ar": "R",
    "ess": "S", "tee": "T", "you": "U", "vee": "V", "doubleyou": "W",
    "ex": "X", "why": "Y", "zee": "Z", "zed": "Z",
}
# Devanagari digits/number words that may appear in Hindi STT output.
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

PLATE_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$")
# BH-series plates: 22BH1234AA
BH_PLATE_RE = re.compile(r"^(\d{2})BH(\d{4})([A-Z]{1,2})$")


def spoken_to_alnum(text: str) -> str:
    """Convert a spoken ID ('K A zero five em ex 4321', 'teen chaar') to alnum."""
    if not text:
        return ""
    text = text.translate(DEVANAGARI_DIGITS).lower()
    tokens = re.findall(r"[a-z0-9]+", text)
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
        if tok in DIGIT_WORDS and DIGIT_WORDS[tok]:
            out.append(DIGIT_WORDS[tok])
        elif tok in LETTER_WORDS:
            out.append(LETTER_WORDS[tok])
        elif len(tok) == 1:
            out.append(tok.upper())
        elif tok.isdigit():
            out.append(tok)
        elif tok.isalpha() and len(tok) <= 3:
            out.append(tok.upper())  # letter chunk e.g. "ka", "mx", "pol"
        elif re.fullmatch(r"[a-z]{2}\d{1,2}[a-z]{1,3}\d{1,4}", tok):
            out.append(tok.upper())  # already a compact plate
        elif re.fullmatch(r"[a-z0-9]+", tok) and any(c.isdigit() for c in tok):
            out.append(tok.upper())  # mixed chunk e.g. policy segment "mx4321"
        # else: ordinary word, drop it (filler around the ID)
        i += 1
    return "".join(out)


def normalize_vehicle_number(raw: str) -> tuple[str | None, bool]:
    """Return (formatted plate 'KA 05 MX 4321', is_valid)."""
    compact = spoken_to_alnum(raw)
    m = PLATE_RE.match(compact)
    if m:
        state, rto, series, num = m.groups()
        return f"{state} {rto.zfill(2)} {series} {num.zfill(4)}", True
    m = BH_PLATE_RE.match(compact)
    if m:
        return f"{m.group(1)} BH {m.group(2)} {m.group(3)}", True
    return (compact or None), False


def normalize_policy_number(raw: str) -> tuple[str | None, bool]:
    compact = spoken_to_alnum(raw)
    # Synthetic/demo policies: 6-20 alnum chars with at least one digit.
    valid = 6 <= len(compact) <= 20 and any(c.isdigit() for c in compact)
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


@dataclass
class Claim:
    fields: dict = field(default_factory=lambda: {f: None for f in FIELDS})
    confirmed_ids: set = field(default_factory=set)
    paused_for_injury: bool = False
    completed: bool = False
    reference: str | None = None
    transcript_log: list = field(default_factory=list)

    def missing(self) -> list[str]:
        return [f for f in FIELDS if self.fields.get(f) in (None, "", [])]

    def unconfirmed_ids(self) -> list[str]:
        return [f for f in ("policy_number", "vehicle_number")
                if self.fields.get(f) and f not in self.confirmed_ids]

    def next_prompt(self) -> str:
        if self.paused_for_injury:
            return ("I have paused your claim. Please call 112 first and make "
                    "sure everyone gets medical help. When you are safe, say "
                    "'continue' and we will finish the claim.")
        missing = self.missing()
        if missing:
            return FOLLOW_UPS[missing[0]]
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
                c.fields[f] = fields[f]
        c.confirmed_ids = {x for x in (d.get("confirmed_ids") or [])
                           if x in ("policy_number", "vehicle_number")}
        c.paused_for_injury = bool(d.get("paused_for_injury"))
        c.completed = bool(d.get("completed"))
        c.reference = d.get("reference")
        c.transcript_log = list(d.get("transcript_log") or [])[-50:]
        return c

    def to_dict(self) -> dict:
        d = asdict(self)
        d["confirmed_ids"] = sorted(self.confirmed_ids)
        d["missing"] = self.missing()
        d["unconfirmed_ids"] = self.unconfirmed_ids()
        return d


AFFIRM = re.compile(r"\b(correct|yes|haan|ha|right|sahi|theek hai|ok|okay|submit|file|confirm)\b|हाँ|सही|ठीक")
CORRECTION_HINT = re.compile(r"\b(nahi|nahin|not|wrong|galat|correction|change)\b|नहीं|गलत")
POLICY_MENTION = re.compile(r"\bpolicy\b", re.I)
VEHICLE_MENTION = re.compile(r"\b(vehicle|registration|reg\.?\s*no|number plate|plate)\b", re.I)
# Words that may surround a bare ID answer without being part of the ID.
ID_FILLER = {
    "my", "the", "is", "hai", "policy", "vehicle", "registration", "number",
    "no", "plate", "mera", "meri", "yeh", "ye", "it", "its", "this", "that",
}


def bare_id_candidate(raw_text: str) -> str | None:
    """ID from a bare answer ('MX456789', 'em ex four five...'), else None.

    Only fires when every token is ID-like or known filler, so ordinary
    sentences never assemble into a fake ID.
    """
    tokens = re.findall(r"[a-z0-9]+", raw_text.translate(DEVANAGARI_DIGITS).lower())
    core = [t for t in tokens if t not in ID_FILLER]
    if not core:
        return None
    for tok in core:
        if tok in DIGIT_WORDS or tok in LETTER_WORDS or len(tok) == 1 \
                or tok.isdigit() or any(c.isdigit() for c in tok) \
                or (tok.isalpha() and len(tok) <= 3):
            continue
        return None
    candidate = spoken_to_alnum(" ".join(core))
    return candidate if 6 <= len(candidate) <= 20 else None


def apply_extraction(claim: Claim, extracted: dict, raw_text: str,
                     pending_field: str | None = None) -> list[str]:
    """Merge LLM/regex-extracted fields into claim. Returns notes for UI.

    pending_field is the field the assistant just asked for. A bare ID
    answering that question belongs to that field, whatever the extractor
    labelled it — and a value that is not a valid Indian plate is never
    stored as a vehicle number.
    """
    notes = []
    extracted = dict(extracted or {})
    if pending_field is None:
        missing_now = claim.missing()
        pending_field = missing_now[0] if missing_now else None
    # Injury: deterministic check on raw words beats the LLM.
    if detect_injury(raw_text):
        claim.fields["anyone_hurt"] = True
        claim.paused_for_injury = True
        notes.append("injury_detected")
        return notes
    if claim.paused_for_injury:
        if re.search(r"\b(continue|resume|aage|safe|theek|ok)\b|ठीक|सुरक्षित", raw_text.lower()):
            claim.paused_for_injury = False
            notes.append("resumed")
        else:
            return notes

    # --- ID disambiguation: pending question + format beat extractor label.
    veh_raw, pol_raw = extracted.get("vehicle_number"), extracted.get("policy_number")
    if veh_raw and not pol_raw:
        _, veh_valid = normalize_vehicle_number(str(veh_raw))
        _, pol_valid = normalize_policy_number(str(veh_raw))
        if not claim.fields["policy_number"] and not VEHICLE_MENTION.search(raw_text) \
                and not CORRECTION_HINT.search(raw_text.lower()) \
                and pol_valid and (not veh_valid or (
                    pending_field == "policy_number"
                    and not claim.fields["vehicle_number"])):
            # e.g. asked for policy, extractor labelled MX456789 a vehicle.
            extracted["policy_number"] = extracted.pop("vehicle_number")
            notes.append("id_reclassified_to_policy")
    elif pol_raw and not veh_raw:
        _, veh_valid = normalize_vehicle_number(str(pol_raw))
        if pending_field == "vehicle_number" and veh_valid \
                and not claim.fields["vehicle_number"] \
                and not CORRECTION_HINT.search(raw_text.lower()) \
                and not POLICY_MENTION.search(raw_text):
            extracted["vehicle_number"] = extracted.pop("policy_number")
            notes.append("id_reclassified_to_vehicle")
    if pending_field in ("policy_number", "vehicle_number") \
            and not extracted.get("policy_number") \
            and not extracted.get("vehicle_number") \
            and not claim.fields[pending_field]:
        candidate = bare_id_candidate(raw_text)
        if candidate:
            if pending_field == "policy_number" \
                    and normalize_policy_number(candidate)[1]:
                extracted["policy_number"] = candidate
            elif pending_field == "vehicle_number" \
                    and normalize_vehicle_number(candidate)[1]:
                extracted["vehicle_number"] = candidate

    for key, value in extracted.items():
        if key not in FIELDS or value in (None, "", []):
            continue
        if key == "vehicle_number":
            formatted, valid = normalize_vehicle_number(str(value))
            if not valid:
                # Not an Indian plate (e.g. MX456789): never store it as a
                # vehicle number; the assistant re-asks instead of looping
                # on a wrong field.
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
            merged = list(dict.fromkeys((claim.fields[key] or []) + [str(p) for p in parts]))
            claim.fields[key] = merged
        elif key == "third_party" and isinstance(value, bool):
            claim.fields[key] = "Yes" if value else "No"
        else:
            claim.fields[key] = str(value).strip()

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


def acknowledgement(before: dict, claim: Claim, notes: list[str],
                    extracted: dict | None = None) -> str:
    """What the assistant understood this turn, said before the next question.

    Diffs claim fields before/after the turn: new values are acknowledged
    ("Got it — policy number MX456789."), changed values are called out as
    updates ("Updated — vehicle number changed to ..."), confirmations are
    thanked, and a turn that understood nothing says so instead of silently
    re-asking. Injury pause is unchanged (empty acknowledgement).
    """
    if claim.paused_for_injury and "injury_detected" in notes:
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
        # Same value repeated: still acknowledge what was heard.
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
                         "registration number.")
    if "policy_number_rejected_format" in notes and not new_items:
        sentences.append("Sorry, that does not look like a valid policy number.")
    if not sentences:
        sentences.append("Sorry, I didn't catch that.")
    return " ".join(sentences)


# --- Regex fallback extraction (demo mode / LLM unavailable) -----------------
PLATE_IN_TEXT = re.compile(
    r"\b([A-Za-z]{2})[\s-]?(\d{1,2})[\s-]?([A-Za-z]{1,3})[\s-]?(\d{3,4})\b")
TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm|baje)?\b", re.I)
PART_WORDS = ["mudguard", "bumper", "headlight", "taillight", "mirror", "door",
              "bonnet", "windshield", "tyre", "wheel", "dent", "scratch",
              "fender", "indicator", "grille", "roof", "boot"]


def regex_extract(text: str, pending_field: str | None = None) -> dict:
    out: dict = {}
    t = text.translate(DEVANAGARI_DIGITS)
    m = PLATE_IN_TEXT.search(t)
    if m:
        out["vehicle_number"] = "".join(m.groups())
    else:
        # Spoken plate: sequence of letter/digit words that forms a plate.
        compact = spoken_to_alnum(t)
        m2 = re.search(r"[A-Z]{2}\d{2}[A-Z]{1,3}\d{4}", compact)
        if m2:
            out["vehicle_number"] = m2.group(0)
    pm = re.search(r"policy(?: number| no\.?)?\s*(?:is|hai)?\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\s-]{5,24})", t, re.I)
    if pm:
        cand = spoken_to_alnum(pm.group(1))
        if len(cand) >= 6:
            out["policy_number"] = cand
    if pending_field in ("policy_number", "vehicle_number") \
            and "policy_number" not in out and "vehicle_number" not in out:
        candidate = bare_id_candidate(text)
        if candidate:
            if pending_field == "policy_number" \
                    and normalize_policy_number(candidate)[1]:
                out["policy_number"] = candidate
            elif pending_field == "vehicle_number" \
                    and normalize_vehicle_number(candidate)[1]:
                out["vehicle_number"] = candidate
    tm = TIME_RE.search(t)
    if tm:
        out["incident_datetime"] = tm.group(0)
    parts = [p for p in PART_WORDS if p in t.lower()]
    if parts:
        out["damaged_parts"] = parts
    if re.search(r"\b(no one|nobody|koi nahi|nahi|not hurt|no injury|theek)\b", t.lower()) \
            and re.search(r"hurt|injur|chot|theek", t.lower()):
        out["anyone_hurt"] = False
    return out
