"""Dhwani extras: insurer demo store, claim PDF, noise demo,
per-turn language detection, and a TTS cache.

Self-contained on purpose: this module does not import app.main and only
optionally uses app.claim's deterministic extraction (guarded, so a claim.py
refactor can never break these endpoints). Wire it up from main.py with:

    from app.extras import router as extras_router
    app.include_router(extras_router)

Endpoints
---------
GET    /api/insurer/claims                  list submitted (demo) claims
POST   /api/insurer/claims                  submit a claim dict -> 201
GET    /api/insurer/claims/{ref}            one claim
PATCH  /api/insurer/claims/{ref}/status     {"status": "Under Review"}
GET    /api/claim/status/{ref}              user-facing status lookup

Claims sharing a normalised vehicle plate and incident date are annotated
``possible_duplicate`` (with ``duplicate_of`` references) wherever claims
are returned, so the insurer view can badge them.
POST   /api/claim/pdf                       claim dict -> PDF download
GET    /api/demo/noise.wav                  traffic-noise WAV (demo)
POST   /api/demo/noisy                      {"text": ...} -> noisy variants
POST   /api/demo/language                   {"text": ...} -> detected language
GET    /api/demo/benchmark                  static placeholder summary

No secrets, no new dependencies: the PDF and the WAV are handcrafted with
the standard library only. All inputs are size-limited and whitelisted.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import random
import re
import struct
import textwrap
import threading
import wave
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

try:  # optional: deterministic extraction for the noisy-transcript demo
    from app.claim import regex_extract as _regex_extract
except Exception:  # pragma: no cover - claim.py is stdlib-only today
    try:
        from claim import regex_extract as _regex_extract  # type: ignore
    except Exception:
        _regex_extract = None  # type: ignore[assignment]

try:
    from app import reconstruction as _reconstruction
except Exception:  # pragma: no cover
    try:
        import reconstruction as _reconstruction  # type: ignore
    except Exception:
        _reconstruction = None  # type: ignore[assignment]

try:  # optional: durable claim records for status lookup by receipt ref
    from app import storage as _storage
except Exception:  # pragma: no cover
    try:
        import storage as _storage  # type: ignore
    except Exception:
        _storage = None  # type: ignore[assignment]

IST = timezone(timedelta(hours=5, minutes=30))

MAX_CLAIM_BYTES = 16_384
MAX_TEXT_CHARS = 2_000
MAX_FIELD_CHARS = 500
REFERENCE_RE = re.compile(r"^CV-\d{4}-[A-Z0-9]{4}$")

FIELD_ORDER = [
    "policy_number", "vehicle_number", "incident_datetime", "location",
    "damaged_parts", "third_party", "third_party_vehicle_registration",
    "anyone_hurt",
]
FIELD_LABELS = {
    "policy_number": "Policy number",
    "vehicle_number": "Vehicle number",
    "incident_datetime": "Date and time of accident",
    "location": "Location",
    "damaged_parts": "Damaged parts",
    "third_party": "Third party involved",
    "third_party_vehicle_registration": "Other vehicle registration",
    "anyone_hurt": "Anyone hurt",
}
ALLOWED_STATUSES = (
    "Submitted", "Under Review", "Surveyor Assigned",
    "Approved", "Rejected", "Settled",
)


def _now_iso() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def normalise_reference(value: Any) -> str:
    """Canonical claim reference from any user-typed variant.

    Accepts CLM-12345678 / clm12345678 / CLM 12345678 and
    CV-2026-0002 / cv20260002 / CV 2026 0002 alike.
    """
    if not isinstance(value, str):
        return ""
    compact = re.sub(r"[^A-Z0-9]", "", value.strip().upper())
    m = re.fullmatch(r"(?:CLM)?(\d{8})", compact)
    if m:
        return f"CLM-{m.group(1)}"
    m = re.fullmatch(r"CV(\d{4})([A-Z0-9]{4})", compact)
    if m:
        return f"CV-{m.group(1)}-{m.group(2)}"
    return value.strip().upper()


# --------------------------------------------------------------------------
# Claim input normalisation / validation
# --------------------------------------------------------------------------

def _clean_value(key: str, value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        value = value.strip()
        if len(value) > MAX_FIELD_CHARS:
            raise ValueError(f"{key} is too long (max {MAX_FIELD_CHARS} chars)")
        return value or None
    if isinstance(value, list):
        if len(value) > 20:
            raise ValueError(f"{key} has too many items (max 20)")
        cleaned = []
        for item in value:
            if not isinstance(item, str) or len(item) > 100:
                raise ValueError(f"{key} items must be short strings")
            if item.strip():
                cleaned.append(item.strip())
        return cleaned or None
    raise ValueError(f"{key} has an unsupported type")


def normalise_claim(raw: Any) -> dict:
    """Whitelist + validate a claim dict (flat fields or nested ``fields``).

    Unknown keys are ignored (forward-compatible); nested objects and
    oversized values are rejected. Returns the canonical stored shape.
    """
    if not isinstance(raw, dict):
        raise ValueError("claim must be a JSON object")
    if len(json.dumps(raw, default=str)) > MAX_CLAIM_BYTES:
        raise ValueError("claim payload too large")

    nested = raw.get("fields") or {}
    if not isinstance(nested, dict):
        raise ValueError("fields must be an object")
    fields = {}
    for key in FIELD_ORDER:
        value = raw.get(key, nested.get(key))
        if value is not None:
            fields[key] = _clean_value(key, value)

    reference = raw.get("reference")
    if reference is not None:
        reference = normalise_reference(reference)
        if not REFERENCE_RE.match(reference):
            raise ValueError("reference must look like CV-YYYY-XXXX")

    status = raw.get("status") or "Submitted"
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"status must be one of {', '.join(ALLOWED_STATUSES)}")

    claimant = raw.get("claimant_name", raw.get("name"))
    language = raw.get("language")
    user_reference = raw.get("user_reference")
    if user_reference is not None:
        if not isinstance(user_reference, str) or len(user_reference.strip()) > 40:
            raise ValueError("user_reference must be a short string")
        user_reference = normalise_reference(user_reference) or None
    narrative = raw.get("narrative")
    if narrative is not None and not isinstance(narrative, str):
        raise ValueError("narrative must be a string")
    transcript = raw.get("transcript_log")
    if isinstance(transcript, list) and transcript:
        narrative = ((narrative + " ") if narrative else "") + " ".join(
            str(x) for x in transcript[-20:])
    return {
        "narrative": (narrative or "")[:4000] or None,
        "reference": reference,
        "user_reference": user_reference,
        "status": status,
        "synthetic": raw.get("synthetic") is True,
        "label": ("Synthetic demo claim" if raw.get("synthetic") is True
                  else None),
        "claimant_name": _clean_value("claimant_name", claimant)
        if claimant is not None else None,
        "language": _clean_value("language", language)
        if language is not None else None,
        "fields": fields,
        "accident_date": _clean_value("accident_date", raw.get("accident_date"))
        if raw.get("accident_date") is not None else None,
        "submitted_at": _clean_value("submitted_at", raw.get("submitted_at"))
        if raw.get("submitted_at") is not None else None,
    }


# --------------------------------------------------------------------------
# Insurer demo store (in-memory; resets on restart, by design for the demo)
# --------------------------------------------------------------------------

_store_lock = threading.Lock()
_claims: "OrderedDict[str, dict]" = OrderedDict()
_ref_seq = 1  # next numeric suffix; seeds take 1-3


def generate_reference() -> str:
    """Next CV-YYYY-XXXX reference, unique within this process."""
    global _ref_seq
    with _store_lock:
        while True:
            ref = f"CV-{datetime.now(IST).year}-{_ref_seq:04d}"
            _ref_seq += 1
            if ref not in _claims:
                return ref


def _seed_claims() -> list[dict]:
    year = datetime.now(IST).year
    return [
        {
            "reference": f"CV-{year}-0001",
            "status": "Under Review",
            "synthetic": True,
            "label": "Synthetic demo claim",
            "claimant_name": "Demo Claimant One",
            "language": "en-IN",
            "fields": {
                "policy_number": "DEMO123456",
                "vehicle_number": "KL 07 AB 1234",
                "incident_datetime": "2026-12-12 18:40 IST",
                "location": "Near Kaloor signal, Kochi (demo)",
                "damaged_parts": ["front bumper", "headlight"],
                "third_party": True,
                "third_party_vehicle_registration": "KL 39 CD 5678",
                "anyone_hurt": False,
            },
            "submitted_at": _now_iso(),
            "narrative": "Signal pe peeche se car ne maara near Kaloor signal, front bumper and headlight damaged, no one hurt (synthetic demo).",
        },
        {
            "reference": f"CV-{year}-0002",
            "status": "Submitted",
            "synthetic": True,
            "label": "Synthetic demo claim",
            "claimant_name": "Demo Claimant Two",
            "language": "ml-IN",
            "fields": {
                "policy_number": "DEMO654321",
                "vehicle_number": "KL 11 XY 9876",
                "incident_datetime": "2026-12-13 09:15 IST",
                "location": "Near Kalamassery metro station (demo)",
                "damaged_parts": ["left mirror", "front door"],
                "third_party": False,
                "anyone_hurt": False,
            },
            "submitted_at": _now_iso(),
            "narrative": "Auto hit me from the left side near Kalamassery metro station, left mirror and front door damaged (synthetic demo).",
        },
        {
            # Same plate + incident date as claim 0001 on purpose, so the
            # insurer view demonstrates the possible-duplicate review flag.
            "reference": f"CV-{year}-0003",
            "status": "Submitted",
            "synthetic": True,
            "label": "Synthetic demo claim",
            "claimant_name": "Demo Claimant Three",
            "language": "hi-IN",
            "fields": {
                "policy_number": "DEMO999888",
                "vehicle_number": "KL07AB1234",
                "incident_datetime": "2026-12-12 19:05 IST",
                "location": "Kaloor, Kochi (demo)",
                "damaged_parts": ["front bumper"],
                "third_party": True,
                "anyone_hurt": True,
            },
            "submitted_at": _now_iso(),
        },
    ]


def reset_store() -> None:
    """Clear the store and re-seed the two synthetic demo claims."""
    global _ref_seq
    with _store_lock:
        _claims.clear()
        for claim in _seed_claims():
            _claims[claim["reference"]] = claim
        _ref_seq = 4


def add_claim(raw: Any) -> dict:
    """Validate + store a claim. Assigns a reference if missing.

    Raises ValueError on invalid input or a duplicate reference.
    """
    claim = normalise_claim(raw)
    if claim["reference"] is None:
        claim["reference"] = generate_reference()
    if claim["submitted_at"] is None:
        claim["submitted_at"] = _now_iso()
    claim["status_history"] = [
        {"status": claim["status"], "at": claim["submitted_at"]}]
    with _store_lock:
        if claim["reference"] in _claims:
            raise ValueError(f"reference {claim['reference']} already exists")
        _claims[claim["reference"]] = claim
    return get_claim(claim["reference"])


def _annotate_reconstruction(claims: list[dict]) -> None:
    if _reconstruction is None:
        return
    for claim in claims:
        try:
            claim["reconstruction"] = _reconstruction.reconstruction(
                claim, claim.get("narrative") or "")
        except Exception:
            claim["reconstruction"] = None


def list_claims(status: str | None = None) -> list[dict]:
    if status is not None and status not in ALLOWED_STATUSES:
        raise ValueError(f"status must be one of {', '.join(ALLOWED_STATUSES)}")
    with _store_lock:
        claims = [copy.deepcopy(c) for c in _claims.values()]
    _annotate_duplicates(claims)
    _annotate_reconstruction(claims)
    if status is not None:
        claims = [c for c in claims if c["status"] == status]
    return claims


def get_claim(reference: str) -> dict | None:
    reference = normalise_reference(reference)
    with _store_lock:
        claims = [copy.deepcopy(c) for c in _claims.values()]
    _annotate_duplicates(claims)
    _annotate_reconstruction(claims)
    for claim in claims:
        if claim["reference"] == reference:
            return claim
    return None


def find_claim_by_any_reference(reference: str) -> dict | None:
    """Find a claim by insurer reference or the user's receipt reference."""
    wanted = normalise_reference(reference)
    if not wanted:
        return None
    with _store_lock:
        claims = [copy.deepcopy(c) for c in _claims.values()]
    _annotate_duplicates(claims)
    for claim in claims:
        refs = [claim.get("reference"), claim.get("user_reference")]
        if any(normalise_reference(r) == wanted for r in refs):
            return claim
    return None


