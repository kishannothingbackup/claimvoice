"""Gnani API Platform integration (server-side only).

Verified against gnani-vachana SDK 0.12.0 source:
- STT (REST): GnaniSTTClient.transcribe_bytes(..., model="prisma-v3.0",
  format="codemix", keywords=[...]) -> POST https://api.vachana.ai/stt/v3.
- STT (Realtime WS): GnaniSTTStreamClient(..., model="prisma-v3.0",
  format="codemix", keywords=[...]) -> wss://api.vachana.ai/stt/v3/stream.
- LLM: POST https://api.vachana.ai/v1/chat/completions, model "evon-v3.5",
  header X-API-Key-ID.
- TTS: GnaniTTSClient.synthesize(text, voice, model="timbre-v3.0",
  language=...) -> POST https://api.vachana.ai/api/v1/tts/inference.
"""
from __future__ import annotations

import json
import os
import struct
from typing import Any

import httpx

BASE_URL = os.getenv("GNANI_BASE_URL", "https://api.vachana.ai").rstrip("/")
API_KEY = os.getenv("GNANI_API_KEY", "")
TTS_VOICE = os.getenv("GNANI_TTS_VOICE", "Shivani")  # a timbre-v3.0 voice

# VAD tuning for roadside traffic noise (within Gnani documented ranges).
VAD_THRESHOLD = float(os.getenv("GNANI_VAD_THRESHOLD", "0.72"))
MIN_SPEECH_MS = int(os.getenv("GNANI_MIN_SPEECH_MS", "200"))
MIN_SILENCE_MS = int(os.getenv("GNANI_MIN_SILENCE_MS", "650"))

# Keyword biasing for Prisma v3.0: insurance vocabulary, vehicle parts, and
# voice control commands so IDs and terms survive traffic noise.
STT_KEYWORDS = [
    "policy number", "vehicle number", "registration number", "claim",
    "accident", "mudguard", "bumper", "headlight", "taillight", "windshield",
    "mirror", "bonnet", "fender", "indicator", "third party", "injured",
    "hurt", "bleeding", "ambulance", "112", "correct", "submit", "continue",
    "double", "triple", "BH", "rupees",
]

EXTRACTION_SYSTEM = """You extract motor insurance claim fields from a caller's
spoken words (any Indian language, possibly code-mixed with English).
Return ONLY a JSON object with any of these keys you can fill from the LATEST
utterance, using current claim state for context and corrections:
policy_number, vehicle_number, accident_date, accident_time, location,
damaged_parts (list of strings), third_party, anyone_hurt (boolean).
Rules:
- For corrections ("nahi, MX nahi, MK"), output ONLY the corrected field(s).
- Copy policy/vehicle numbers exactly as spoken, keeping letters and digits;
  NEVER invent, guess, or auto-complete missing/uncertain characters. If a
  character is unclear, mark it with '?' or omit the field.
- Do NOT confuse monetary amounts (e.g. "5000 rupees") or times with policy_number.
- Split date ("today", "yesterday", "13 Dec") into accident_date and time
  ("around 9:40", "4 pm") into accident_time.
- anyone_hurt: true only if someone is hurt/injured; false only if caller says
  nobody is hurt.
- Never promise claim approval, payout amount, or fault. Extraction only.
- Omit fields not mentioned in this utterance. Output {} if nothing extractable."""


def has_key() -> bool:
    return bool(API_KEY)


def _proxy() -> str | None:
    # Explicit proxy + trust_env=False: some environments set NO_PROXY with
    # bracketed IPv6 entries that httpx's URL parser rejects (InvalidURL).
    return os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")


def pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw mono 16-bit PCM bytes in a standard 44-byte RIFF/WAV header."""
    data_size = len(pcm_bytes)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + pcm_bytes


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
              "policy numbers, vehicle registration numbers, dates, times, "
              "locations, damaged parts, and injuries spoken aloud",
    )
    return {
        "transcript": result.get("transcript", ""),
        "detected_language_code": result.get("detected_language_code"),
    }


def create_stt_stream(language_code: str = "indic-auto", sample_rate: int = 16000) -> Any:
    """Instantiate a Prisma v3.0 Realtime WebSocket STT client."""
    from gnani.stt.client import GnaniSTTStreamClient

    return GnaniSTTStreamClient(
        api_key=API_KEY,
        language_code=language_code,
        model="prisma-v3.0",
        format="codemix",
        keywords=STT_KEYWORDS,
        sample_rate=sample_rate,
        base_url=BASE_URL,
        vad_threshold=VAD_THRESHOLD,
        min_speech_ms=MIN_SPEECH_MS,
        min_silence_ms=MIN_SILENCE_MS,
    )


def extract_fields(utterance: str, claim_state: dict) -> dict:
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
                        f"Latest utterance: {utterance}"
                    ),
                },
            ],
        },
        timeout=60,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    # Tolerate code fences around the JSON.
    content = content.strip()
    if content.startswith("```json"):
        content = content[len("```json"):]
    elif content.startswith("```"):
        content = content[len("```"):]
    if content.endswith("```"):
        content = content[:-3]
    return json.loads(content.strip())


def synthesize(text: str, language: str = "en-IN") -> bytes:
    from gnani.tts.client import GnaniTTSClient

    client = GnaniTTSClient(api_key=API_KEY, base_url=BASE_URL)
    return client.synthesize(
        text,
        voice=TTS_VOICE,
        model="timbre-v3.0",
        language=language,
    )
