"""DHWANI backend: FastAPI + in-memory / client-held claim sessions."""
from __future__ import annotations

import json
import re
import secrets
import string
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv()

from . import extras, gnani, reconstruction, storage  # noqa: E402
from .claim import (  # noqa: E402
    AFFIRM,
    CORRECTION_HINT,
    FIELDS,
    Claim,
    FIELD_LABELS,
    FOLLOW_UPS,
    POLICY_MENTION,
    VEHICLE_MENTION,
    acknowledgement,
    apply_extraction,
    bare_id_candidate,
    build_extraction_results,
    detect_emergency,
    detect_injury,
    detect_intent,
    deterministic_extract,
    format_human_accident_datetime,
    handle_intent,
    is_vague_damage,
    is_vague_location,
    normalize_policy_number,
    normalize_vehicle_number,
    parse_accident_datetime,
    partial_id_candidate,
    redact_sensitive,
    regex_extract,
    resolve_explicit_ui_lang,
)

ROOT = Path(__file__).resolve().parent.parent
app = FastAPI(
    title="DHWANI — Speak · Claim · Drive Safe",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob: data:; "
    "connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'; upgrade-insecure-requests"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": (
        "microphone=(self), camera=(), geolocation=(self), payment=(), "
        "usb=(), bluetooth=(), accelerometer=(), gyroscope=(), magnetometer=()"
    ),
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains; preload",
}


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

sessions: dict[str, Claim] = {}

PROMISE_RE = re.compile(r"\b(guaranteed|approved|will be paid|you will get)\b", re.I)


def get_claim(session_id: str) -> Claim:
    if session_id not in sessions:
        sessions[session_id] = Claim()
    return sessions[session_id]


def turn_response(
    claim: Claim,
    transcript: str,
    notes: list[str],
    detected_language: str | None = None,
    ack: str = "",
    active_field: str | None = None,
    extraction_results: list[dict] | None = None,
    language: str | None = None,
) -> dict:
    # Acknowledge what was understood before asking the next question.
    nxt = claim.next_prompt(language=language)
    prompt = f"{ack} {nxt}" if ack else nxt
    ready = (
        not claim.missing()
        and not claim.unconfirmed_ids()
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
        "active_field": active_field if active_field is not None else claim.pending_field(),
        "extraction_results": extraction_results or [],
        "claim": claim.to_dict(),
        # Accident reconstruction scene diagram, rebuilt from the caller's
        # own narrative + captured fields on every turn.
        "reconstruction": reconstruction.reconstruction(
            {**claim.to_dict(),
             "third_party_vehicle_registration":
                 claim.third_party_vehicle_registration},
            " ".join(claim.transcript_log),
        ),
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
                "Hello, I will help you file your motor insurance "
                "claim. First, is anyone hurt?"
            )
        },
    }


class TextTurn(BaseModel):
    session_id: str
    text: str
    language: str = "en-IN"
    claim_state: dict | None = None  # client-held state for serverless
    target_field: str | None = None
    mode: str = ""  # "one_shot": whole claim in one voice note / message


@app.post("/api/turn/text")
def text_turn(body: TextTurn):
    """Typed fallback (demo mode / judges without a mic). Same state machine."""
    claim = (
        Claim.from_dict(body.claim_state)
        if body.claim_state and body.claim_state.get("fields")
        else get_claim(body.session_id)
    )
    sessions[body.session_id] = claim
    return process_utterance(
        claim,
        body.text,
        language=body.language,
        target_field=body.target_field,
        session_id=body.session_id,
        one_shot=body.mode == "one_shot",
    )


@app.post("/api/turn/audio")
async def audio_turn(
    session_id: str = Form(...),
    language: str = Form("indic-auto"),
    claim_state: str = Form(""),
    target_field: str = Form(""),
    mode: str = Form(""),
    audio: UploadFile = File(...),
):
    if not gnani.has_key():
        raise HTTPException(
            503,
            "Voice service is in demo mode: use the typed input instead.",
        )
    try:
        parsed_state = json.loads(claim_state) if claim_state else None
        claim = (
            Claim.from_dict(parsed_state)
            if isinstance(parsed_state, dict) and parsed_state.get("fields")
            else get_claim(session_id)
        )
    except Exception:
        claim = get_claim(session_id)
    sessions[session_id] = claim
    data = await audio.read()
    if not data or len(data) < 2000:
        return process_utterance(
            claim,
            "",
            detected_language=None,
            language=language,
            target_field=target_field or None,
            session_id=session_id,
        )
    try:
        result = gnani.transcribe(data, audio.filename or "audio.wav", language)
    except Exception as exc:  # surface Gnani errors plainly, keep session alive
        raise HTTPException(502, "Voice processing failed. Please try again.") from exc
    return process_utterance(
        claim,
        result["transcript"],
        detected_language=result.get("detected_language_code"),
        language=language,
        target_field=target_field or None,
        session_id=session_id,
        one_shot=mode == "one_shot",
    )


@app.get("/api/claim/{reference}")
def fetch_claim_by_reference(reference: str):
    """Retrieve a submitted claim record by reference ID from durable storage or active sessions."""
    record = storage.get_claim_record(reference)
    if record:
        return record
    for sid_key, c in sessions.items():
        if c.completed and c.reference == reference:
            return {
                "reference": c.reference,
                "session_id": sid_key,
                **c.to_dict(),
            }
    raise HTTPException(404, "Claim reference not found.")


def _finalize(claim: Claim, resp: dict, user_text: str) -> dict:
    """Record the turn in conversation history and refresh claim state."""
    claim.history = (
        claim.history + [{"user": user_text, "agent": resp["agent_text"]}]
    )[-12:]
    resp["claim"] = claim.to_dict()
    return resp