def update_status(reference: str, status: str) -> dict:
    """Raises ValueError for a bad status, KeyError for an unknown ref."""
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"status must be one of {', '.join(ALLOWED_STATUSES)}")
    reference = normalise_reference(reference)
    with _store_lock:
        if reference not in _claims:
            raise KeyError(reference)
        _claims[reference]["status"] = status
        _claims[reference]["updated_at"] = _now_iso()
        _claims[reference].setdefault("status_history", []).append(
            {"status": status, "at": _claims[reference]["updated_at"]})
    return get_claim(reference)


# --------------------------------------------------------------------------
# Possible-duplicate detection: same vehicle plate + same incident date
# --------------------------------------------------------------------------

_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def normalise_plate(value: Any) -> str:
    """Uppercase alphanumeric-only plate, so spacing/case never matter."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def incident_date_key(claim: dict) -> str | None:
    """ISO incident date (YYYY-MM-DD) from a claim, or None if unknown."""
    fields = claim.get("fields") or {}
    for raw in (fields.get("incident_datetime"), claim.get("accident_date")):
        if isinstance(raw, str):
            match = _DATE_RE.search(raw)
            if match:
                return "-".join(match.groups())
    return None


def _annotate_duplicates(claims: list[dict]) -> list[dict]:
    """Flag claims sharing normalised plate + incident date, in place.

    When called with a subset (e.g. one claim), duplicates outside the
    subset are missed, so callers pass the full store where possible.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for claim in claims:
        plate = normalise_plate((claim.get("fields") or {}).get("vehicle_number"))
        date = incident_date_key(claim)
        claim["possible_duplicate"] = False
        claim["duplicate_of"] = []
        if plate and date:
            groups.setdefault((plate, date), []).append(claim)
    for group in groups.values():
        if len(group) < 2:
            continue
        refs = [c["reference"] for c in group]
        for claim in group:
            claim["possible_duplicate"] = True
            claim["duplicate_of"] = [r for r in refs if r != claim["reference"]]
    _annotate_review_flags(claims)
    return claims


