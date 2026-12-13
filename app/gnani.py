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

import httpx

BASE_URL = os.getenv("GNANI_BASE_URL", "https://api.vachana.ai").rstrip("/")
API_KEY = os.getenv("GNANI_API_KEY", "")
TTS_VOICE = os.getenv("GNANI_TTS_VOICE", "Shivani")  # a timbre-v3.0 voice

# Keyword biasing for Prisma: insurance vocabulary + plate/policy context so
# IDs and vehicle terms survive roadside/traffic noise.
STT_KEYWORDS = [
    "policy number", "vehicle number", "registration", "claim", "accident",
    "mudguard", "bumper", "headlight", "third party", "injured", "hurt",
    "ambulance", "112",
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


EXTRACTION_SYSTEM = """You extract motor insurance claim fields from a caller's
spoken words (any Indian language, possibly code-mixed with English).
Return ONLY a JSON object with any of these keys you can fill from the LATEST
utterance, using current claim state for context and corrections:
policy_number, vehicle_number, incident_datetime, location, damaged_parts
(list), third_party, anyone_hurt (boolean).
Rules:
- For corrections ("nahi, MX nahi, MK"), output the CORRECTED value only.
- Copy policy/vehicle numbers exactly as spoken, keeping letters and digits;
  do not invent characters. If unsure, omit the field.
- The assistant just asked for the field named in "Assistant just asked for".
  A bare ID in reply to that question belongs to THAT field.
- vehicle_number must be an Indian registration plate: 2 letters, 1-2 digits,
  1-3 letters, 1-4 digits (e.g. KA05MX4321), or BH series (22BH1234AA).
  An alphanumeric ID without that pattern (e.g. MX456789) is a policy
  number, never a vehicle number.
- anyone_hurt: true only if someone is actually hurt/injured.
- Never promise claim approval, amount, or fault. Extraction only.
- Omit fields not mentioned. Output {} if nothing extractable."""


def _proxy() -> str | None:
    # Explicit proxy + trust_env=False: some environments set NO_PROXY with
    # bracketed IPv6 entries that httpx's URL parser rejects (InvalidURL).
    return os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")


def extract_fields(utterance: str, claim_state: dict,
                   pending_field: str | None = None) -> dict:
    resp = httpx.post(
        f"{BASE_URL}/v1/chat/completions",
        proxy=_proxy(), trust_env=False,
        headers={"X-API-Key-ID": API_KEY, "Content-Type": "application/json"},
        json={
            "model": "evon-v3.5",
            "stream": False,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": EXTRACTION_SYSTEM},
                {"role": "user", "content":
                    f"Current claim: {json.dumps(claim_state)}\n"
                    f"Assistant just asked for: {pending_field or 'unknown'}\n"
                    f"Latest utterance: {utterance}"},
            ],
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    # Tolerate code fences around the JSON.
    content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    return json.loads(content)


def synthesize(text: str, language: str = "en-IN") -> bytes:
    from gnani.tts.client import GnaniTTSClient

    client = GnaniTTSClient(api_key=API_KEY, base_url=BASE_URL)
    return client.synthesize(
        text, voice=TTS_VOICE, model="timbre-v3.0", language=language)
