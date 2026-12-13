"""Gnani API Platform integration (server-side only).

Verified against gnani-vachana SDK 0.12.0 source:
- STT: GnaniSTTClient.transcribe_bytes(bytes, filename, language_code,
  model="prisma-v3.0", format="codemix", keywords=[...]) -> dict with
  "transcript". REST endpoint POST https://api.vachana.ai/stt/v3.
- LLM: OpenAI-compatible POST https://api.vachana.ai/v1/chat/completions,
  model "evon-v3.5", header X-API-Key-ID (gateway does not read Bearer).
- TTS: GnaniTTSClient.synthesize(text, voice, model="timbre-v3.0",
  language=...) -> WAV bytes.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any

import httpx

from .claim import get_reference_now

BASE_URL = os.getenv("GNANI_BASE_URL", "https://api.vachana.ai").rstrip("/")
API_KEY = os.getenv("GNANI_API_KEY", "")
TTS_VOICE = os.getenv("GNANI_TTS_VOICE", "Shivani")  # a timbre-v3.0 voice

# Keyword biasing for Prisma: insurance vocabulary + plate/policy context so
# IDs and vehicle terms survive roadside/traffic noise.
STT_KEYWORDS = [
    "policy number", "vehicle number", "registration", "claim", "accident",
    "mudguard", "bumper", "headlight", "third party", "injured", "hurt",
    "ambulance", "112", "skip", "ariyilla", "pata nahi",
]


def has_key() -> bool:
    return bool(API_KEY)


def transcribe(audio: bytes, filename: str, language_code: str = "indic-auto") -> dict:
    from gnani.stt.client import GnaniSTTClient  # lazy: demo mode needs no SDK

    client = GnaniSTTClient(api_key=API_KEY, base_url=BASE_URL)
    result = client.transcribe_bytes(
        audio,
        filename=filename,
        language_code=language_code,
        model="prisma-v3.0",
        format="codemix",
        keywords=STT_KEYWORDS,
        topic="motor insurance claim intake after a road accident; "
              "policy numbers and vehicle registration numbers spoken aloud",
    )
    return {
        "transcript": result.get("transcript", ""),
        "detected_language_code": result.get("detected_language_code"),
    }


TURN_ANALYSIS_SYSTEM = """You are DHWANI (Speak · Claim · Drive Safe), a calm, empathetic motor insurance
claim intake assistant speaking with a caller at the roadside.
Analyze the caller's LATEST utterance in context of the active question,
current target field, last agent question, already-filled fields, recent
conversation, today's system date, and caller's language (English, Hindi,
Malayalam, Tamil, Kannada, Telugu, etc., or code-mix).

FIRST classify the caller's true intent into EXACTLY ONE of:
- ANSWER_PROVIDED: Caller answered the active question or volunteered valid
  claim field values (policy_number, vehicle_number, incident_datetime,
  location, damaged_parts, third_party, anyone_hurt).