def _intent_response(
    claim: Claim,
    text: str,
    agent_text: str,
    notes: list[str],
    detected_language: str | None,
    language: str | None = None,
) -> dict:
    resp = turn_response(claim, text, notes, detected_language, language=language)
    resp["agent_text"] = agent_text
    return _finalize(claim, resp, text)


def _active_language(
    language: str | None,
    detected_language: str | None,
    claim: Claim,
) -> str:
    if language and language != "indic-auto":
        return language
    if detected_language:
        return detected_language
    if claim.preferred_language:
        return claim.preferred_language
    return "en-IN"


def _safe_llm_reply(reply: str, fallback: str) -> str:
    text = (reply or "").strip()
    if not text or PROMISE_RE.search(text):
        return fallback
    return text


def _one_shot_summary(claim: Claim) -> dict:
    """What one voice note captured, what is still missing/unconfirmed."""
    filled = [f for f in FIELDS
              if claim.fields.get(f) not in (None, "", [])]
    return {
        "filled": filled,
        "filled_count": len(filled),
        "total": len(FIELDS),
        "missing": claim.missing(),
        "unconfirmed_ids": claim.unconfirmed_ids(),
    }


def process_utterance(
    claim: Claim,
    text: str,
    detected_language: str | None = None,
    language: str = "en-IN",
    target_field: str | None = None,
    session_id: str = "",
    reference_dt: datetime | None = None,
    one_shot: bool = False,
) -> dict:
    # One-shot voice-note intake: the caller tells everything in a single
    # recording (up to 60 s). No pending question may bias extraction, no
    # conversational intent may swallow the narrative, and afterwards we
    # only ask for what is missing plus ID confirmation. Injury/sensitive
    # handling above/below still runs first, exactly as in guided mode.
    if one_shot:
        target_field = None
    text = (text or "").strip()
    text, sensitive = redact_sensitive(text)
    claim.transcript_log.append(text)
    low = text.lower()
    explicit_ui_selected = language if (language and language != "indic-auto") else None
    active_lang = _active_language(language, detected_language, claim)
    # Live language switch: detect from this turn's text (romanised HI/ML/TA
    # included); a confident non-English detection wins over a stale selector.
    _detected_text_lang = extras.detect_language(text) if text else None
    if _detected_text_lang and _detected_text_lang != "en-IN":
        active_lang = _detected_text_lang
        detected_language = detected_language or _detected_text_lang
        claim.preferred_language = _detected_text_lang
    has_ml_script = bool(re.search(r"[\u0d00-\u0d7f]", text))
    prompt_lang = explicit_ui_selected or ("ml-IN" if has_ml_script else active_lang)
    explicit_target = (
        target_field
        if (target_field in FIELDS or target_field == "third_party_vehicle_registration")
        else None
    )

    if sensitive:
        return _intent_response(
            claim,
            text,
            "Please never share an OTP, password, PIN or bank details — "
            "I have not stored that, and no insurer will ask for it. "
            f"{claim.next_prompt()}",
            ["sensitive_redacted"],
            detected_language,
        )
    if claim.cancelled and detect_intent(text) != "start_over":
        return _intent_response(
            claim,
            text,
            claim.next_prompt(),
            ["cancelled"],
            detected_language,
        )

    # Injury/emergency safety first: no intent path may swallow it.
    if (detect_injury(text) or detect_emergency(text)) and not claim.paused_for_injury:
        before = {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in claim.fields.items()
        }
        notes = apply_extraction(claim, {}, text, claim.pending_field())
        resp = turn_response(
            claim,
            text,
            notes,
            detected_language,
            acknowledgement(before, claim, notes, {}),
        )
        if one_shot:
            resp["one_shot"] = _one_shot_summary(claim)
            resp["notes"] = resp["notes"] + ["one_shot"]
        return _finalize(claim, resp, text)

    # Submit intent: complete only when nothing missing/skipped/unconfirmed.
    if low in ("submit", "file", "submit claim", "file claim", "confirm and submit"):
        if (
            not claim.missing()
            and not claim.unconfirmed_ids()
            and not claim.paused_for_injury
        ):
            claim.completed = True
            claim.reference = "CLM-" + "".join(
                secrets.choice(string.digits) for _ in range(8)
            )
            record = {
                "reference": claim.reference,
                "session_id": session_id,
                "accident_date": claim.accident_date,
                "accident_time": claim.accident_time,
                "accident_datetime_meta": claim.accident_datetime_meta,
                "third_party_involved": claim.third_party_involved,
                "third_party_vehicle_registration": claim.third_party_vehicle_registration,
                "third_party_vehicle_registration_confirmed": bool(
                    claim.third_party_vehicle_registration_confirmed
                    or "third_party_vehicle_registration" in claim.confirmed_ids
                ),
                "fields": {
                    k: (list(v) if isinstance(v, list) else v)
                    for k, v in claim.fields.items()
                },
                "confirmed_ids": sorted(claim.confirmed_ids),
                "context": dict(claim.context),
                "transcript_log": list(claim.transcript_log),
            }
            try:
                storage_meta = storage.save_claim(record)
            except Exception as exc:
                storage_meta = {"persisted": False, "error": str(exc)[:120]}
            try:
                extras.add_claim({**record, "reference": None,
                                  "narrative": " ".join(claim.transcript_log),
                                  "user_reference": claim.reference,
                                  "status": "Submitted"})
            except Exception:
                pass
            resp = turn_response(claim, text, ["submitted"], detected_language)
            resp["storage"] = storage_meta
            resp["agent_text"] = (
                f"Your claim has been recorded with reference {claim.reference}. "
                "Our team will contact you for the next steps. I cannot confirm "
                "approval, amount, or fault — that is decided after inspection. "
                "Please keep photos of the damage and the other vehicle."
            )
            return _finalize(claim, resp, text)
        missing = claim.missing()
        if missing:
            names = ", ".join(FIELD_LABELS[f].lower() for f in missing)
            return _intent_response(
                claim,
                text,
                f"We are almost there — I still need: {names}. "
                f"{claim.next_prompt()}",
                ["submit_blocked_missing"],
                detected_language,
            )
        return _intent_response(
            claim,
            text,
            "Almost done — please confirm the ID numbers first. "
            f"{claim.next_prompt()}",
            ["submit_blocked_unconfirmed"],
            detected_language,
        )

    pending_field = None if one_shot else (explicit_target or claim.pending_field())
    explicit_target_correction = bool(
        explicit_target and (
            (explicit_target == "third_party_vehicle_registration" and claim.third_party_vehicle_registration)
            or claim.fields.get(explicit_target) not in (None, "", [])
        )
    )

    # 1) Conversational intent before extraction ("i dont remember", help,
    #    question, why, repeat, greeting, skip). While paused for injury, only
    #    the resume path in apply_extraction may proceed.
    intent = detect_intent(text)
    extra_ack = ""
    if claim.provisional and not claim.paused_for_injury and (
        intent in ("skip", "dont_know")
        or low in ("continue", "ok", "okay", "that's all", "thats all")
    ):
        for f, value in list(claim.provisional.items()):
            claim.fields[f] = value
            claim.skipped.discard(f)
            claim.field_history.append(f)
            claim.last_updated_field = f
        claim.provisional = {}
        return _intent_response(
            claim,
            text,
            f"Okay, I have noted that. {claim.next_prompt()}",
            ["provisional_accepted"],
            detected_language,
        )
    if claim.provisional and intent is None:
        claim.provisional = {}

    # Partial date already captured (e.g. "Yesterday evening" or "2024 ജനുവരി 5"):
    # - If caller confirms without giving time yet -> mark confirmed & ask only for time
    # - If caller skips exact clock time -> keep resolved calendar date cleanly
    if (
        pending_field == "incident_datetime"
        and not claim.paused_for_injury
        and claim.partial_datetime_meta
        and claim.partial_datetime_meta.get("accident_date")
        and claim.partial_datetime_meta.get("status") == "needs_time"
    ):
        if intent in ("dont_know", "skip"):
            meta = dict(claim.partial_datetime_meta)
            meta["time_is_approximate"] = True
            meta["status"] = "complete"
            claim.accident_date = meta["accident_date"]
            claim.accident_time = meta.get("accident_time")
            claim.accident_datetime_meta = meta
            claim.fields["incident_datetime"] = format_human_accident_datetime(
                claim.accident_date, claim.accident_time, meta
            )
            claim.skipped.discard("incident_datetime")
            claim.field_history.append("incident_datetime")
            claim.last_updated_field = "incident_datetime"
            claim.partial_datetime = None
            claim.partial_datetime_meta = None
            if resolve_explicit_ui_lang(active_lang) == "ml":
                dt_ml = format_human_accident_datetime(
                    claim.accident_date, claim.accident_time, meta, lang_bucket="ml"
                )
                msg = f"കുഴപ്പമില്ല — {dt_ml} എന്ന് രേഖപ്പെടുത്തി. {claim.next_prompt(language=active_lang)}"
            else:
                msg = f"No problem — I have noted {claim.fields['incident_datetime']}. {claim.next_prompt(language=active_lang)}"
            return _intent_response(
                claim,
                text,
                msg,
                ["partial_datetime_completed_approx"],
                detected_language,
                language=active_lang,
            )
        dt_probe = parse_accident_datetime(
            text, pending_field, reference_dt=reference_dt, language=active_lang
        )
        if (
            len(low.split()) <= 4
            and AFFIRM.search(low)
            and not CORRECTION_HINT.search(low)
            and dt_probe.get("status") == "none"
            and not deterministic_extract(text, pending_field)
        ):
            claim.partial_datetime_meta["confirmed"] = True
            msg = (
                "നന്ദി, തീയതി ഉറപ്പിച്ചു! അപകടം ഏകദേശം എത്ര മണിക്കാണ് നടന്നത്?"
                if resolve_explicit_ui_lang(active_lang) == "ml"
                else f"Great, confirmed {claim.partial_datetime or claim.accident_date}. Around what time did it happen?"
            )
            return _intent_response(
                claim,
                text,
                msg,
                ["datetime_date_confirmed_needs_time"],
                detected_language,
                language=active_lang,
            )

    if intent and not claim.paused_for_injury and not one_shot:
        det_probe = deterministic_extract(text, pending_field)
        contextual = {
            "borrowed": (
                "vehicle_borrowed",
                "That's fine, I have noted the vehicle is borrowed.",
            ),
            "expired": (
                "policy_expired",
                "I have noted the policy may be expired; the insurer "
                "will verify, and I cannot promise the outcome.",
            ),
            "duplicate": (
                "duplicate_claim",
                "I have noted a claim may already be filed for this.",
            ),
            "uninsured": (
                "uninsured",
                "I have noted there may be no active policy.",
            ),
            "human": (
                "human_requested",
                "I have noted you would like a human to follow up.",
            ),
            "angry": (None, "I'm sorry this is frustrating."),
            "privacy": (
                None,
                "I only ask for claim details, never OTPs or passwords.",
            ),
            "document": (None, "I can't read the document, but thank you."),
            "wrong": (None, ""),
            "greeting": (None, "Hello! I hope you are safe."),
            "help": (None, ""),
        }
        if (
            det_probe
            and intent in ("dont_know", "skip")
            and pending_field not in (None, "anyone_hurt", "third_party_vehicle_registration")
        ):
            claim.skipped.add(pending_field)
            extra_ack = (
                f"No problem, we'll skip the "
                f"{FIELD_LABELS[pending_field].lower()} for now."
            )
            return _extract_and_reply(
                claim,
                text,
                text,
                pending_field,
                detected_language,
                extra_ack=extra_ack,
                language=active_lang,
                explicit_target=explicit_target,
                explicit_correction=explicit_target_correction,
            )
        substantive_probe = {
            k: v
            for k, v in det_probe.items()
            if k not in ("anyone_hurt", "third_party")
        }
        if substantive_probe and intent in contextual:
            flag, extra_ack = contextual[intent]
            if flag:
                claim.context[flag] = True
            return _extract_and_reply(
                claim,
                text,
                text,
                pending_field,
                detected_language,
                extra_ack=extra_ack,
                language=prompt_lang,
                explicit_target=explicit_target,
                explicit_correction=explicit_target_correction,
            )
        agent_text, notes = handle_intent(
            claim, intent, pending_field, language=active_lang, prompt_language=prompt_lang
        )
        return _intent_response(claim, text, agent_text, notes, detected_language, language=prompt_lang)

    # 2) Half-spelled ID: acknowledge fragment, combine on follow-up.
    if not claim.paused_for_injury and pending_field in (
        "policy_number",
        "vehicle_number",
    ):
        fragment = partial_id_candidate(text, pending_field)
        prior = (
            claim.partial_id
            if claim.partial_id and claim.partial_id.get("field") == pending_field
            else None
        )
        if fragment:
            combined = (prior["value"] if prior else "") + fragment
            valid = (
                normalize_policy_number(combined)[1]
                if pending_field == "policy_number"
                else normalize_vehicle_number(combined)[1]
            )
            if not valid:
                claim.partial_id = {"field": pending_field, "value": combined}
                claim.miss_streak = 0
                label = FIELD_LABELS[pending_field].lower()
                return _intent_response(
                    claim,
                    text,
                    f"Got {', '.join(combined)} so far for the {label}. "
                    "Please continue spelling the rest, slowly.",
                    ["partial_id"],
                    detected_language,
                )
            claim.partial_id = None
            return _extract_and_reply(
                claim,
                text,
                combined,
                pending_field,
                detected_language,
                forced={pending_field: combined},
                language=prompt_lang,
                explicit_target=explicit_target,
                explicit_correction=explicit_target_correction,
            )
        if prior:
            candidate = bare_id_candidate(text)
            if candidate:
                combined = prior["value"] + candidate
                valid_combined = (
                    normalize_policy_number(combined)[1]
                    if pending_field == "policy_number"
                    else normalize_vehicle_number(combined)[1]
                )
                valid_alone = (
                    normalize_policy_number(candidate)[1]
                    if pending_field == "policy_number"
                    else normalize_vehicle_number(candidate)[1]
                )
                claim.partial_id = None
                if valid_combined and len(combined) <= 20 and (
                    not valid_alone or not candidate.startswith(prior["value"])
                ):
                    return _extract_and_reply(
                        claim,
                        text,
                        combined,
                        pending_field,
                        detected_language,
                        forced={pending_field: combined},
                        language=prompt_lang,
                        explicit_target=explicit_target,
                        explicit_correction=explicit_target_correction,
                    )
            else:
                claim.partial_id = None

    return _extract_and_reply(
        claim,
        text,
        text,
        pending_field,
        detected_language,
        language=prompt_lang,
        explicit_target=explicit_target,
        explicit_correction=explicit_target_correction,
        reference_dt=reference_dt,
        one_shot=one_shot,
    )