def _norm_id(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper()) if isinstance(value, str) else ""


def _annotate_review_flags(claims: list[dict]) -> None:
    """Neutral review flags for the insurer view (never an accusation).

    Flags: possible duplicate (same plate + incident date), same policy
    or same plate across multiple claims, and incident dates that cannot
    be right (future, invalid calendar date, or after submission).
    """
    by_policy: dict[str, list[dict]] = {}
    by_plate: dict[str, list[dict]] = {}
    for claim in claims:
        fields = claim.get("fields") or {}
        policy, plate = _norm_id(fields.get("policy_number")), normalise_plate(fields.get("vehicle_number"))
        if policy:
            by_policy.setdefault(policy, []).append(claim)
        if plate:
            by_plate.setdefault(plate, []).append(claim)
    today = datetime.now(IST).date()
    for claim in claims:
        fields = claim.get("fields") or {}
        flags = []
        if claim.get("possible_duplicate"):
            flags.append({"code": "possible_duplicate",
                          "reason": "Same vehicle and incident date as "
                                    + ", ".join(claim.get("duplicate_of") or [])
                                    + " — please check whether this is the same incident reported twice.",
                          "related": claim.get("duplicate_of") or []})
        for key, groups, label in (
                ("policy_number", by_policy, "policy number"),
                ("vehicle_number", by_plate, "vehicle number")):
            ident = _norm_id(fields.get(key)) if key == "policy_number" else normalise_plate(fields.get(key))
            group = groups.get(ident) or []
            others = [c["reference"] for c in group if c["reference"] != claim["reference"]]
            if others and not (key == "vehicle_number" and claim.get("possible_duplicate")):
                flags.append({"code": f"same_{key}_multiple_claims",
                              "reason": f"Same {label} appears on {len(group)} claims "
                                        f"({', '.join(others)}) — please review together.",
                              "related": others})
        raw_dt = fields.get("incident_datetime") or claim.get("accident_date")
        match = _DATE_RE.search(raw_dt) if isinstance(raw_dt, str) else None
        if match:
            try:
                incident = datetime(int(match.group(1)), int(match.group(2)),
                                    int(match.group(3))).date()
            except ValueError:
                flags.append({"code": "invalid_incident_date",
                              "reason": "Incident date is not a real calendar date — please confirm it with the caller.",
                              "related": []})
            else:
                if incident > today:
                    flags.append({"code": "future_incident_date",
                                  "reason": "Incident date is in the future — please confirm it with the caller.",
                                  "related": []})
        claim["review_flags"] = flags


