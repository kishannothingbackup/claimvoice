"""Claim state machine + deterministic normalisation for ClaimVoice.

Design rule (judging): a wrong policy/vehicle number costs double, so IDs are
never trusted from the LLM alone. They are normalised deterministically,
validated strictly, rejected when incomplete/ambiguous, and read back
character by character for explicit confirmation before the claim can submit.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

FIELDS = [
    "anyone_hurt",
    "policy_number",
    "vehicle_number",
    "accident_date",
    "accident_time",
    "location",
    "damaged_parts",
    "third_party",
]

FIELD_LABELS = {
    "anyone_hurt": "Anyone hurt",
    "policy_number": "Policy number",
    "vehicle_number": "Vehicle number",
    "accident_date": "Accident date",
    "accident_time": "Accident time",
    "location": "Location",
    "damaged_parts": "Damaged parts",
    "third_party": "Third party involved",
}

FOLLOW_UPS = {
    "anyone_hurt": "First, is anyone hurt or injured?",
    "policy_number": "What is your policy number? Please say it slowly, character by character.",
    "vehicle_number": "What is your vehicle registration number? For example, K A zero five M X four three two one.",
    "accident_date": "What date did the accident happen? You can say today, yesterday, or the date.",
    "accident_time": "Around what time did the accident happen?",
    "location": "Where did the accident happen? Please tell me the place or nearest landmark.",
    "damaged_parts": "Which parts of your vehicle are damaged?",
    "third_party": "Was any other vehicle, person, or property involved? Say no if none, or share their details.",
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
}
LETTER_WORDS = {
    "ay": "A", "bee": "B", "cee": "C", "dee": "D", "ee": "E", "ef": "F",
    "gee": "G", "aitch": "H", "eye": "I", "jay": "J", "kay": "K", "el": "L",
    "em": "M", "en": "N", "pee": "P", "cue": "Q", "queue": "Q", "ar": "R",
    "ess": "S", "tee": "T", "you": "U", "vee": "V", "doubleyou": "W",
    "ex": "X", "why": "Y", "zee": "Z", "zed": "Z",
}
# Spoken filler words that must not be folded into alphanumeric IDs.
ID_STOPWORDS = {
    "my", "is", "no", "number", "num", "pol", "policy", "veh", "vehicle",
    "reg", "hai", "mera", "meri", "number", "the", "and", "uh", "um",
}
# Devanagari digits that may appear in Hindi STT output.
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

PLATE_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$")
# BH-series plates: 22BH1234AA
BH_PLATE_RE = re.compile(r"^(\d{2})BH(\d{4})([A-Z]{1,2})$")
UNCERTAIN_ID_RE = re.compile(r"[?*]|unclear|unknown|inaudible|garbled|\?\?", re.I)


def _single_alnum_token(tok: str) -> str | None:
    if tok in DIGIT_WORDS:
        return DIGIT_WORDS[tok]
    if tok in LETTER_WORDS:
        return LETTER_WORDS[tok]
    if len(tok) == 1 and tok.isalnum():
        return tok.upper()
    if tok.isdigit() and len(tok) == 1:
        return tok
    return None


def spoken_to_alnum(text: str) -> str:
    """Convert a spoken ID ('K A zero five em ex 4321', 'double A') to alnum."""
    if not text:
        return ""
    text = text.translate(DEVANAGARI_DIGITS).lower()
    tokens = re.findall(r"[a-z0-9]+", text)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        # Spoken letter "double you" / "double u" -> W
        if tok == "double" and i + 1 < len(tokens) and tokens[i + 1] in ("you", "u"):
            out.append("W")
            i += 2
            continue
        if tok in ("double", "triple") and i + 1 < len(tokens):
            mult = 2 if tok == "double" else 3
            nxt = _single_alnum_token(tokens[i + 1])
            if nxt:
                out.append(nxt * mult)
                i += 2
                continue
        if tok in DIGIT_WORDS:
            out.append(DIGIT_WORDS[tok])
        elif tok in LETTER_WORDS:
            out.append(LETTER_WORDS[tok])
        elif len(tok) == 1:
            out.append(tok.upper())
        elif tok.isdigit():
            out.append(tok)
        elif tok in ID_STOPWORDS and tok != "pol":
            pass  # drop filler words like "my", "is", "hai", "no"
        elif tok.isalpha() and len(tok) <= 3:
            out.append(tok.upper())  # letter chunk e.g. "ka", "mx", "pol"
        elif re.fullmatch(r"[a-z]{2}\d{1,2}[a-z]{1,3}\d{1,4}", tok):
            out.append(tok.upper())  # already a compact plate
        elif re.fullmatch(r"[a-z0-9]+", tok) and any(c.isdigit() for c in tok):
            out.append(tok.upper())  # mixed chunk e.g. policy segment "mx4321"
        i += 1
    return "".join(out)


def normalize_vehicle_number(raw: str) -> tuple[str | None, bool]:
    """Return (formatted plate 'KA 05 MX 4321', is_valid)."""
    if not raw or UNCERTAIN_ID_RE.search(str(raw)):
        return None, False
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
    if not raw or UNCERTAIN_ID_RE.search(str(raw)):
        return None, False
    compact = spoken_to_alnum(raw)
    # Synthetic/demo policies: 6-20 alnum chars with at least one digit.
    valid = 6 <= len(compact) <= 20 and any(c.isdigit() for c in compact)
    return (compact or None), valid


def spell_out(value: str) -> str:
    """'KA 05 MX 4321' -> 'K, A, 0, 5, M, X, 4, 3, 2, 1' for TTS read-back."""
    return ", ".join(c for c in value if c.isalnum())


INJURY_PATTERNS = [
    r"\bhurt\b", r"\binjur\w*", r"\bbleed\w*", r"\bblood\b", r"\bambulance\b",
    r"\bhospital\b", r"\bunconscious\b", r"\bfaint\w*", r"\bfracture\w*",
    r"\bbroken bone\b", r"\bchot\b", r"\bghayal\b", r"\bkhoon\b", r"\bdard\b",
    r"\bbehosh\b", r"चोट", r"घायल", r"खून", r"अस्पताल", r"बेहोश",
]
# Explicit negation of an injury within the same clause (does NOT include "ok"/"fine"
# alone so phrases like "Ok, driver is bleeding" are never misclassified as safe).
CLAUSE_NEGATION = re.compile(
    r"\b(no|not|no one|nobody|none|nothing|neither|nahi|nahin|koi nahi|koi nahin)\b|नहीं|कोई नहीं"
)
SAFE_ALL_CLEAR = re.compile(
    r"^\s*(no|nahi|nahin|nobody|no one|none|sab theek|sab thik|all good|everyone is safe|everyone is fine)\b",
    re.I,
)


def detect_injury(text: str) -> bool:
    """Conservative, clause-aware check: injury mention without local negation => hurt.

    Safety-first for judging: "No, my friend is hurt" must return True even though
    "no" appears in an earlier clause, while "no one is hurt, sab theek hai" returns False.
    """
    if not text:
        return False
    t = text.lower()
    # Interrogative mentions ("is anyone hurt?") are questions, not injuries.
    t = re.sub(
        r"\b(is|are|was|were)\s+(anyone|anybody|someone|he|she|they)\s+(hurt|injured)\b",
        "",
        t,
    )
    clauses = re.split(r"[,.;!?]+|\b(?:but|except|lekin|par|magar)\b", t)
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        for pat in INJURY_PATTERNS:
            for m in re.finditer(pat, clause):
                # Check narrow window within the same clause (before and just after).
                local_before = clause[max(0, m.start() - 22):m.start()]
                local_after = clause[m.end():m.end() + 14]
                if not (CLAUSE_NEGATION.search(local_before) or CLAUSE_NEGATION.search(local_after)):
                    return True
    return False


@dataclass
class Claim:
    fields: dict = field(default_factory=lambda: {f: None for f in FIELDS})
    confirmed_ids: set = field(default_factory=set)
    clarification_needed: dict = field(default_factory=dict)
    paused_for_injury: bool = False
    completed: bool = False
    reference: str | None = None
    storage_info: dict | None = None
    transcript_log: list = field(default_factory=list)

    def missing(self) -> list[str]:
        return [f for f in FIELDS if self.fields.get(f) in (None, "", [])]

    def unconfirmed_ids(self) -> list[str]:
        return [
            f for f in ("policy_number", "vehicle_number")
            if self.fields.get(f) and f not in self.confirmed_ids
        ]

    def next_prompt(self) -> str:
        if self.paused_for_injury:
            return (
                "I have paused your claim. Please call 112 first and make "
                "sure everyone gets medical help. When everyone is safe, say "
                "'continue' and we will finish the claim."
            )
        if self.clarification_needed:
            key, heard = next(iter(self.clarification_needed.items()))
            label = FIELD_LABELS[key].lower()
            if heard:
                return (
                    f"I heard '{heard}' for your {label}, which seems incomplete or unclear. "
                    f"Please repeat your {label} slowly, character by character."
                )
            return f"I could not catch your {label} clearly. Please spell it out slowly."
        missing = self.missing()
        if missing:
            return FOLLOW_UPS[missing[0]]
        unconfirmed = self.unconfirmed_ids()
        if unconfirmed:
            f = unconfirmed[0]
            return (
                f"Please confirm your {FIELD_LABELS[f].lower()}: "
                f"{spell_out(self.fields[f])}. Say 'correct' if this is "
                f"right, or say the correct {FIELD_LABELS[f].lower()}."
            )
        return self.read_back()

    def read_back(self) -> str:
        f = self.fields
        hurt = "yes" if f.get("anyone_hurt") else "no"
        parts = ", ".join(f.get("damaged_parts") or [])
        return (
            "Here is your claim. "
            f"Policy number: {spell_out(f['policy_number'] or '')}. "
            f"Vehicle number: {spell_out(f['vehicle_number'] or '')}. "
            f"Accident date: {f.get('accident_date')}. "
            f"Accident time: {f.get('accident_time')}. "
            f"Location: {f.get('location')}. "
            f"Damaged parts: {parts}. "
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
        # Migrate legacy combined incident_datetime if present.
        legacy_dt = fields.get("incident_datetime")
        if legacy_dt and not c.fields.get("accident_time"):
            c.fields["accident_time"] = str(legacy_dt)
        c.confirmed_ids = {
            x for x in (d.get("confirmed_ids") or [])
            if x in ("policy_number", "vehicle_number")
        }
        clar = d.get("clarification_needed") or {}
        if isinstance(clar, dict):
            c.clarification_needed = {
                k: str(v) for k, v in clar.items() if k in ("policy_number", "vehicle_number")
            }
        c.paused_for_injury = bool(d.get("paused_for_injury"))
        c.completed = bool(d.get("completed"))
        c.reference = d.get("reference")
        c.storage_info = d.get("storage_info")
        c.transcript_log = list(d.get("transcript_log") or [])[-50:]
        return c

    def to_dict(self) -> dict:
        d = asdict(self)
        d["confirmed_ids"] = sorted(self.confirmed_ids)
        d["missing"] = self.missing()
        d["unconfirmed_ids"] = self.unconfirmed_ids()
        return d


AFFIRM = re.compile(
    r"\b(correct|yes|yeah|yep|haan|haa|ha|right|sahi|theek hai|thik hai|ok|okay|confirm|confirmed)\b|हाँ|सही|ठीक"
)
CORRECTION_HINT = re.compile(
    r"\b(nahi|nahin|not|wrong|galat|correction|change|instead|replace)\b|नहीं|गलत"
)
SUBMIT_NEG = re.compile(r"\b(don'?t|dont|do not|not|nahi|nahin|wait|stop|cancel)\b|नहीं|रुको")
SUBMIT_PHRASES = re.compile(
    r"\b(submit|file|submit claim|file claim|confirm and submit|send claim|jama karo|bhej do)\b",
    re.I,
)


def is_submit_intent(text: str) -> bool:
    """Punctuation-tolerant check for spoken submit commands ('Submit.', 'Okay submit')."""
    if not text:
        return False
    lowered = text.lower().strip()
    if SUBMIT_NEG.search(lowered):
        return False
    cleaned = re.sub(r"[^\w\s]", " ", lowered).strip()
    if not cleaned:
        return False
    # Allow concise submit commands (up to 6 words) so narrative sentences aren't misread.
    if len(cleaned.split()) > 6:
        return False
    return bool(SUBMIT_PHRASES.search(cleaned))


def _record_id_candidate(
    claim: Claim, key: str, raw_value: str, notes: list[str]
) -> None:
    normalizer = normalize_vehicle_number if key == "vehicle_number" else normalize_policy_number
    formatted, valid = normalizer(raw_value)
    if valid and formatted:
        claim.clarification_needed.pop(key, None)
        if formatted != claim.fields[key]:
            claim.fields[key] = formatted
            claim.confirmed_ids.discard(key)
            notes.append(f"{key}_updated")
    else:
        # Never silently guess or store an unverified/ambiguous ID as valid.
        heard = formatted or str(raw_value).strip()
        claim.clarification_needed[key] = heard
        notes.append(f"{key}_clarification_needed")


def apply_extraction(claim: Claim, extracted: dict, raw_text: str) -> list[str]:
    """Merge LLM/regex-extracted fields into claim. Returns notes for UI."""
    notes: list[str] = []
    # Injury: deterministic check on raw words beats the LLM.
    if detect_injury(raw_text):
        claim.fields["anyone_hurt"] = True
        claim.paused_for_injury = True
        notes.append("injury_detected")
        return notes

    if claim.paused_for_injury:
        if re.search(r"\b(continue|resume|aage|safe|theek|thik|ok|okay)\b|ठीक|सुरक्षित", raw_text.lower()):
            claim.paused_for_injury = False
            notes.append("resumed")
        else:
            return notes

    for key, value in (extracted or {}).items():
        if key not in FIELDS or value in (None, "", []):
            continue
        if key in ("vehicle_number", "policy_number"):
            _record_id_candidate(claim, key, str(value), notes)
        elif key == "anyone_hurt":
            claim.fields[key] = bool(value)
            if value:
                claim.paused_for_injury = True
                notes.append("injury_detected")
        elif key == "damaged_parts":
            parts = value if isinstance(value, list) else [value]
            cleaned = [str(p).strip() for p in parts if str(p).strip()]
            if CORRECTION_HINT.search(raw_text.lower()) and cleaned:
                claim.fields[key] = list(dict.fromkeys(cleaned))
            else:
                merged = list(dict.fromkeys((claim.fields[key] or []) + cleaned))
                claim.fields[key] = merged
        elif key == "third_party" and isinstance(value, bool):
            claim.fields[key] = "Yes" if value else "No"
        else:
            claim.fields[key] = str(value).strip()

    # If the user was replying to a clarification prompt and didn't produce a valid ID
    # via LLM, still check if raw_text itself normalizes cleanly for that pending field.
    if claim.clarification_needed and not any(n.endswith("_updated") for n in notes):
        pending_key = next(iter(claim.clarification_needed))
        if pending_key not in (extracted or {}):
            fmt, valid = (
                normalize_vehicle_number(raw_text)
                if pending_key == "vehicle_number"
                else normalize_policy_number(raw_text)
            )
            if valid and fmt:
                _record_id_candidate(claim, pending_key, raw_text, notes)

    # Confirmation of an ID that was just read back.
    unconfirmed = claim.unconfirmed_ids()
    if (
        unconfirmed
        and not claim.missing()
        and not claim.clarification_needed
        and AFFIRM.search(raw_text.lower())
        and not CORRECTION_HINT.search(raw_text.lower())
        and not any(n.endswith("_updated") for n in notes)
    ):
        claim.confirmed_ids.add(unconfirmed[0])
        notes.append(f"{unconfirmed[0]}_confirmed")
    return notes


# --- Regex fallback extraction (demo mode / LLM unavailable) -----------------
PLATE_IN_TEXT = re.compile(
    r"\b([A-Za-z]{2})[\s-]?(\d{1,2})[\s-]?([A-Za-z]{1,3})[\s-]?(\d{3,4})\b"
)
BH_IN_TEXT = re.compile(r"\b(\d{2})[\s-]?(BH)[\s-]?(\d{4})[\s-]?([A-Za-z]{1,2})\b", re.I)
TIME_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm|baje)?\b|\b(\d{1,2})\s*(am|pm|baje)\b", re.I)
DATE_RE = re.compile(
    r"\b(today|yesterday|aaj|kal|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+\d{4})?)\b",
    re.I,
)
LOC_RE = re.compile(
    r"(?:\b(?:near|at|on|opposite|behind|in)\s+([A-Za-z0-9\s,.-]{3,40}?)(?=[,.]|$|\band\b|\baround\b|\bat\b))"
    r"|(\b[A-Za-z0-9\s]{2,25}\s+(?:signal|chowk|junction|circle|road|street|highway|flyover|bridge)\b)",
    re.I,
)
PART_WORDS = [
    "mudguard", "bumper", "headlight", "taillight", "mirror", "door",
    "bonnet", "windshield", "tyre", "tire", "wheel", "dent", "scratch",
    "fender", "indicator", "grille", "roof", "boot", "handlebar", "number plate",
]
CORRECTION_SEG_RE = re.compile(
    r"(?:nahi|not|wrong)[,\s]+([A-Za-z0-9]{1,4})\s+(?:nahi|not)[,\s]+([A-Za-z0-9]{1,4})",
    re.I,
)


def regex_extract(text: str, current_fields: dict | None = None) -> dict:
    """Deterministic fallback extractor for demo mode or LLM outage."""
    out: dict = {}
    t = text.translate(DEVANAGARI_DIGITS)

    # Partial segment correction e.g. "nahi, MX nahi, MK"
    cm = CORRECTION_SEG_RE.search(t)
    if cm and current_fields:
        old_seg, new_seg = cm.group(1).upper(), cm.group(2).upper()
        for id_key in ("vehicle_number", "policy_number"):
            cur = current_fields.get(id_key)
            if cur and old_seg in cur.replace(" ", ""):
                updated = cur.replace(old_seg, new_seg)
                if updated == cur:
                    updated = cur.replace(" ", "").replace(old_seg, new_seg)
                out[id_key] = updated
                break

    if "vehicle_number" not in out:
        bm = BH_IN_TEXT.search(t)
        m = PLATE_IN_TEXT.search(t)
        if bm:
            out["vehicle_number"] = "".join(bm.groups())
        elif m:
            out["vehicle_number"] = "".join(m.groups())
        else:
            compact = spoken_to_alnum(t)
            m2 = re.search(r"[A-Z]{2}\d{2}[A-Z]{1,3}\d{4}", compact)
            if m2:
                out["vehicle_number"] = m2.group(0)

    # Avoid misinterpreting currency amounts (e.g. "5000 rupees") as policy numbers.
    t_no_amt = re.sub(r"(?:rs\.?|inr|₹)\s*\d+|\d+\s*(?:rupees|rs\.?|inr)\b", "", t, flags=re.I)
    pm = re.search(
        r"policy(?:\s+number|\s+no\.?)?\s*(?:is|hai)?\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\s-]{5,24})",
        t_no_amt,
        re.I,
    )
    if pm:
        cand = spoken_to_alnum(pm.group(1))
        if len(cand) >= 6 and any(c.isdigit() for c in cand):
            out["policy_number"] = cand

    dm = DATE_RE.search(t)
    if dm:
        out["accident_date"] = dm.group(1).strip()

    tm = TIME_RE.search(t)
    if tm:
        out["accident_time"] = tm.group(0).strip()

    lm = LOC_RE.search(t)
    if lm:
        loc = (lm.group(1) or lm.group(2) or "").strip(" ,.")
        if loc:
            out["location"] = loc

    parts = [p for p in PART_WORDS if p in t.lower()]
    if parts:
        out["damaged_parts"] = parts

    if re.search(r"\b(no other vehicle|no third party|nobody else|none|no one else|akela)\b", t.lower()):
        out["third_party"] = "No"
    elif re.search(r"\b(car|truck|bus|auto|rickshaw|bike|scooter|lorry|van|cab|taxi|other vehicle)\b", t.lower()) and (
        re.search(r"\b(hit|maara|mardiya|collided|rammed|dashed|touched|involved|from behind|peeche)\b", t.lower())
    ):
        out["third_party"] = "Yes (other vehicle involved)"

    if (
        SAFE_ALL_CLEAR.search(t)
        or (
            re.search(r"\b(no one|nobody|koi nahi|nahi|not hurt|no injury|theek|safe)\b", t.lower())
            and re.search(r"hurt|injur|chot|theek|safe", t.lower())
            and not detect_injury(t)
        )
    ):
        out["anyone_hurt"] = False
    return out
