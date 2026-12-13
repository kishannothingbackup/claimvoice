"""ClaimVoice backend: FastAPI + Gnani Prisma v3.0 / Evon v3.5 / Timbre v3.0."""
from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import string
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from . import gnani, storage  # noqa: E402  (after load_dotenv so key is picked up)
from .claim import (  # noqa: E402
    Claim,
    apply_extraction,
    is_submit_intent,
    regex_extract,
)

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(title="ClaimVoice — Gnani PS2")
sessions: dict[str, Claim] = {}

EMPTY_STT_PROMPT = (
    "I could not hear anything clearly over the noise. "
    "Please hold the mic, speak clearly, and release."
)


def get_claim(session_id: str) -> Claim:
    if session_id not in sessions:
        sessions[session_id] = Claim()
    return sessions[session_id]


def resolve_claim(session_id: str, claim_state: dict | str | None) -> Claim:
    """Prefer explicit client-held state (serverless-safe), fallback to memory."""
    parsed: dict | None = None
    if isinstance(claim_state, dict) and claim_state:
        parsed = claim_state
    elif isinstance(claim_state, str) and claim_state.strip():
        try:
            obj = json.loads(claim_state)
            if isinstance(obj, dict) and obj:
                parsed = obj
        except Exception:
            parsed = None
    if parsed:
        claim = Claim.from_dict(parsed)
        sessions[session_id] = claim
        return claim
    return get_claim(session_id)


def turn_response(
    claim: Claim,
    transcript: str,
    notes: list[str],
    detected_language: str | None = None,
) -> dict:
    prompt = claim.next_prompt()
    ready = (
        not claim.missing()
        and not claim.unconfirmed_ids()
        and not claim.clarification_needed
        and not claim.paused_for_injury
        and not claim.completed
    )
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
    return {
        "ok": True,
        "gnani_key_configured": gnani.has_key(),
        "demo_mode": not gnani.has_key(),
    }


@app.post("/api/session")
def new_session():
    sid = secrets.token_urlsafe(12)
    claim = get_claim(sid)
    return {
        "session_id": sid,
        **turn_response(claim, "", [])
        | {
            "agent_text": (
                "Hello, I will help you file your motor insurance claim. "
                "First, is anyone hurt?"
            )
        },
    }


class TextTurn(BaseModel):
    session_id: str
    text: str
    language: str = "en-IN"
    claim_state: dict | None = None  # client-held state for serverless


@app.post("/api/turn/text")
def text_turn(body: TextTurn):
    """Typed fallback (demo mode / judges without a mic). Same state machine."""
    claim = resolve_claim(body.session_id, body.claim_state)
    return process_utterance(claim, body.text, session_id=body.session_id)


@app.post("/api/turn/audio")
async def audio_turn(
    session_id: str = Form(...),
    language: str = Form("indic-auto"),
    claim_state: str = Form(""),
    audio: UploadFile = File(...),
):
    if not gnani.has_key():
        raise HTTPException(
            503,
            "GNANI_API_KEY not configured — demo mode: use the typed input instead.",
        )
    claim = resolve_claim(session_id, claim_state)
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Empty audio upload.")
    try:
        result = await asyncio.to_thread(
            gnani.transcribe, data, audio.filename or "audio.webm", language
        )
    except Exception as exc:  # surface Gnani errors plainly, keep session alive
        raise HTTPException(502, f"Gnani STT failed: {exc}") from exc

    transcript = (result.get("transcript") or "").strip()
    detected_lang = result.get("detected_language_code")
    if not transcript:
        return empty_stt_response(claim, detected_lang)
    return process_utterance(
        claim,
        transcript,
        detected_lang,
        session_id=session_id,
    )


def empty_stt_response(claim: Claim, detected_language: str | None = None) -> dict:
    resp = turn_response(claim, "", ["stt_empty"], detected_language)
    resp["agent_text"] = EMPTY_STT_PROMPT
    return resp