TIMELINE_STAGES = ("Submitted", "Under Review", "Surveyor Assigned", "Settled")


def claim_timeline(claim: dict) -> list[dict]:
    """Caller-facing progress timeline for a claim status."""
    status = claim.get("status") or "Submitted"
    history = {h.get("status"): h.get("at")
               for h in claim.get("status_history") or [] if isinstance(h, dict)}
    if status in ("Approved", "Rejected"):
        stages = ("Submitted", "Under Review", "Surveyor Assigned", status)
        current = 3
    elif status in TIMELINE_STAGES:
        stages, current = TIMELINE_STAGES, TIMELINE_STAGES.index(status)
    else:
        stages, current = TIMELINE_STAGES, 0
    return [{"stage": stage,
             "state": "done" if i < current else "current" if i == current else "upcoming",
             "at": history.get(stage) or (claim.get("submitted_at") if stage == "Submitted" else None)}
            for i, stage in enumerate(stages)]


def insurer_analytics() -> dict:
    """Aggregate demo-store numbers for the insurer analytics strip."""
    claims = list_claims()
    languages: dict[str, int] = {}
    by_status: dict[str, int] = {}
    injury = flagged = 0
    completion = []
    for claim in claims:
        fields = claim.get("fields") or {}
        lang = claim.get("language") or "unknown"
        languages[lang] = languages.get(lang, 0) + 1
        by_status[claim["status"]] = by_status.get(claim["status"], 0) + 1
        if fields.get("anyone_hurt") is True:
            injury += 1
        if claim.get("review_flags"):
            flagged += 1
        filled = sum(1 for k in FIELD_ORDER
                     if fields.get(k) not in (None, "", []))
        completion.append(round(100 * filled / len(FIELD_ORDER)))
    return {
        "total_claims": len(claims),
        "synthetic_claims": sum(1 for c in claims if c.get("synthetic")),
        "by_status": by_status,
        "languages": languages,
        "injury_claims": injury,
        "flagged_for_review": flagged,
        "avg_completion_pct": round(sum(completion) / len(completion)) if completion else 0,
        "note": "Demo store aggregates; seeded claims are synthetic.",
    }


reset_store()


# --------------------------------------------------------------------------
# Claim PDF (handcrafted minimal PDF, stdlib only)
# --------------------------------------------------------------------------

def _pdf_escape(text: str) -> str:
    text = text.encode("latin-1", "replace").decode("latin-1")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _display_value(value: Any) -> str:
    if value is None or value == "" or value == []:
        return "Not provided"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)



def _pdf_scene_ops(scene: dict, reference: str) -> list[str]:
    """Vector scene diagram for the PDF (same layout as the SVG)."""
    lay = scene["layout"]
    # Map 640x360 layout -> PDF box x 56..539, y 300..572 (y flipped).
    def X(x): return 56 + x * 483 / 640
    def Y(y): return 572 - y * 272 / 360
    ops = [
        "BT /F2 15 Tf 56 640 Td (Accident reconstruction) Tj ET",
        f"BT /F1 11 Tf 56 620 Td ({_pdf_escape(scene['label'])}) Tj ET",
        "0.90 0.91 0.92 rg "
        f"{X(0):.0f} {Y(255):.0f} {X(640)-X(0):.0f} {Y(105)-Y(255):.0f} re f",
    ]
    if lay.get("cross_road"):
        ops.append("0.90 0.91 0.92 rg "
                   f"{X(275):.0f} {Y(360):.0f} {X(425)-X(275):.0f} "
                   f"{Y(0)-Y(360):.0f} re f")
    if lay.get("obstacle"):
        o = lay["obstacle"]
        ops.append("0.42 0.45 0.50 rg "
                   f"{X(o['x']-16):.0f} {Y(o['y']+46):.0f} 24 70 re f")
        ops.append(f"BT /F1 10 Tf {X(o['x'])-30:.0f} {Y(o['y']+68):.0f} Td "
                   f"({_pdf_escape(o['label'])}) Tj ET")
    for v in lay["vehicles"]:
        colour = "0.12 0.49 0.36" if v["role"] == "own" else "0.54 0.43 0.23"
        ang = -v["angle"] * 3.14159265 / 180  # PDF y is flipped
        import math as _m
        cos_a, sin_a = _m.cos(ang), _m.sin(ang)
        # Vehicle body as rotated rect via cm matrix (110x52 layout units).
        w, h = 110 * 483 / 640, 52 * 272 / 360
        ops.append(
            f"q {cos_a:.3f} {sin_a:.3f} {-sin_a:.3f} {cos_a:.3f} "
            f"{X(v['x']):.0f} {Y(v['y']):.0f} cm {colour} rg "
            f"{-w/2:.0f} {-h/2:.0f} {w:.0f} {h:.0f} re f Q")
        label = v["label"] + (f" {v['plate']}" if v.get("plate") else "")
        ops.append(f"BT /F2 10 Tf {X(v['x'])-55:.0f} {Y(v['y']+58):.0f} Td "
                   f"({_pdf_escape(label)}) Tj ET")
    ix, iy = lay["impact"]["x"], lay["impact"]["y"]
    ops.append("0.75 0.22 0.17 RG 2.5 w")
    for dx, dy in [(0,-26),(18,-18),(26,0),(18,18),(0,26),(-18,18),(-26,0),(-18,-18)]:
        ops.append(f"{X(ix):.0f} {Y(iy):.0f} m {X(ix+dx):.0f} {Y(iy+dy):.0f} l S")
    ops.append("0.75 0.22 0.17 rg "
               f"{X(ix)-5:.0f} {Y(iy)-5:.0f} 10 10 re f")
    y = 268
    for step in scene["timeline"]:
        for part in textwrap.wrap(f"{step['stage']}: {step['text']}", width=88):
            ops.append(f"BT /F1 10.5 Tf 56 {y:.0f} Td ({_pdf_escape(part)}) Tj ET")
            y -= 15
        y -= 4
    ops.append(f"BT /F1 8.5 Tf 56 {y-8:.0f} Td "
               f"({_pdf_escape(scene['disclaimer'])}) Tj ET")
    return ops


