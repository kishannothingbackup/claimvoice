"""ClaimVoice backend: FastAPI + in-memory claim sessions (hackathon demo)."""
from __future__ import annotations

import json
import os
import secrets
import string
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from . import gnani  # noqa: E402  (after load_dotenv so key is picked up)
from .claim import Claim, acknowledgement, apply_extraction, regex_extract  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="ClaimVoice — Gnani PS2")
sessions: dict[str, Claim] = {}


def get_claim(session_id: str) -> Claim:
    if session_id not in sessions:
        sessions[session_id] = Claim()
    return sessions[session_id]


def turn_response(claim: Claim, transcript: str, notes: list[str],
                  detected_language: str | None = None,
                  ack: str = "") -> dict:
    # Acknowledge what was understood before asking the next question.
    prompt = f"{ack} {claim.next_prompt()}" if ack else claim.next_prompt()
    ready = (not claim.missing() and not claim.unconfirmed_ids()
             and not claim.paused_for_injury and not claim.completed)
    return {
        "transcript": transcript,
        "detected_language_code": detected_language,
        "notes": notes,
        "agent_text": prompt,
        "ready_to_submit": ready,
        "demo_mode": not gnani.has_key(),
        "claim": claim.to_dict(),
    }


@app.get("/api/health")
def health():
    return {"ok": True, "gnani_key_configured": gnani.has_key(),
            "demo_mode": not gnani.has_key()}


@app.post("/api/session")
def new_session():
    sid = secrets.token_urlsafe(12)
    claim = get_claim(sid)
    return {"session_id": sid, **turn_response(
        claim, "", [],
    ) | {"agent_text": "Hello, I will help you file your motor insurance "
                       "claim. First, is anyone hurt?"}}


class TextTurn(BaseModel):
    session_id: str
    text: str
    language: str = "en-IN"
    claim_state: dict | None = None  # client-held state for serverless


@app.post("/api/turn/text")
def text_turn(body: TextTurn):
    """Typed fallback (demo mode / judges without a mic). Same state machine."""
    claim = (Claim.from_dict(body.claim_state) if body.claim_state
             else get_claim(body.session_id))
    sessions[body.session_id] = claim
    return process_utterance(claim, body.text)


@app.post("/api/turn/audio")
async def audio_turn(session_id: str = Form(...),
                     language: str = Form("indic-auto"),
                     claim_state: str = Form(""),
                     audio: UploadFile = File(...)):
    if not gnani.has_key():
        raise HTTPException(503, "GNANI_API_KEY not configured — demo mode: "
                                 "use the typed input instead.")
    try:
        claim = Claim.from_dict(json.loads(claim_state)) if claim_state else get_claim(session_id)
    except Exception:
        claim = get_claim(session_id)
    sessions[session_id] = claim
    data = await audio.read()
    try:
        result = gnani.transcribe(data, audio.filename or "audio.webm", language)
    except Exception as exc:  # surface Gnani errors plainly, keep session alive
        raise HTTPException(502, f"Gnani STT failed: {exc}") from exc
    return process_utterance(claim, result["transcript"],
                             result.get("detected_language_code"))


def process_utterance(claim: Claim, text: str,
                      detected_language: str | None = None) -> dict:
    text = (text or "").strip()
    claim.transcript_log.append(text)
    # Submit intent only when everything is present and IDs confirmed.
    if (text.lower() in ("submit", "file", "submit claim", "file claim")
            and not claim.missing() and not claim.unconfirmed_ids()
            and not claim.paused_for_injury):
        claim.completed = True
        claim.reference = "CLM-" + "".join(
            secrets.choice(string.digits) for _ in range(8))
        resp = turn_response(claim, text, ["submitted"], detected_language)
        resp["agent_text"] = (
            f"Your claim has been recorded with reference {claim.reference}. "
            "Our team will contact you for the next steps. I cannot confirm "
            "approval, amount, or fault — that is decided after inspection. "
            "Please keep photos of the damage and the other vehicle.")
        return resp

    missing_now = claim.missing()
    pending_field = missing_now[0] if missing_now else None
    extracted: dict = {}
    if gnani.has_key() and text:
        try:
            extracted = gnani.extract_fields(text, claim.fields, pending_field)
        except Exception:
            extracted = regex_extract(text, pending_field)  # never dead-end
    else:
        extracted = regex_extract(text, pending_field)
    before = {k: (list(v) if isinstance(v, list) else v)
              for k, v in claim.fields.items()}
    notes = apply_extraction(claim, extracted, text, pending_field)
    ack = acknowledgement(before, claim, notes, extracted)
    return turn_response(claim, text, notes, detected_language, ack)


class TTSRequest(BaseModel):
    text: str
    language: str = "en-IN"


@app.post("/api/tts")
def tts(body: TTSRequest):
    if not gnani.has_key():
        raise HTTPException(503, "GNANI_API_KEY not configured — demo mode.")
    try:
        audio = gnani.synthesize(body.text, body.language)
    except Exception as exc:
        raise HTTPException(502, f"Gnani TTS failed: {exc}") from exc
    return Response(content=audio, media_type="audio/wav")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