def _extract_and_reply(
    claim: Claim,
    text: str,
    extract_text: str,
    pending_field: str | None,
    detected_language: str | None,
    forced: dict | None = None,
    extra_ack: str = "",
    language: str = "en-IN",
    explicit_target: str | None = None,
    explicit_correction: bool = False,
    reference_dt: datetime | None = None,
    one_shot: bool = False,
) -> dict:
    # Vague location/damage: ask once for specifics, accept as-is after.
    # Never in one-shot mode: a vague phrase must not discard the rest of
    # the voice note.
    if (
        not one_shot
        and not claim.paused_for_injury
        and not claim.fields.get("location")
        and is_vague_location(extract_text)
    ):
        claim.provisional = {"location": extract_text.strip()}
        return _intent_response(
            claim,
            text,
            "Got it. Could you add a nearby landmark, junction or shop? "
            "Or say 'continue' and I will note it as you said. "
            + ("" if pending_field == "location" else claim.next_prompt()),
            ["vague_location"],
            detected_language,
        )
    if (
        not one_shot
        and not claim.paused_for_injury
        and not claim.fields.get("damaged_parts")
        and is_vague_damage(extract_text)
    ):
        claim.provisional = {"damaged_parts": ["general damage"]}
        return _intent_response(
            claim,
            text,
            "Understood. Which parts exactly — for example bumper, "
            "headlight, mirror or door? Or say 'continue' and I will "
            "note general damage. "
            + ("" if pending_field == "damaged_parts" else claim.next_prompt()),
            ["vague_damage"],
            detected_language,
        )

    # 3) Deterministic-first: IDs, dates, yes/no, injury by rules.
    extracted = deterministic_extract(extract_text, pending_field)
    if forced:
        extracted.update(forced)

    # Structured natural-language date/time resolution (Asia/Kolkata reference).
    dt_direct = parse_accident_datetime(
        extract_text,
        pending_field,
        reference_dt=reference_dt,
        language=language,
    )
    has_new_dt_signal = bool(
        dt_direct.get("accident_date")
        or dt_direct.get("accident_time")
        or dt_direct.get("time_period")
        or dt_direct.get("status") in ("contradictory_time", "ambiguous_year", "broad_date", "invalid_date")
        or (
            claim.partial_datetime_meta
            and claim.partial_datetime_meta.get("status") == "ambiguous_year"
            and re.search(r"\b(this\s+year|last\s+year|19\d{2}|20\d{2}|is\s+saal|pichle\s+saal|ee\s+varsham|karanja\s+varsham)\b", dt_direct.get("normalized_expression", ""), re.I)
        )
        or (
            claim.partial_datetime_meta
            and claim.partial_datetime_meta.get("partial_month")
            and claim.partial_datetime_meta.get("partial_year")
            and re.search(r"^\s*(?:on\s+)?(?:the\s+)?\d{1,2}\b", dt_direct.get("normalized_expression", ""), re.I)
        )
    )
    dt_info = parse_accident_datetime(
        extract_text,
        pending_field,
        reference_dt=reference_dt,
        prior_partial=claim.partial_datetime_meta,
        language=language,
    )
    other_fields_matched = any(k != "incident_datetime" for k in extracted)
    if pending_field == "incident_datetime" and not claim.paused_for_injury and has_new_dt_signal:
        st = dt_info.get("status")
        if st in ("invalid_date", "contradictory_time", "ambiguous_year", "broad_date"):
            extracted.pop("incident_datetime", None)
            if st != "invalid_date":
                claim.partial_datetime_meta = dt_info
                if dt_info.get("accident_date"):
                    claim.accident_date = dt_info["accident_date"]
            return _intent_response(
                claim,
                text,
                dt_info.get("clarification") or claim.next_prompt(language=language),
                [f"datetime_{st}"],
                detected_language,
                language=language,
            )
        if st == "needs_time" and not other_fields_matched:
            extracted.pop("incident_datetime", None)
            claim.accident_date = dt_info.get("accident_date")
            claim.partial_datetime_meta = dt_info
            claim.partial_datetime = dt_info.get("date_expression") or dt_info.get("accident_date")
            return _intent_response(
                claim,
                text,
                dt_info.get("clarification") or f"Got it — {claim.partial_datetime}. Around what time did it happen?",
                ["partial_datetime"],
                detected_language,
                language=language,
            )
        if st == "needs_date" and not other_fields_matched:
            extracted.pop("incident_datetime", None)
            claim.accident_time = dt_info.get("accident_time")
            claim.partial_datetime_meta = dt_info
            return _intent_response(
                claim,
                text,
                dt_info.get("clarification") or "Could you confirm the accident date?",
                ["partial_datetime_needs_date"],
                detected_language,
                language=language,
            )
        if st == "complete":
            claim.accident_date = dt_info["accident_date"]
            claim.accident_time = dt_info["accident_time"]
            claim.accident_datetime_meta = dt_info
            if claim.partial_datetime and "incident_datetime" in extracted:
                dt = extracted["incident_datetime"]
                if not any(
                    w in dt.lower()
                    for w in ("today", "yesterday", "tomorrow", "last night",
                              "this morning", "this evening", "days ago", "week ago")
                ):
                    if dt_info.get("date_is_relative") and claim.partial_datetime.isascii():
                        extracted["incident_datetime"] = f"{claim.partial_datetime} {dt}"
                    else:
                        extracted["incident_datetime"] = format_human_accident_datetime(
                            claim.accident_date, claim.accident_time, dt_info
                        )
            elif "incident_datetime" not in extracted or (
                dt_info.get("accident_date") and dt_info.get("accident_time")
                and not any(w in (extracted.get("incident_datetime") or "").lower()
                            for w in ("today", "yesterday", "tomorrow", "kal raat", "this morning"))
            ):
                extracted["incident_datetime"] = format_human_accident_datetime(
                    claim.accident_date, claim.accident_time, dt_info
                )
            claim.partial_datetime = None
            claim.partial_datetime_meta = None
        else:
            dt = extracted.get("incident_datetime")
            if dt and not any(c.isdigit() for c in dt):
                claim.partial_datetime = dt
                extracted.pop("incident_datetime", None)
                return _intent_response(
                    claim,
                    text,
                    f"Got it — {dt}. Around what time did it happen?",
                    ["partial_datetime"],
                    detected_language,
                    language=language,
                )
            if claim.partial_datetime and dt:
                if any(w in dt.lower() for w in
                       ("today", "yesterday", "tomorrow", "last night",
                        "this morning", "this evening")):
                    claim.partial_datetime = None  # full answer supersedes
                else:
                    extracted["incident_datetime"] = (
                        f"{claim.partial_datetime} {dt}")
                    claim.partial_datetime = None
    elif not claim.paused_for_injury and dt_info.get("status") == "complete" and (
        not claim.fields.get("incident_datetime") or explicit_correction
    ):
        claim.accident_date = dt_info["accident_date"]
        claim.accident_time = dt_info["accident_time"]
        claim.accident_datetime_meta = dt_info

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
        claim.partial_datetime_meta = None

    # 4) Full contextual analysis via Gnani Evon (LLM) when key is configured,
    #    gated by strict deterministic rules so bad IDs or off-topic speech
    #    never overwrite or pollute claim fields.
    evon_is_correction = False
    llm_fields_used: dict = {}
    if gnani.has_key() and not claim.paused_for_injury and not forced:
        active_q = FOLLOW_UPS.get(pending_field or "", claim.next_prompt())
        try:
            analysis = gnani.analyze_turn(
                extract_text,
                claim.to_dict(),
                pending_field,
                history=claim.history[-6:],
                language=language,
                active_question=active_q,
            )
        except Exception:
            analysis = None

        if isinstance(analysis, dict):
            evon_intent = analysis.get("intent", "ANSWER_PROVIDED")
            evon_reply = str(analysis.get("reply") or "").strip()
            evon_fields = analysis.get("fields") or {}

            if evon_intent == "DONT_KNOW_OR_SKIP" and not extracted:
                if pending_field in (None, "anyone_hurt"):
                    fallback_txt, notes = handle_intent(
                        claim, "dont_know", pending_field, language=language
                    )
                    return _intent_response(
                        claim,
                        text,
                        _safe_llm_reply(evon_reply, fallback_txt),
                        notes,
                        detected_language,
                    )
                fallback_txt, notes = handle_intent(
                    claim, "dont_know", pending_field, language=language
                )
                msg = (
                    f"{evon_reply} {claim.next_prompt()}"
                    if evon_reply and not PROMISE_RE.search(evon_reply)
                    else fallback_txt
                )
                return _intent_response(claim, text, msg, notes, detected_language)

            if evon_intent == "QUESTION_OR_CLARIFICATION" and not extracted:
                fallback_txt, _ = handle_intent(
                    claim, "question", pending_field, language=language
                )
                msg = (
                    f"{evon_reply} {claim.next_prompt()}"
                    if evon_reply and not PROMISE_RE.search(evon_reply)
                    else fallback_txt
                )
                return _intent_response(
                    claim, text, msg, ["intent_question"], detected_language
                )

            if evon_intent == "OFF_TOPIC_OR_UNRELATED" and not extracted:
                claim.miss_streak += 1
                claim.last_miss_field = pending_field
                label = (
                    FIELD_LABELS[pending_field].lower()
                    if pending_field
                    else "claim details"
                )
                fallback_msg = (
                    f"I understand, though I still need your {label} to continue. "
                    f"{claim.next_prompt()}"
                )
                msg = (
                    f"{evon_reply} {claim.next_prompt()}"
                    if evon_reply and not PROMISE_RE.search(evon_reply)
                    else fallback_msg
                )
                return _intent_response(
                    claim, text, msg, ["intent_off_topic"], detected_language
                )

            evon_is_correction = (evon_intent == "CORRECTION")
            effective_corr = evon_is_correction or explicit_correction

            # ANSWER_PROVIDED or CORRECTION: validate any LLM-proposed field name
            # and value against the active question & deterministic validators.
            for key, value in evon_fields.items():
                if value in (None, "", []):
                    continue
                if explicit_target and key != explicit_target and key not in ("policy_number", "vehicle_number"):
                    continue
                if (
                    (pending_field in ("third_party", "third_party_vehicle_registration")
                     or (not claim.missing() and claim.unconfirmed_ids()[:1] == ["third_party_vehicle_registration"]))
                    and not effective_corr
                    and key in ("vehicle_number", "policy_number")
                ):
                    plt_fmt, plt_ok = normalize_vehicle_number(str(value))
                    if plt_ok:
                        if pending_field == "third_party_vehicle_registration" or claim.unconfirmed_ids()[:1] == ["third_party_vehicle_registration"]:
                            if "third_party_vehicle_registration" not in extracted:
                                extracted["third_party_vehicle_registration"] = plt_fmt
                                llm_fields_used["third_party_vehicle_registration"] = plt_fmt
                        elif (
                            not extracted.get("third_party")
                            or extracted.get("third_party") in ("Yes", "No")
                        ):
                            extracted["third_party"] = f"Yes, other vehicle {plt_fmt}"
                            llm_fields_used["third_party"] = extracted["third_party"]
                    continue
                # If asking vehicle_number and LLM emitted policy_number without
                # user mentioning "policy", validate strictly as vehicle_number.
                if (
                    pending_field == "vehicle_number"
                    and key == "policy_number"
                    and not POLICY_MENTION.search(extract_text)
                ):
                    v_fmt, v_ok = normalize_vehicle_number(str(value))
                    if v_ok and v_fmt and "vehicle_number" not in extracted:
                        extracted["vehicle_number"] = v_fmt
                        llm_fields_used["vehicle_number"] = v_fmt
                    continue
                # If asking policy_number and LLM emitted vehicle_number without
                # user mentioning vehicle/plate, validate as policy_number.
                if (
                    pending_field == "policy_number"
                    and key == "vehicle_number"
                    and not VEHICLE_MENTION.search(extract_text)
                ):
                    p_fmt, p_ok = normalize_policy_number(str(value))
                    if p_ok and p_fmt and "policy_number" not in extracted:
                        extracted["policy_number"] = p_fmt
                        llm_fields_used["policy_number"] = p_fmt
                    continue
                # Lock already-filled fields unless explicit CORRECTION or targeted update.
                already_set = (
                    claim.third_party_vehicle_registration
                    if key == "third_party_vehicle_registration"
                    else claim.fields.get(key)
                )
                if already_set not in (None, "", []) and not effective_corr:
                    continue
                if key == "third_party_vehicle_registration" and key not in extracted:
                    fmt, valid = normalize_vehicle_number(str(value))
                    if valid and fmt:
                        extracted["third_party_vehicle_registration"] = fmt
                        llm_fields_used["third_party_vehicle_registration"] = fmt
                elif key == "policy_number" and key not in extracted:
                    fmt, valid = normalize_policy_number(str(value))
                    if valid and fmt:
                        extracted["policy_number"] = fmt
                        llm_fields_used["policy_number"] = fmt
                elif key == "vehicle_number" and key not in extracted:
                    fmt, valid = normalize_vehicle_number(str(value))
                    if valid and fmt:
                        extracted["vehicle_number"] = fmt
                        llm_fields_used["vehicle_number"] = fmt
                elif key == "damaged_parts":
                    parts = value if isinstance(value, list) else [value]
                    cleaned_parts = []
                    for x in parts:
                        s_part = str(x).strip()
                        if not s_part:
                            continue
                        # Never accept LLM-hallucinated "dent" unless spoken explicitly.
                        if s_part.lower() in ("dent", "dented") and not re.search(
                            r"\bdent(?:s|ed)?\b", extract_text.lower()
                        ):
                            continue
                        cleaned_parts.append(s_part)
                    merged = list(dict.fromkeys((extracted.get(key) or []) + cleaned_parts))
                    if merged:
                        extracted[key] = merged
                        llm_fields_used[key] = merged
                elif key == "incident_datetime" and key not in extracted:
                    # Validate LLM-extracted date/time against canonical parser; never discard user year.
                    evon_dt = parse_accident_datetime(
                        str(value),
                        pending_field,
                        reference_dt=reference_dt,
                        prior_partial=claim.partial_datetime_meta,
                        language=language,
                    )
                    if evon_dt.get("status") == "invalid_date":
                        continue
                    if evon_dt.get("accident_date"):
                        if dt_direct.get("accident_date") and dt_direct["accident_date"] != evon_dt["accident_date"]:
                            # Trust deterministic year/date over LLM guess when user gave explicit components.
                            continue
                        claim.accident_date = evon_dt["accident_date"]
                        claim.accident_time = evon_dt.get("accident_time") or claim.accident_time
                        claim.accident_datetime_meta = evon_dt
                        canon = format_human_accident_datetime(
                            claim.accident_date, claim.accident_time, evon_dt
                        )
                        extracted["incident_datetime"] = canon
                        llm_fields_used["incident_datetime"] = canon
                elif key in (
                    "location",
                    "third_party",
                    "anyone_hurt",
                ) and key not in extracted:
                    extracted[key] = value
                    llm_fields_used[key] = value
        else:
            for key, value in regex_extract(extract_text, pending_field).items():
                extracted.setdefault(key, value)
    elif not gnani.has_key():
        for key, value in regex_extract(extract_text, pending_field).items():
            extracted.setdefault(key, value)

    # When caller explicitly targeted a free-text field via UI chip / revisit badge
    # and rules/LLM didn't yet map a clean text reply to that field, route cleanly.
    if explicit_target and explicit_target not in extracted and not claim.paused_for_injury:
        cleaned_raw = extract_text.strip()
        if cleaned_raw and explicit_target == "incident_datetime":
            t_dt = parse_accident_datetime(
                cleaned_raw, "incident_datetime", reference_dt=reference_dt, language=language
            )
            if t_dt.get("accident_date") and t_dt.get("accident_time"):
                claim.accident_date = t_dt["accident_date"]
                claim.accident_time = t_dt["accident_time"]
                claim.accident_datetime_meta = t_dt
                extracted["incident_datetime"] = format_human_accident_datetime(
                    claim.accident_date, claim.accident_time, t_dt
                )
            elif t_dt.get("accident_date"):
                claim.accident_date = t_dt["accident_date"]
                claim.accident_datetime_meta = t_dt
                extracted["incident_datetime"] = format_human_accident_datetime(
                    claim.accident_date, claim.accident_time, t_dt
                )
            elif t_dt.get("accident_time") and claim.accident_date:
                claim.accident_time = t_dt["accident_time"]
                meta_upd = dict(claim.accident_datetime_meta or {})
                meta_upd["accident_date"] = claim.accident_date
                meta_upd["accident_time"] = claim.accident_time
                meta_upd["time_is_approximate"] = bool(t_dt.get("time_is_approximate"))
                meta_upd["status"] = "complete"
                claim.accident_datetime_meta = meta_upd
                extracted["incident_datetime"] = format_human_accident_datetime(
                    claim.accident_date, claim.accident_time, meta_upd
                )
            elif t_dt.get("status") != "invalid_date":
                extracted["incident_datetime"] = cleaned_raw
        elif cleaned_raw and explicit_target in ("location", "third_party"):
            extracted[explicit_target] = cleaned_raw
        elif cleaned_raw and explicit_target == "damaged_parts":
            raw_parts = [p.strip() for p in re.split(r",|\band\b", cleaned_raw) if p.strip()]
            if raw_parts:
                extracted["damaged_parts"] = raw_parts

    # A plate given while answering third-party is the OTHER vehicle,
    # never overwrite the caller's own vehicle or policy number with it.
    unconf_top = claim.unconfirmed_ids()[:1] if not claim.missing() else []
    is_tp_context = (
        pending_field in ("third_party", "third_party_vehicle_registration")
        and not (evon_is_correction or explicit_correction)
    ) or (
        unconf_top == ["third_party_vehicle_registration"]
        and not POLICY_MENTION.search(extract_text)
        and not re.search(r"\bmy\s+(?:own\s+)?(?:vehicle|car|bike)\b", extract_text, re.I)
    ) or any(
        w in extract_text.lower()
        for w in (
            "other vehicle",
            "another car",
            "other car",
            "another vehicle",
            "third party",
            "his car",
            "her car",
            "their car",
        )
    )
    # In one-shot mode the caller's own plate and the other vehicle's plate
    # can both be present; never re-route the own plate to third party.
    if is_tp_context and not one_shot:
        if extracted.get("vehicle_number"):
            other = extracted.pop("vehicle_number")
            formatted, valid = normalize_vehicle_number(str(other))
            if pending_field == "third_party_vehicle_registration" or unconf_top == ["third_party_vehicle_registration"]:
                if valid and formatted:
                    extracted["third_party_vehicle_registration"] = formatted
            else:
                extracted["third_party"] = (
                    f"Yes, other vehicle {formatted}" if valid else "Yes"
                )
        if extracted.get("policy_number") and pending_field in ("third_party", "third_party_vehicle_registration"):
            other_pol = extracted.pop("policy_number")
            formatted, valid = normalize_vehicle_number(str(other_pol))
            if valid:
                if pending_field == "third_party_vehicle_registration":
                    extracted.setdefault("third_party_vehicle_registration", formatted)
                elif "third_party" not in extracted:
                    extracted["third_party"] = f"Yes, other vehicle {formatted}"

    before = {
        k: (list(v) if isinstance(v, list) else v) for k, v in claim.fields.items()
    }
    before_tp_plate = claim.third_party_vehicle_registration
    miss_before = claim.miss_streak if claim.last_miss_field == pending_field else 0
    is_corr_applied = bool(evon_is_correction or explicit_correction)
    notes = apply_extraction(
        claim,
        extracted,
        extract_text,
        pending_field,
        is_correction=is_corr_applied,
        strict_target_only=bool(explicit_target),
    )
    extraction_results = build_extraction_results(
        claim,
        extracted,
        notes,
        active_field=pending_field,
        llm_fields=llm_fields_used,
        is_correction=is_corr_applied,
    )
    progressed = before != claim.fields or before_tp_plate != claim.third_party_vehicle_registration or any(
        n.endswith("_confirmed") or n in ("resumed", "injury_detected", "third_party_vehicle_updated", "third_party_vehicle_rejected_confirmation")
        for n in notes
    )
    if progressed:
        claim.miss_streak = 0
        claim.last_miss_field = None
    else:
        claim.miss_streak = miss_before + 1
        claim.last_miss_field = pending_field

    for f, old in before.items():
        if claim.fields.get(f) != old and claim.fields.get(f) not in (
            None,
            "",
            [],
        ):
            claim.field_history.append(f)
            claim.last_updated_field = f

    ack = acknowledgement(
        before,
        claim,
        notes,
        extracted,
        pending_field=pending_field,
        miss_streak=miss_before,
        language=language,
    )
    if extra_ack:
        ack = f"{extra_ack} {ack}"
    resp = turn_response(
        claim,
        text,
        notes,
        detected_language,
        ack,
        active_field=pending_field,
        extraction_results=extraction_results,
        language=language,
    )
    if one_shot:
        summary = _one_shot_summary(claim)
        resp["one_shot"] = summary
        if "one_shot" not in resp["notes"]:
            resp["notes"] = resp["notes"] + ["one_shot"]
        captured = ", ".join(
            FIELD_LABELS[f].lower() for f in summary["filled"])
        resp["agent_text"] = (
            f"From that one voice note, I captured "
            f"{summary['filled_count']} of {summary['total']} details"
            + (f": {captured}. " if captured else ". ")
            + claim.next_prompt(language=language)
        )
    return _finalize(claim, resp, text)