def generate_claim_pdf(raw: Any) -> tuple[bytes, str]:
    """Return (pdf_bytes, reference) for a claim dict.

    Assigns a fresh reference for the document if the claim has none
    (the claim is not stored by this function).
    """
    claim = normalise_claim(raw)
    reference = claim["reference"] or generate_reference()
    fields = claim["fields"]

    # (text, font, size, space_before)
    lines: list[tuple[str, str, int, int]] = [
        ("DHWANI", "F2", 20, 0),
        ("Speak - Claim - Drive Safe | Motor insurance claim summary", "F1", 11, 2),
        (f"Reference: {reference}", "F2", 13, 14),
        (f"Status: {claim['status']}", "F1", 11, 2),
        (f"Generated: {datetime.now(IST).strftime('%d %b %Y, %H:%M IST')}",
         "F1", 11, 2),
    ]
    if claim["synthetic"]:
        lines.append(("SYNTHETIC DEMO CLAIM - not a real claim", "F2", 11, 8))
    if claim.get("claimant_name"):
        lines.append((f"Claimant: {claim['claimant_name']}", "F1", 11, 8))
    if claim.get("language"):
        lines.append((f"Claim language: {claim['language']}", "F1", 11, 2))
    lines.append(("Claim details", "F2", 14, 18))
    for key in FIELD_ORDER:
        label = FIELD_LABELS[key]
        value = _display_value(fields.get(key))
        wrapped = textwrap.wrap(f"{label}: {value}", width=86) or [label]
        for i, part in enumerate(wrapped):
            lines.append((part, "F1", 11, 8 if i == 0 else 0))
    scene = None
    if _reconstruction is not None:
        try:
            scene = _reconstruction.parse_scene(
                claim, claim.get("narrative") or "")
        except Exception:
            scene = None
    if scene:
        lines.append(("Accident reconstruction", "F2", 14, 18))
        lines.append((f"{scene['label']} ({scene['confidence']})", "F1", 11, 8))
        for step in scene["timeline"]:
            lines.append((f"{step['stage']}: {step['text']}", "F1", 11, 6))
        lines.append((scene["disclaimer"], "F1", 9, 10))
        lines.append(("(Scene diagram on the next page.)", "F1", 9, 2))
    lines.append((
        "Identifiers above were read back and confirmed by the caller "
        "before submission. This summary was generated by DHWANI; "
        "the insurer makes the final decision on the claim.",
        "F1", 9, 18))

    # Paginate: A4-ish 595x842, margin 56.
    pages: list[list[tuple[str, str, int, float]]] = [[]]
    y = 786.0
    for text, font, size, before in lines:
        for part in textwrap.wrap(text, width=92) or [""]:
            step = size * 1.45 + before
            if y - step < 64:
                pages.append([])
                y = 786.0
                before = 0
                step = size * 1.45
            y -= step
            pages[-1].append((part, font, size, y))
            before = 0

    objects: list[bytes] = []

    def add_object(body: bytes) -> int:
        objects.append(body)
        return len(objects)  # 1-based object number

    # Reserve: 1 catalog, 2 pages, 3 font F1, 4 font F2; pages follow.
    page_obj_numbers = []
    content_obj_numbers = []
    next_num = 5
    for _ in pages:
        page_obj_numbers.append(next_num)
        content_obj_numbers.append(next_num + 1)
        next_num += 2

    kids = " ".join(f"{n} 0 R" for n in page_obj_numbers)
    add_object(b"<< /Type /Catalog /Pages 2 0 R >>")
    add_object(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
               b"/Encoding /WinAnsiEncoding >>")
    add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
               b"/Encoding /WinAnsiEncoding >>")
    if scene:
        pages.append([])  # diagram page, drawn below
        page_obj_numbers.append(next_num)
        content_obj_numbers.append(next_num + 1)
        next_num += 2
    for page_index, (page_lines, page_num, content_num) in enumerate(zip(
            pages, page_obj_numbers, content_obj_numbers)):
        assert len(objects) + 1 == page_num
        add_object(
            ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
             "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
             f"/Contents {content_num} 0 R >>").encode())
        stream_lines = []
        for text, font, size, line_y in page_lines:
            stream_lines.append(
                f"BT /{font} {size} Tf 56 {line_y:.0f} Td "
                f"({_pdf_escape(text)}) Tj ET")
        if scene and page_index == len(pages) - 1:
            stream_lines.extend(_pdf_scene_ops(scene, reference))
        stream_lines.append(
            "BT /F1 8 Tf 56 36 Td "
            f"({_pdf_escape('DHWANI claim ' + reference)}) Tj ET")
        stream = "\n".join(stream_lines).encode("latin-1", "replace")
        add_object(b"<< /Length " + str(len(stream)).encode() + b" >>\n"
                   b"stream\n" + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out), reference


# --------------------------------------------------------------------------
# Traffic-noise demo WAV + noisy transcript variants
# --------------------------------------------------------------------------

