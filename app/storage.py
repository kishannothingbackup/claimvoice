"""Durable claim storage for ClaimVoice.

Uses Vercel KV / Upstash Redis REST API when configured (recommended for
stateless serverless deployments like Vercel), and falls back to stdlib SQLite
for local / single-instance deployments (with /tmp fallback on read-only FS).
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent


def _kv_config() -> tuple[str, str] | None:
    url = os.getenv("KV_REST_API_URL") or os.getenv("UPSTASH_REDIS_REST_URL")
    token = os.getenv("KV_REST_API_TOKEN") or os.getenv("UPSTASH_REDIS_REST_TOKEN")
    if url and token:
        return url.rstrip("/"), token
    return None


def _default_db_path() -> Path:
    configured = os.getenv("CLAIM_DB_PATH")
    if configured:
        return Path(configured)
    local_dir = ROOT / "data"
    try:
        local_dir.mkdir(parents=True, exist_ok=True)
        probe = local_dir / ".write_probe"
        probe.touch()
        probe.unlink()
        return local_dir / "claims.db"
    except OSError:
        return Path("/tmp/claimvoice_claims.db")


def _init_sqlite(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS claims (
            reference TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _proxy() -> str | None:
    return os.getenv("https_proxy") or os.getenv("HTTPS_PROXY")


def save_claim(record: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    """Persist a completed claim record durably. Returns storage metadata."""
    reference = str(record["reference"]).strip().upper()
    session_id = record.get("session_id", "")
    created_at = record.get("created_at") or datetime.now(timezone.utc).isoformat()
    enriched = {**record, "created_at": created_at}
    payload = json.dumps(enriched, ensure_ascii=False)

    kv = _kv_config()
    if kv and db_path is None:
        url, token = kv
        resp = httpx.post(
            f"{url}/set/claim:{reference}",
            proxy=_proxy(),
            trust_env=False,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            content=payload,
            timeout=10.0,
        )
        resp.raise_for_status()
        return {"persisted": True, "backend": "kv_rest", "reference": reference, "created_at": created_at}

    target = db_path or _default_db_path()
    conn = _init_sqlite(target)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO claims (reference, session_id, created_at, payload_json) VALUES (?, ?, ?, ?)",
            (reference, session_id, created_at, payload),
        )
        conn.commit()
    finally:
        conn.close()
    return {"persisted": True, "backend": "sqlite", "path": str(target), "reference": reference, "created_at": created_at}


def get_claim_record(reference: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """Retrieve a persisted claim record by reference number, or None."""
    reference = reference.strip().upper()
    kv = _kv_config()
    if kv and db_path is None:
        url, token = kv
        resp = httpx.get(
            f"{url}/get/claim:{reference}",
            proxy=_proxy(),
            trust_env=False,
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )
        resp.raise_for_status()
        result = resp.json().get("result")
        if not result:
            return None
        return json.loads(result) if isinstance(result, str) else result

    target = db_path or _default_db_path()
    if not target.exists():
        return None
    conn = _init_sqlite(target)
    try:
        row = conn.execute(
            "SELECT payload_json FROM claims WHERE reference = ?",
            (reference,),
        ).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        conn.close()