- QUESTION_OR_CLARIFICATION: Caller asked a question back (e.g. "What is a
  policy number?", "Policy number enthaanu?", "Where do I find it?", "Why do
  you need third-party details?"). Extract {} for fields.
- DONT_KNOW_OR_SKIP: Caller says they don't know, don't remember, don't have
  it handy, or want to skip (e.g. "I don't know", "ariyilla", "pata nahi",
  "not available", "skip"). Extract {} for fields.
- OFF_TOPIC_OR_UNRELATED: Caller said something unrelated to the claim/question
  or impossible to interpret as a valid answer. Extract {} for fields.
- CORRECTION: Caller wants to change or fix a previously captured field.

Return ONLY a valid JSON object with keys:
{
  "intent": "ANSWER_PROVIDED|QUESTION_OR_CLARIFICATION|DONT_KNOW_OR_SKIP|OFF_TOPIC_OR_UNRELATED|CORRECTION",
  "fields": {
    "policy_number": "...",
    "vehicle_number": "...",
    "incident_datetime": "...",
    "location": "...",
    "damaged_parts": ["..."],
    "third_party": "...",
    "third_party_vehicle_registration": "...",
    "anyone_hurt": false
  },
  "reply": "Short, warm, spoken-friendly response in the caller's language."
}

Strict Rules:
- ACTIVE-FIELD ROUTING: When current_target_field is "third_party" or
  "third_party_vehicle_registration", ANY vehicle registration number or
  other-vehicle description spoken by the caller is the THIRD PARTY vehicle —
  put it ONLY in "third_party_vehicle_registration" (and/or "third_party"),
  NEVER in "vehicle_number" or "policy_number".
- LOCK ALREADY-FILLED FIELDS: Never output or overwrite any field present in
  already_filled_fields UNLESS intent is explicitly "CORRECTION" targeting
  that specific field by name or clear correction context.
- NO INVENTED DEFAULTS FOR damaged_parts: Never invent or default
  damaged_parts (NEVER output "dent" unless the caller actually describes a
  dent or damaged vehicle part). Words like "accident" or "incident" are NOT
  damaged_parts. Omit damaged_parts if not explicitly described.
- DATES, TIMES & INDIAN LOCATIONS: Resolve relative dates using Today's
  system date (Asia/Kolkata IST) into canonical English ISO YYYY-MM-DD when
  unambiguous, and 24-hour HH:MM when known — even when spoken in Malayalam
  (e.g. ജനുവരി 5, 2024 -> 2024-01-05), Hindi, Kannada, Tamil, Telugu, Bengali,
  Gujarati, Marathi, or Punjabi. NEVER discard a year stated by the caller,
  NEVER store non-English month names in incident_datetime, NEVER default
  historical dates (like "5th January 2024") to today's date, and NEVER invent
  an exact clock time for coarse expressions like "yesterday evening". Always
  keep "reply" in the caller's selected language (e.g. Malayalam if ml-IN).
  Handle natural times ("3 PM in the evening", "10 minutes past 4", "around
  half past three", "quarter past five", "around midnight"), clarify
  contradictory times (like "3 AM in the afternoon"), and extract Indian
  street/city/landmark names ("Kalamassery", "Edappally signal", "NH 66")
  even without prepositions like "at" or "near".
- NEVER put conversational phrases ("I don't know", "ariyilla", "pata nahi",
  "not available", "skip", "what is that") into policy_number, vehicle_number,
  or any other field. Omit uncertain/missing fields from "fields".
- Never invent or guess policy/vehicle characters; never promise approval,
  payout amount, or fault.
- If intent is QUESTION_OR_CLARIFICATION, answer briefly and warmly in the
  caller's active language, then invite them to answer or skip.
- If intent is DONT_KNOW_OR_SKIP, reassure empathetically in their language
  that we will skip it for now and revisit later.
- If intent is OFF_TOPIC_OR_UNRELATED, acknowledge politely without storing
  anything and clarify what detail is needed."""


EXTRACTION_SYSTEM = """You extract ONLY the free-text fields of a motor
insurance claim from a caller's spoken words (any Indian language, possibly
code-mixed with English). Policy/vehicle numbers, dates and yes/no answers
are handled separately by rules — never output them.
Return ONLY a JSON object with any of these keys you can fill from the LATEST
utterance, using claim state and recent conversation for context/corrections:
location, damaged_parts (list), third_party ("Yes", "No", or a short detail
string like "car, number unknown").
Rules:
- For corrections ("nahi, bumper nahi, headlight"), output corrected value.
- Copy place names as spoken; do not invent details. If unsure, omit.
- Never promise claim approval, amount, or fault. Extraction only.
- Omit fields not mentioned. Output {} if nothing extractable."""

VALID_INTENTS = {
    "ANSWER_PROVIDED",
    "QUESTION_OR_CLARIFICATION",
    "DONT_KNOW_OR_SKIP",
    "OFF_TOPIC_OR_UNRELATED",
    "CORRECTION",
}
ALLOWED_ANALYZE_FIELDS = {
    "policy_number",
    "vehicle_number",
    "incident_datetime",
    "location",
    "damaged_parts",
    "third_party",
    "third_party_vehicle_registration",
    "anyone_hurt",
}


def _proxy() -> str | None:
    # Explicit proxy + trust_env=False: some environments set NO_PROXY with
    # bracketed IPv6 entries that httpx's URL parser rejects (InvalidURL).
    return os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")


def _strip_json_fences(content: str) -> str:
    s = (content or "").strip()
    if s.startswith("```json"):
        s = s[len("```json"):]
    elif s.startswith("```"):
        s = s[len("```"):]
    if s.endswith("```"):
        s = s[:-3]
    return s.strip()


def analyze_turn(
    utterance: str,
    claim_state: dict,
    pending_field: str | None = None,
    history: list | None = None,
    language: str = "en-IN",
    active_question: str = "",
) -> dict[str, Any]:
    """Classify intent and extract candidate fields + natural reply via Evon."""
    fields_map = (claim_state or {}).get("fields") or {}
    already_filled = {
        k: v for k, v in fields_map.items() if v not in (None, "", [])
    }
    hist_list = (history or [])[-6:]
    last_agent_q = (
        hist_list[-1].get("agent")
        if hist_list and isinstance(hist_list[-1], dict) and hist_list[-1].get("agent")
        else active_question
    )
    today_str = get_reference_now().strftime("%Y-%m-%d (%d %b %Y, %A, Asia/Kolkata)")
    resp = httpx.post(
        f"{BASE_URL}/v1/chat/completions",
        proxy=_proxy(),
        trust_env=False,
        headers={"X-API-Key-ID": API_KEY, "Content-Type": "application/json"},
        json={
            "model": "evon-v3.5",
            "stream": False,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": TURN_ANALYSIS_SYSTEM},
                {
                    "role": "user",
                    "content": (
                        f"Today's system date: {today_str}\n"
                        f"Selected/detected language: {language}\n"
                        f"current_target_field (current_asked_field): {pending_field or 'review'}\n"
                        f"last_agent_question: {last_agent_q}\n"
                        f"already_filled_fields (LOCKED unless explicit CORRECTION): {json.dumps(already_filled)}\n"
                        f"Current claim state: {json.dumps(claim_state)}\n"
                        f"Recent conversation: {json.dumps(hist_list)}\n"
                        f"user_transcript: {utterance}"
                    ),
                },
            ],
        },
        timeout=20.0,
    )
    resp.raise_for_status()
    raw = resp.json()["choices"][0]["message"]["content"]
    parsed = json.loads(_strip_json_fences(raw))
    if not isinstance(parsed, dict):
        return {"intent": "OFF_TOPIC_OR_UNRELATED", "fields": {}, "reply": ""}
    intent = str(parsed.get("intent") or "ANSWER_PROVIDED").upper()
    if intent not in VALID_INTENTS:
        intent = "ANSWER_PROVIDED"
    raw_fields = parsed.get("fields")
    fields = (
        {k: v for k, v in raw_fields.items() if k in ALLOWED_ANALYZE_FIELDS}
        if isinstance(raw_fields, dict)
        else {}
    )
    reply = str(parsed.get("reply") or "").strip()
    return {"intent": intent, "fields": fields, "reply": reply}


def extract_fields(
    utterance: str,
    claim_state: dict,
    pending_field: str | None = None,
    history: list | None = None,
) -> dict:
    resp = httpx.post(
        f"{BASE_URL}/v1/chat/completions",
        proxy=_proxy(),
        trust_env=False,
        headers={"X-API-Key-ID": API_KEY, "Content-Type": "application/json"},
        json={
            "model": "evon-v3.5",
            "stream": False,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM},
                {
                    "role": "user",
                    "content": (
                        f"Current claim: {json.dumps(claim_state)}\n"
                        f"Assistant just asked for: {pending_field or 'unknown'}\n"
                        f"Recent conversation: {json.dumps((history or [])[-6:])}\n"
                        f"Latest utterance: {utterance}"
                    ),
                },
            ],
        },
        timeout=20.0,
    )
    resp.raise_for_status()
    content = _strip_json_fences(resp.json()["choices"][0]["message"]["content"])
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        return {}
    return {k: v for k, v in parsed.items() if k in ("location", "damaged_parts", "third_party")}


_PLATE_TTS_RE = re.compile(
    r"\b([A-Za-z]{2})[\s-]?(\d{1,2})[\s-]?([A-Za-z]{1,3})[\s-]?(\d{3,4})\b"
)
_BH_PLATE_TTS_RE = re.compile(
    r"\b(\d{2})[\s-]?(BH)[\s-]?(\d{4})[\s-]?([A-Za-z]{1,2})\b", re.I
)
_CODE_ID_TTS_RE = re.compile(
    r"\b(?=[A-Za-z0-9-]{6,22}\b)(?=[A-Za-z0-9-]*[A-Za-z]{2,})"
    r"(?=[A-Za-z0-9-]*\d{2,})[A-Za-z]{2,8}-?[A-Za-z0-9-]+\b"
)


def _format_id_for_speech(groups: list[str]) -> str:
    return ", ".join(" ".join(ch for ch in g.upper()) for g in groups if g)


def normalize_tts_text(text: str) -> str:
    """Normalise IDs, abbreviations, symbols and markdown for Gnani Timbre TTS."""
    s = str(text or "")
    if not s.strip():
        return ""
    # Strip markdown/formatting tokens (*, #, _, backticks, JSON braces/brackets).
    s = re.sub(r"[*#`_{}\[\]]+", " ", s)
    # Turn em/en dashes into natural spoken pauses.
    s = re.sub(r"\s*[—–]\s*", ", ", s)

    # Expand 'No.' (as in 'Policy No.' or 'Vehicle No.') before ID formatting.
    s = re.sub(r"\bNo\.(?=\s|$|\d)", "Number", s, flags=re.I)

    # Format Indian vehicle registration numbers: KL07AB1234 -> "K L, 0 7, A B, 1 2 3 4".
    s = _PLATE_TTS_RE.sub(
        lambda m: _format_id_for_speech([m.group(1), m.group(2), m.group(3), m.group(4)]),
        s,
    )
    s = _BH_PLATE_TTS_RE.sub(
        lambda m: _format_id_for_speech([m.group(1), m.group(2), m.group(3), m.group(4)]),
        s,
    )

    # Format policy / claim reference IDs (e.g. POL-9842104, MX456789, CLM-12345678).
    def _repl_code(m: re.Match) -> str:
        tok = m.group(0)
        runs = re.findall(r"[A-Za-z]+|\d+", tok)
        return _format_id_for_speech(runs)

    s = _CODE_ID_TTS_RE.sub(_repl_code, s)

    # Expand AM / PM into spaced letters (preserve English verb "am" in "I am ...").
    s = re.sub(r"\ba\.?\s?m\.?\b(?=\s|$|[.,?!])", lambda m: "A M" if ("." in m.group(0) or m.group(0).isupper()) else m.group(0), s)
    s = re.sub(r"\bp\.?\s?m\.?\b(?=\s|$|[.,?!])", lambda m: "P M" if ("." in m.group(0) or m.group(0).isupper()) else m.group(0), s)
    s = re.sub(r"(?<=\d)\s*a\.?\s?m\.?\b", " A M", s, flags=re.I)
    s = re.sub(r"(?<=\d)\s*p\.?\s?m\.?\b", " P M", s, flags=re.I)

    # Expand remaining slashes & hyphens into clean spaces.
    s = re.sub(r"[/\-]+", " ", s)
    s = re.sub(r"\s+([,?.!])", r"\1", s)
    s = re.sub(r",\s*,+", ",", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def synthesize(text: str, language: str = "en-IN") -> bytes:
    from gnani.tts.client import GnaniTTSClient

    spoken_text = normalize_tts_text(text)
    client = GnaniTTSClient(api_key=API_KEY, base_url=BASE_URL)
    return client.synthesize(spoken_text, voice=TTS_VOICE, model="timbre-v3.0", language=language)