def generate_noise_wav(duration_seconds: float = 3.0,
                       sample_rate: int = 16_000, seed: int = 42) -> bytes:
    """Deterministic traffic noise: brown-noise rumble + horn-ish tones."""
    if not (0.1 <= duration_seconds <= 10.0):
        raise ValueError("duration_seconds must be between 0.1 and 10")
    if not (8_000 <= sample_rate <= 48_000):
        raise ValueError("sample_rate must be between 8000 and 48000")
    rng = random.Random(seed)
    total = int(duration_seconds * sample_rate)
    # Horn bursts: (start_s, length_s, base_hz) - two-tone vehicle horn.
    horns = [(0.4, 0.45, 370.0), (1.5, 0.7, 440.0), (2.6, 0.35, 370.0)]
    brown = 0.0
    samples = []
    for i in range(total):
        t = i / sample_rate
        brown = (brown + 0.02 * rng.uniform(-1.0, 1.0)) / 1.02
        value = brown * 3.2 + 0.05 * math.sin(2 * math.pi * 55 * t)
        for start, length, base in horns:
            if start <= t < start + length:
                pos = (t - start) / length
                envelope = min(1.0, pos * 12) * min(1.0, (1 - pos) * 8)
                value += envelope * 0.22 * (
                    math.sin(2 * math.pi * base * t)
                    + 0.6 * math.sin(2 * math.pi * base * 1.26 * t))
        samples.append(max(-1.0, min(1.0, value)))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"".join(
            struct.pack("<h", int(s * 32767)) for s in samples))
    return buf.getvalue()


_ASR_CONFUSIONS = {
    "policy": "police", "vehicle": "vehical", "accident": "aksident",
    "bumper": "bumber", "headlight": "head lite", "number": "numbar",
    "near": "neer", "hurt": "heart", "mirror": "meeror",
    "damage": "damaj", "damaged": "damajed", "five": "fine",
    "eight": "ate", "two": "too", "four": "for", "right": "rite",
    "signal": "singal", "yesterday": "yestarday", "morning": "morining",
}
_FILLERS = ("uh", "um", "like")