class TTSRequest(BaseModel):
    text: str
    language: str = "en-IN"


@app.post("/api/tts")
def tts(body: TTSRequest):
    if not gnani.has_key():
        raise HTTPException(503, "Voice service unavailable in demo mode.")
    try:
        audio = extras.tts_cache_get(body.text, body.language)
        if audio is None:
            audio = gnani.synthesize(body.text, body.language)
            extras.tts_cache_put(body.text, body.language, audio)
    except Exception as exc:
        raise HTTPException(502, "Voice reply failed. Please try again.") from exc
    return Response(content=audio, media_type="audio/wav")


@app.api_route("/", methods=["GET", "HEAD"])
def index():
    return FileResponse(
        ROOT / "static" / "index.html",
        headers={"Cache-Control": "no-cache"},
    )


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def robots():
    return Response(
        "User-agent: *\nAllow: /\nDisallow: /api/\n"
        "Sitemap: https://claimvoice-backup20.vercel.app/sitemap.xml\n",
        media_type="text/plain",
    )


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def sitemap():
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url><loc>https://claimvoice-backup20.vercel.app/</loc></url>\n"
        "  <url><loc>https://claimvoice-backup20.vercel.app/privacy</loc></url>\n"
        "  <url><loc>https://claimvoice-backup20.vercel.app/demo</loc></url>\n"
        "</urlset>\n",
        media_type="application/xml",
    )


@app.api_route("/privacy", methods=["GET", "HEAD"])
def privacy():
    return FileResponse(ROOT / "static" / "privacy.html")


@app.api_route("/.well-known/security.txt", methods=["GET", "HEAD"])
def security_txt():
    return Response(
        "Contact: https://github.com/kishannothingbackup/claimvoice/issues\n"
        "Preferred-Languages: en\n",
        media_type="text/plain",
    )


app.include_router(extras.router)


@app.api_route("/demo", methods=["GET", "HEAD"])
def demo_page():
    return FileResponse(ROOT / "static" / "extras.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
