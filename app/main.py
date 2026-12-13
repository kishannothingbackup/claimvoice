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
from .claim import (Claim, FIELD_LABELS, acknowledgement, apply_extraction,
                    bare_id_candidate, detect_emergency, detect_injury,
                    detect_intent, deterministic_extract, handle_intent,
                    is_vague_damage, is_vague_location,
                    normalize_policy_number, normalize_vehicle_number,
                    partial_id_candidate, redact_sensitive,
                    regex_extract)  # noqa: E402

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


def _finalize(claim: Claim, resp: dict, user_text: str) -> dict:
    """Record the turn in conversation history and refresh claim state."""
    claim.history = (claim.history + [
        {"user": user_text, "agent": resp["agent_text"]}])[-12:]
    resp["claim"] = claim.to_dict()
    return resp


def _intent_response(claim: Claim, text: str, agent_text: str,
                     notes: list[str],
                     detected_language: str | None) -> dict:
    resp = turn_response(claim, text, notes, detected_language)
    resp["agent_text"] = agent_text
    return _finalize(claim, resp, text)


def process_utterance(claim: Claim, text: str,
                      detected_language: str | None = None) -> dict:
    text = (text or "").strip()
    text, sensitive = redact_sensitive(text)
    claim.transcript_log.append(text)
    low = text.lower()
    if sensitive:
        return _intent_response(
            claim, text,
            "Please never share an OTP, password, PIN or bank details — "
            "I have not stored that, and no insurer will ask for it. "
            f"{claim.next_prompt()}",
            ["sensitive_redacted"], detected_language)
    if claim.cancelled and detect_intent(text) != "start_over":
        return _intent_response(claim, text, claim.next_prompt(),
                                ["cancelled"], detected_language)

    # Injury/emergency safety first: no intent path may swallow it.
    if (detect_injury(text) or detect_emergency(text)) \
            and not claim.paused_for_injury:
        before = {k: (list(v) if isinstance(v, list) else v)
                  for k, v in claim.fields.items()}
        notes = apply_extraction(claim, {}, text, claim.pending_field())
        return _finalize(claim, turn_response(
            claim, text, notes, detected_language,
            acknowledgement(before, claim, notes, {})), text)

    # Submit intent: complete only when nothing missing/skipped/unconfirmed.
    if low in ("submit", "file", "submit claim", "file claim"):
        if (not claim.missing() and not claim.unconfirmed_ids()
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
            return _finalize(claim, resp, text)
        missing = claim.missing()
        if missing:
            names = ", ".join(FIELD_LABELS[f].lower() for f in missing)
            return _intent_response(
                claim, text,
                f"We are almost there — I still need: {names}. "
                f"{claim.next_prompt()}",
                ["submit_blocked_missing"], detected_language)
        return _intent_response(
            claim, text,
            f"Almost done — please confirm the ID numbers first. "
            f"{claim.next_prompt()}",
            ["submit_blocked_unconfirmed"], detected_language)

    pending_field = claim.pending_field()

    # 1) Conversational intent before extraction ("i dont remember", help,
    #    why, repeat, greeting, skip). While paused for injury, only the
    #    resume path in apply_extraction may proceed.
    intent = detect_intent(text)
    extra_ack = ""
    # Provisional vague answer: "continue/skip" accepts it as-is.
    if claim.provisional and not claim.paused_for_injury and (
            intent in ("skip", "dont_know")
            or low in ("continue", "ok", "okay", "that's all", "thats all")):
        for f, value in list(claim.provisional.items()):
            claim.fields[f] = value
            claim.skipped.discard(f)
            claim.field_history.append(f)
            claim.last_updated_field = f
        claim.provisional = {}
        return _intent_response(
            claim, text,
            f"Okay, I have noted that. {claim.next_prompt()}",
            ["provisional_accepted"], detected_language)
    if claim.provisional and intent is None:
        claim.provisional = {}  # refined answer replaces the vague one
    if intent and not claim.paused_for_injury:
        # Intent + claim details in one breath ("not my car, KL 07 AB
        # 1234"): note the context, still extract the details.
        det_probe = deterministic_extract(text, pending_field)
        contextual = {
            "borrowed": ("vehicle_borrowed",
                         "That's fine, I have noted the vehicle is borrowed."),
            "expired": ("policy_expired",
                        "I have noted the policy may be expired; the insurer "
                        "will verify, and I cannot promise the outcome."),
            "duplicate": ("duplicate_claim",
                          "I have noted a claim may already be filed for this."),
            "uninsured": ("uninsured",
                          "I have noted there may be no active policy."),
            "human": ("human_requested",
                      "I have noted you would like a human to follow up."),
            "angry": (None, "I'm sorry this is frustrating."),
            "privacy": (None, "I only ask for claim details, never OTPs or "
                              "passwords."),
            "document": (None, "I can't read the document, but thank you."),
            "wrong": (None, ""),
            "greeting": (None, "Hello! I hope you are safe."),
            "help": (None, ""),
        }
        if det_probe and intent in ("dont_know", "skip") \
                and pending_field not in (None, "anyone_hurt"):
            claim.skipped.add(pending_field)
            extra_ack = (f"No problem, we'll skip the "
                         f"{FIELD_LABELS[pending_field].lower()} for now.")
            return _extract_and_reply(claim, text, text, pending_field,
                                      detected_language, extra_ack=extra_ack)
        substantive_probe = {k: v for k, v in det_probe.items()
                             if k not in ("anyone_hurt", "third_party")}
        if substantive_probe and intent in contextual:
            flag, extra_ack = contextual[intent]
            if flag:
                claim.context[flag] = True
            return _extract_and_reply(claim, text, text, pending_field,
                                      detected_language, extra_ack=extra_ack)
        agent_text, notes = handle_intent(claim, intent, pending_field)
        return _intent_response(claim, text, agent_text, notes,
                                detected_language)

    # 2) Half-spelled ID: acknowledge the fragment, ask to continue; a
    #    following fragment completes it ("m" -> "X456789" = MX456789).
    if not claim.paused_for_injury and pending_field in (
            "policy_number", "vehicle_number"):
        fragment = partial_id_candidate(text, pending_field)
        prior = claim.partial_id if claim.partial_id and \
            claim.partial_id.get("field") == pending_field else None
        if fragment:
            combined = (prior["value"] if prior else "") + fragment
            valid = (normalize_policy_number(combined)[1]
                     if pending_field == "policy_number"
                     else normalize_vehicle_number(combined)[1])
            if not valid:
                claim.partial_id = {"field": pending_field, "value": combined}
                claim.miss_streak = 0
                label = FIELD_LABELS[pending_field].lower()
                return _intent_response(
                    claim, text,
                    f"Got {', '.join(combined)} so far for the {label}. "
                    f"Please continue spelling the rest, slowly.",
                    ["partial_id"], detected_language)
            # Combined fragment is now a complete ID: fall through with it.
            text_for_extract = combined
            claim.partial_id = None
            return _extract_and_reply(claim, text, text_for_extract,
                                      pending_field, detected_language,
                                      forced={pending_field: combined})
        if prior:
            # User answered with a fresh complete ID or something else.
            candidate = bare_id_candidate(text)
            if candidate:
                combined = prior["value"] + candidate
                valid_combined = (
                    normalize_policy_number(combined)[1]
                    if pending_field == "policy_number"
                    else normalize_vehicle_number(combined)[1])
                valid_alone = (
                    normalize_policy_number(candidate)[1]
                    if pending_field == "policy_number"
                    else normalize_vehicle_number(candidate)[1])
                claim.partial_id = None
                if valid_combined and len(combined) <= 20 and (
                        not valid_alone
                        or not candidate.startswith(prior["value"])):
                    return _extract_and_reply(
                        claim, text, combined, pending_field,
                        detected_language, forced={pending_field: combined})
            else:
                claim.partial_id = None

    return _extract_and_reply(claim, text, text, pending_field,
                              detected_language)


def _extract_and_reply(claim: Claim, text: str, extract_text: str,
                       pending_field: str | None,
                       detected_language: str | None,
                       forced: dict | None = None,
                       extra_ack: str = "") -> dict:
    # Vague location/damage: ask once for specifics, accept as-is after.
    if not claim.paused_for_injury and not claim.fields.get("location") \
            and is_vague_location(extract_text):
        claim.provisional = {"location": extract_text.strip()}
        return _intent_response(
            claim, text,
            "Got it. Could you add a nearby landmark, junction or shop? "
            "Or say 'continue' and I will note it as you said. "
            + ("" if pending_field == "location"
               else claim.next_prompt()),
            ["vague_location"], detected_language)
    if not claim.paused_for_injury and not claim.fields.get("damaged_parts") \
            and is_vague_damage(extract_text):
        claim.provisional = {"damaged_parts": ["general damage"]}
        return _intent_response(
            claim, text,
            "Understood. Which parts exactly — for example bumper, "
            "headlight, mirror or door? Or say 'continue' and I will "
            "note general damage. "
            + ("" if pending_field == "damaged_parts"
               else claim.next_prompt()),
            ["vague_damage"], detected_language)
    # 3) Deterministic-first: IDs, dates, yes/no, injury by rules.
    extracted = deterministic_extract(extract_text, pending_field)
    if forced:
        extracted.update(forced)
    # Date without a time: ask for the time instead of moving on.
    if pending_field == "incident_datetime" and not claim.paused_for_injury:
        dt = extracted.get("incident_datetime")
        if dt and not any(c.isdigit() for c in dt):
            claim.partial_datetime = dt
            extracted.pop("incident_datetime", None)
            return _intent_response(
                claim, text,
                f"Got it — {dt}. Around what time did it happen?",
                ["partial_datetime"], detected_language)
        if claim.partial_datetime and dt:
            if any(w in dt.lower() for w in
                   ("today", "yesterday", "tomorrow", "last night",
                    "this morning", "this evening")):
                claim.partial_datetime = None  # full answer supersedes
            else:
                extracted["incident_datetime"] = (
                    f"{claim.partial_datetime} {dt}")
                claim.partial_datetime = None
    # Anti-loop: after 2 failed datetime re-asks, accept the caller's own
    # words as an approximate datetime rather than asking a third time.
    if pending_field == "incident_datetime" and not claim.paused_for_injury \
            and "incident_datetime" not in extracted \
            and claim.last_miss_field == "incident_datetime" \
            and claim.miss_streak >= 2 and len(extract_text.split()) >= 2:
        raw = extract_text.strip().strip(".")
        extracted["incident_datetime"] = (
            f"{claim.partial_datetime} {raw} (approx)"
            if claim.partial_datetime else f"{raw} (approx)")
        claim.partial_datetime = None
    # 4) Evon only for free-text, and only on substantive utterances.
    free_missing = [f for f in ("location", "damaged_parts", "third_party")
                    if claim.fields.get(f) in (None, "", [])]
    substantive = len(extract_text.split()) >= 4
    if gnani.has_key() and substantive and free_missing \
            and not claim.paused_for_injury:
        try:
            evon = gnani.extract_fields(extract_text, claim.fields,
                                        pending_field,
                                        history=claim.history[-6:])
        except Exception:
            evon = regex_extract(extract_text, pending_field)
        for key, value in (evon or {}).items():
            if key not in ("location", "damaged_parts", "third_party"):
                continue
            if key == "damaged_parts":
                merged = list(dict.fromkeys(
                    (extracted.get(key) or []) +
                    [str(x) for x in (value if isinstance(value, list)
                                      else [value])]))
                extracted[key] = merged
            elif key not in extracted:
                extracted[key] = value
    elif not gnani.has_key():
        for key, value in regex_extract(extract_text, pending_field).items():
            extracted.setdefault(key, value)

    # A plate given while answering third-party is the OTHER vehicle,
    # never overwrite the caller's own vehicle number with it.
    if extracted.get("vehicle_number") and (
            pending_field == "third_party"
            or any(w in extract_text.lower() for w in
                   ("other vehicle", "another car", "third party",
                    "his car", "her car", "their car"))):
        other = extracted.pop("vehicle_number")
        formatted, valid = normalize_vehicle_number(str(other))
        extracted["third_party"] = (
            f"Yes, other vehicle {formatted}" if valid else "Yes")
    before = {k: (list(v) if isinstance(v, list) else v)
              for k, v in claim.fields.items()}
    miss_before = claim.miss_streak if claim.last_miss_field == pending_field else 0
    notes = apply_extraction(claim, extracted, extract_text, pending_field)
    progressed = before != claim.fields or any(
        n.endswith("_confirmed") or n in ("resumed", "injury_detected")
        for n in notes)
    if progressed:
        claim.miss_streak = 0
        claim.last_miss_field = None
    else:
        claim.miss_streak = miss_before + 1
        claim.last_miss_field = pending_field
    for f, old in before.items():
        if claim.fields.get(f) != old and claim.fields.get(f) not in (
                None, "", []):
            claim.field_history.append(f)
            claim.last_updated_field = f
    ack = acknowledgement(before, claim, notes, extracted,
                          pending_field=pending_field,
                          miss_streak=miss_before)
    if extra_ack:
        ack = f"{extra_ack} {ack}"
    resp = turn_response(claim, text, notes, detected_language, ack)
    return _finalize(claim, resp, text)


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
    return FileResponse(
        ROOT / "static" / "index.html",
        headers={"Cache-Control": "no-cache"},
    )


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