def noisy_transcript_variants(text: str, seed: int = 7) -> list[dict]:
    """Deterministically corrupt a transcript at light/medium/heavy levels.

    Same (text, seed) always yields the same variants, across processes:
    the RNG is seeded from a SHA-256 of the input, never from hash().
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text is too long (max {MAX_TEXT_CHARS} chars)")
    digest = hashlib.sha256(f"{seed}:{text}".encode()).digest()
    rng = random.Random(int.from_bytes(digest[:8], "big"))
    words = re.findall(r"[A-Za-z0-9']+|[^\sA-Za-z0-9']", text)

    def corrupt(level: int) -> str:
        out: list[str] = []
        for word in words:
            low = word.lower()
            if level >= 1 and low in _ASR_CONFUSIONS and rng.random() < 0.8:
                out.append(_ASR_CONFUSIONS[low])
                continue
            if level >= 2 and len(word) > 4 and word.isalpha() \
                    and rng.random() < 0.35:
                # Drop an interior vowel, a classic noisy-ASR artefact.
                idx = [i for i, c in enumerate(word[1:-1], 1)
                       if c.lower() in "aeiou"]
                if idx:
                    i = rng.choice(idx)
                    word = word[:i] + word[i + 1:]
            if level >= 3 and word.isalpha() and len(word) <= 3 \
                    and rng.random() < 0.4:
                continue  # short words swallowed by noise
            out.append(word)
            if level >= 2 and rng.random() < 0.08:
                out.append(rng.choice(_FILLERS))
            if level >= 3 and rng.random() < 0.06:
                out.append("[noise]")
        result = " ".join(out)
        result = re.sub(r"\s+([,.!?])", r"\1", result)
        if level >= 2:
            result = result.replace(",", "").replace(".", "")
        return result.strip() or text.strip().lower()

    return [
        {"level": "light", "text": corrupt(1)},
        {"level": "medium", "text": corrupt(2)},
        {"level": "heavy", "text": corrupt(3)},
    ]


def _extract(text: str) -> dict:
    if _regex_extract is None:
        return {}
    try:
        result = _regex_extract(text)
        return result if isinstance(result, dict) else {}
    except Exception:
        return {}


# --------------------------------------------------------------------------
# Per-turn language detection (script first, then romanised heuristics)
# --------------------------------------------------------------------------

_SCRIPT_RANGES = [
    ("hi-IN", 0x0900, 0x097F),   # Devanagari
    ("bn-IN", 0x0980, 0x09FF),   # Bengali
    ("pa-IN", 0x0A00, 0x0A7F),   # Gurmukhi
    ("gu-IN", 0x0A80, 0x0AFF),   # Gujarati
    ("or-IN", 0x0B00, 0x0B7F),   # Oriya
    ("ta-IN", 0x0B80, 0x0BFF),   # Tamil
    ("te-IN", 0x0C00, 0x0C7F),   # Telugu
    ("kn-IN", 0x0C80, 0x0CFF),   # Kannada
    ("ml-IN", 0x0D00, 0x0D7F),   # Malayalam
]

# Romanised keyword weights: 3 = near-unambiguous, 1 = supporting.
_ROMANISED: dict[str, dict[str, int]] = {
    "hi-IN": {
        "mujhe": 3, "mera": 2, "meri": 2, "nahi": 2, "nahin": 2,
        "gaadi": 2, "gadi": 2, "chot": 2, "lagi": 2, "kahan": 2,
        "kaise": 2, "kyun": 2, "kyunki": 3, "chahiye": 3, "batao": 2,
        "bataiye": 3, "samajh": 2, "lekin": 2, "bahut": 2, "thoda": 2,
        "abhi": 1, "kal": 1, "aaj": 1, "hua": 1, "hui": 1, "gaya": 1,
        "gayi": 1, "hai": 1, "hain": 1, "tha": 1, "thi": 1, "kya": 1,
        "kab": 1, "aur": 1, "usko": 2, "sab": 1, "theek": 2,
        "accha": 1, "haan": 1, "matlab": 1, "wala": 1, "wali": 1,
    },
    "ml-IN": {
        "enikku": 3, "enikk": 3, "parikkilla": 3, "parikilla": 3,
        "ormayilla": 3, "ariyilla": 3, "manassilayilla": 3,
        "kittiyilla": 3, "apakadam": 3, "idichu": 3, "njan": 3,
        "ente": 2, "evide": 2, "eppol": 2, "eppo": 1, "engane": 2,
        "entha": 2, "enth": 2, "aanu": 2, "aano": 2, "alla": 1,
        "illa": 1, "illallo": 2, "vandi": 1, "venam": 2, "venda": 2,
        "vannu": 2, "poyi": 2, "undu": 1, "und": 1, "aarum": 2,
        "parikk": 2, "murivu": 2, "sheriyanu": 2, "pokam": 1,
        "cheythu": 2, "aayi": 1, "aayirunnu": 2, "innale": 2,
        "innu": 1, "ravile": 2, "vaikunneram": 2,
    },
    "ta-IN": {
        "enakku": 3, "theriyala": 3, "theriyadhu": 3, "theriyum": 2,
        "sollunga": 3, "aagiduchu": 3, "aachu": 2, "eppadi": 2,
        "enga": 2, "enna": 1, "naan": 2, "venum": 2, "vendam": 2,
        "vandhu": 2, "paathen": 2, "irukku": 2, "illai": 2,
        "konjam": 1, "romba": 2, "nethu": 2, "kaalaila": 2,
        "adichiduchu": 3, "kaayam": 2,
    },
}
_ENGLISH_WORDS = {
    "the": 2, "my": 2, "i": 1, "was": 2, "is": 1, "are": 1, "and": 1,
    "at": 1, "near": 1, "please": 2, "yesterday": 2, "today": 1,
    "dont": 2, "don't": 2, "know": 1, "nobody": 2, "hurt": 1,
    "happened": 2, "another": 1, "other": 1, "front": 1, "back": 1,
}


def detect_language_detailed(text: str) -> dict:
    """Return {language, method, scores}. Stateless: call once per turn,
    so a caller switching language mid-call is picked up next turn."""
    if not isinstance(text, str) or not text.strip():
        return {"language": "en-IN", "method": "default", "scores": {}}

    script_counts: dict[str, int] = {}
    for ch in text:
        code = ord(ch)
        for lang, lo, hi in _SCRIPT_RANGES:
            if lo <= code <= hi:
                script_counts[lang] = script_counts.get(lang, 0) + 1
                break
    if script_counts:
        best, count = max(script_counts.items(), key=lambda kv: kv[1])
        latin = sum(1 for c in text if c.isascii() and c.isalpha())
        if count >= 2 and count * 3 >= latin:
            return {"language": best, "method": "script",
                    "scores": script_counts}

    tokens = re.findall(r"[a-z']+", text.lower())
    scores: dict[str, int] = {}
    for lang, keywords in _ROMANISED.items():
        score = sum(keywords.get(tok, 0) for tok in tokens)
        if score:
            scores[lang] = score
    english = sum(_ENGLISH_WORDS.get(tok, 0) for tok in tokens)
    if english:
        scores["en-IN"] = english

    if scores:
        best, best_score = max(scores.items(), key=lambda kv: kv[1])
        # A romanised language needs real evidence (>=2) and must beat
        # English; single weak hits fall back to English.
        if best != "en-IN" and best_score >= 2 and best_score > english:
            return {"language": best, "method": "romanised",
                    "scores": scores}
    return {"language": "en-IN", "method": "english-or-default",
            "scores": scores}


def detect_language(text: str) -> str:
    """BCP-47-ish code for one turn, e.g. 'en-IN', 'hi-IN', 'ml-IN'."""
    return detect_language_detailed(text)["language"]


# --------------------------------------------------------------------------
# TTS cache (thread-safe LRU keyed by (text, language))
# --------------------------------------------------------------------------

class TTSCache:
    def __init__(self, maxsize: int = 128, max_value_bytes: int = 2_000_000):
        if maxsize < 1:
            raise ValueError("maxsize must be >= 1")
        self.maxsize = maxsize
        self.max_value_bytes = max_value_bytes
        self._data: "OrderedDict[tuple[str, str], bytes]" = OrderedDict()
        self._lock = threading.Lock()
        self._hits = self._misses = self._evictions = 0

    @staticmethod
    def _key(text: str, language: str | None) -> tuple[str, str]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        if len(text) > 1_000:
            raise ValueError("text is too long for the TTS cache (max 1000)")
        return (text.strip(), (language or "en-IN").strip() or "en-IN")

    def get(self, text: str, language: str | None = "en-IN") -> bytes | None:
        key = self._key(text, language)
        with self._lock:
            value = self._data.get(key)
            if value is None:
                self._misses += 1
                return None
            self._data.move_to_end(key)
            self._hits += 1
            return value

    def put(self, text: str, language: str | None, audio: bytes) -> None:
        key = self._key(text, language)
        if not isinstance(audio, (bytes, bytearray)) or not audio:
            raise ValueError("audio must be non-empty bytes")
        if len(audio) > self.max_value_bytes:
            raise ValueError("audio too large to cache")
        with self._lock:
            self._data[key] = bytes(audio)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
                self._evictions += 1

    def get_or_create(self, text: str, language: str | None,
                      factory: Callable[[], bytes]) -> bytes:
        cached = self.get(text, language)
        if cached is not None:
            return cached
        audio = factory()  # outside the lock: synthesis may be slow
        self.put(text, language, audio)
        return audio

    def stats(self) -> dict:
        with self._lock:
            total = self._hits + self._misses
            return {
                "hits": self._hits, "misses": self._misses,
                "evictions": self._evictions, "size": len(self._data),
                "maxsize": self.maxsize,
                "hit_rate": round(self._hits / total, 4) if total else 0.0,
            }

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._hits = self._misses = self._evictions = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


tts_cache = TTSCache()


def tts_cache_get(text: str, language: str | None = "en-IN") -> bytes | None:
    return tts_cache.get(text, language)


def tts_cache_put(text: str, language: str | None, audio: bytes) -> None:
    tts_cache.put(text, language, audio)


def tts_cache_stats() -> dict:
    return tts_cache.stats()


def tts_cache_clear() -> None:
    tts_cache.clear()


# --------------------------------------------------------------------------
# Benchmark placeholder (filled in once the benchmark run lands)
# --------------------------------------------------------------------------

BENCHMARK_SUMMARY: dict = {
    "status": "measured",
    "updated_at": "2026-12-13",
    "summary": "1074 synthetic utterances, 1274 field checks, 540 ID checks. Full pipeline 100% field and ID accuracy clean; regex-only baseline 93.7% field. Template-generated data: regression coverage, not real-world accuracy.",
    "field_accuracy": 1.0,
    "id_accuracy": 1.0,
    "baseline_field_accuracy": 0.937,
    "noise_combined_accuracy": 0.859,
    "local_turn_median_ms": 0.565,
    "live_typed_turn_seconds": 0.65,
    "live_tts_seconds": 2.7,
    "datasets": [{"name": "claim_utterances", "rows": 1074, "field_checks": 1274, "id_checks": 540}],
    "metrics": {"policy_id": "270/270", "vehicle_id": "270/270"},
    "note": "See docs/benchmark-results.md for noise variants and caveats.",
}


# --------------------------------------------------------------------------
# FastAPI router
# --------------------------------------------------------------------------

router = APIRouter(tags=["extras"])


class StatusBody(BaseModel):
    status: str = Field(max_length=40)


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)


def _claim_or_422(raw: Any) -> dict:
    try:
        return normalise_claim(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/insurer/claims")
def insurer_list_claims(status: str | None = Query(default=None)):
    try:
        claims = list_claims(status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"claims": claims, "count": len(claims)}


@router.post("/api/insurer/claims", status_code=201)
def insurer_add_claim(claim: dict = Body(...)):
    _claim_or_422(claim)  # validate first for a clean 422
    try:
        stored = add_claim(claim)
    except ValueError as exc:
        code = 409 if "already exists" in str(exc) else 422
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return stored


@router.get("/api/insurer/claims/{reference}")
def insurer_get_claim(reference: str):
    claim = get_claim(reference)
    if claim is None:
        raise HTTPException(status_code=404, detail="claim not found")
    return claim


@router.patch("/api/insurer/claims/{reference}/status")
def insurer_update_status(reference: str, body: StatusBody):
    try:
        return update_status(reference, body.status)
    except KeyError:
        raise HTTPException(status_code=404, detail="claim not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/claim/status/{reference}")
def claim_status(reference: str):
    """User-facing status lookup by receipt or insurer reference.

    Returns status only (plus when it was submitted); never any promise
    about approval, amount, or fault.
    """
    claim = find_claim_by_any_reference(reference)
    if claim is not None:
        return {
            "reference": claim.get("user_reference") or claim["reference"],
            "insurer_reference": claim["reference"],
            "status": claim["status"],
            "submitted_at": claim.get("submitted_at"),
            "possible_duplicate": bool(claim.get("possible_duplicate")),
            "timeline": claim_timeline(claim),
        }
    if _storage is not None:
        try:
            record = (_storage.get_claim_record(normalise_reference(reference))
                      or _storage.get_claim_record(reference.strip()))
        except Exception:
            record = None
        if record:
            return {
                "reference": record.get("reference", normalise_reference(reference)),
                "insurer_reference": None,
                "status": record.get("status") or "Submitted",
                "submitted_at": record.get("created_at"),
                "possible_duplicate": False,
                "timeline": claim_timeline(record),
            }
    raise HTTPException(
        status_code=404,
        detail="We could not find a claim with that reference. "
               "Please check the reference on your claim receipt and try again.",
    )


@router.get("/api/insurer/analytics")
def insurer_analytics_endpoint():
    return insurer_analytics()


@router.post("/api/claim/reconstruction")
def claim_reconstruction(claim: dict = Body(...)):
    """Scene diagram + timeline from a claim dict / narrative."""
    if _reconstruction is None:
        raise HTTPException(status_code=503, detail="reconstruction unavailable")
    narrative = claim.get("narrative") if isinstance(claim, dict) else ""
    return _reconstruction.reconstruction(
        claim, narrative if isinstance(narrative, str) else "")


@router.post("/api/claim/pdf")
def claim_pdf(claim: dict = Body(...)):
    _claim_or_422(claim)
    try:
        pdf, reference = generate_claim_pdf(claim)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=pdf, media_type="application/pdf",
        headers={"Content-Disposition":
                 f'attachment; filename="claim-{reference}.pdf"'})


@router.get("/api/demo/noise.wav")
def demo_noise(duration: float = Query(default=3.0, ge=0.1, le=10.0)):
    return Response(content=generate_noise_wav(duration),
                    media_type="audio/wav",
                    headers={"Content-Disposition":
                             'inline; filename="traffic-noise.wav"'})


@router.post("/api/demo/noisy")
def demo_noisy(body: TextBody):
    variants = []
    for variant in noisy_transcript_variants(body.text):
        variants.append({**variant, "extraction": _extract(variant["text"])})
    return {
        "original": body.text,
        "language": detect_language(body.text),
        "extraction": _extract(body.text),
        "extraction_available": _regex_extract is not None,
        "variants": variants,
    }


@router.post("/api/demo/language")
def demo_language(body: TextBody):
    return detect_language_detailed(body.text)


@router.get("/api/demo/benchmark")
def demo_benchmark():
    return JSONResponse(copy.deepcopy(BENCHMARK_SUMMARY))