@app.websocket("/api/stt/stream")
async def stt_stream_ws(
    websocket: WebSocket,
    session_id: str = "anon",
    language: str = "indic-auto",
    sample_rate: int = 16000,
):
    """Realtime WebSocket bridge from browser PCM16 mic stream to Gnani Prisma v3.0."""
    await websocket.accept()
    if not gnani.has_key():
        await websocket.send_json(
            {
                "type": "error",
                "demo_mode": True,
                "message": "GNANI_API_KEY not configured — demo mode: use typed input.",
            }
        )
        await websocket.close(code=1008)
        return

    if sample_rate not in (8000, 16000, 44100, 48000):
        sample_rate = 16000

    claim = get_claim(session_id)
    try:
        stt = gnani.create_stt_stream(language_code=language, sample_rate=sample_rate)
        await stt.connect()
    except Exception as exc:
        await websocket.send_json({"type": "error", "message": f"Gnani stream connect failed: {exc}"})
        await websocket.close(code=1011)
        return

    await websocket.send_json({"type": "connected"})

    transcripts: list[str] = []
    detected_lang: str | None = None
    pcm_buffer = bytearray()
    frame_tail = bytearray()
    stop_event = asyncio.Event()

    async def forward_events() -> None:
        nonlocal detected_lang
        try:
            async for event in stt:
                cls_name = type(event).__name__
                if cls_name == "StreamTranscriptEvent":
                    text = (getattr(event, "text", "") or "").strip()
                    lang = getattr(event, "detected_language_code", None)
                    if lang:
                        detected_lang = lang
                    if text:
                        transcripts.append(text)
                        await websocket.send_json(
                            {
                                "type": "transcript",
                                "text": text,
                                "detected_language_code": detected_lang,
                            }
                        )
                elif cls_name == "StreamProcessingEvent":
                    await websocket.send_json({"type": "processing"})
                elif cls_name == "StreamErrorEvent":
                    await websocket.send_json(
                        {"type": "error", "message": getattr(event, "message", "STT stream error")}
                    )
        except Exception:
            pass

    recv_task = asyncio.create_task(forward_events())

    try:
        while not stop_event.is_set():
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                chunk = msg["bytes"]
                if not chunk:
                    continue
                pcm_buffer.extend(chunk)
                frame_tail.extend(chunk)
                while len(frame_tail) >= 1024:
                    frame = bytes(frame_tail[:1024])
                    del frame_tail[:1024]
                    if stt.is_connected:
                        await stt.send_audio(frame)
            elif msg.get("text") is not None:
                try:
                    ctrl = json.loads(msg["text"])
                except Exception:
                    continue
                ctype = ctrl.get("type")
                if ctrl.get("claim_state"):
                    claim = resolve_claim(session_id, ctrl["claim_state"])
                if ctype == "stop":
                    stop_event.set()
                    break

        # Flush tail + ~640ms of silence frames so server VAD finalizes the utterance.
        if stt.is_connected:
            if frame_tail:
                padded = bytes(frame_tail) + b"\x00" * (1024 - len(frame_tail))
                frame_tail.clear()
                await stt.send_audio(padded)
            silence = b"\x00" * 1024
            for _ in range(20):
                if not stt.is_connected:
                    break
                await stt.send_audio(silence)
                await asyncio.sleep(0.025)
            await asyncio.sleep(0.9)

        with contextlib.suppress(Exception):
            await stt.close()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(recv_task, timeout=1.5)

        final_text = " ".join(t for t in transcripts if t).strip()
        # Fallback: if streaming VAD did not emit a segment on a valid recording,
        # transcribe the buffered PCM WAV via REST Prisma v3.0 so audio is never lost.
        if not final_text and len(pcm_buffer) >= 3200:
            wav_bytes = gnani.pcm16_to_wav(bytes(pcm_buffer), sample_rate=sample_rate)
            res = await asyncio.to_thread(gnani.transcribe, wav_bytes, "stream.wav", language)
            final_text = (res.get("transcript") or "").strip()
            detected_lang = res.get("detected_language_code") or detected_lang

        if not final_text:
            await websocket.send_json(
                {"type": "turn_result", **empty_stt_response(claim, detected_lang)}
            )
        else:
            turn = process_utterance(
                claim,
                final_text,
                detected_lang,
                session_id=session_id,
            )
            await websocket.send_json({"type": "turn_result", **turn})
    except WebSocketDisconnect:
        pass
    finally:
        if not recv_task.done():
            recv_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await recv_task
        with contextlib.suppress(Exception):
            await stt.close()
        with contextlib.suppress(Exception):
            await websocket.close()


def process_utterance(
    claim: Claim,
    text: str,
    detected_language: str | None = None,
    session_id: str = "",
) -> dict:
    text = (text or "").strip()
    if not text:
        return empty_stt_response(claim, detected_language)

    claim.transcript_log.append(text)
    # Submit intent only when everything is present, IDs confirmed, and no ambiguity/injury pause.
    if (
        is_submit_intent(text)
        and not claim.missing()
        and not claim.unconfirmed_ids()
        and not claim.clarification_needed
        and not claim.paused_for_injury
        and not claim.completed
    ):
        claim.completed = True
        claim.reference = "CLM-" + "".join(secrets.choice(string.digits) for _ in range(8))
        record = {
            "reference": claim.reference,
            "session_id": session_id,
            "fields": claim.fields,
            "confirmed_ids": sorted(claim.confirmed_ids),
            "transcript_log": claim.transcript_log[-50:],
            "demo_mode": not gnani.has_key(),
        }
        try:
            claim.storage_info = storage.save_claim(record)
            notes = ["submitted", f"persisted:{claim.storage_info['backend']}"]
        except Exception as exc:
            claim.storage_info = {"persisted": False, "error": str(exc)}
            notes = ["submitted", "persist_failed"]
        resp = turn_response(claim, text, notes, detected_language)
        resp["agent_text"] = (
            f"Your claim has been recorded with reference {claim.reference}. "
            "Our team will contact you for the next steps. I cannot confirm "
            "approval, amount, or fault — that is decided after inspection. "
            "Please keep photos of the damage and the other vehicle."
        )
        return resp

    extracted: dict[str, Any] = {}
    if gnani.has_key() and text:
        try:
            extracted = gnani.extract_fields(text, claim.fields)
        except Exception:
            extracted = regex_extract(text, claim.fields)  # never dead-end the caller
    else:
        extracted = regex_extract(text, claim.fields)
    notes = apply_extraction(claim, extracted, text)
    return turn_response(claim, text, notes, detected_language)


@app.get("/api/claims/{reference}")
def read_claim_record(reference: str):
    record = storage.get_claim_record(reference)
    if not record:
        raise HTTPException(404, "Claim reference not found.")
    return record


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
