"""ClaimVoice benchmark: clean + noisy deterministic extraction accuracy.

What is measured (offline, no network, no API key):

- Dataset: ``data/claim_utterances.jsonl`` — 1,074 synthetic utterances
  (English / Hindi / Hinglish / romanised Malayalam), 1,274 expected field
  checks, of which 540 are ID checks (270 policy + 270 vehicle numbers).
  Synthetic only: invented IDs, no real registrations or personal details.
- Baseline pipeline: ``app.claim.regex_extract`` alone.
- Full pipeline: ``regex_extract`` + ``detect_intent`` + ``apply_extraction``
  into a fresh ``Claim`` per utterance, scored on the stored claim fields
  (plus the detected intent). This is the deterministic layer that guards
  IDs/dates/yes-no in production; Gnani Evon only fills free-text fields
  on top of it, so Evon is deliberately not in this loop.
- Noisy variants (full pipeline only): deterministic transcript corruptions
  that imitate common STT artefacts. Same input always gives the same
  variant — there is no RNG anywhere in this file.
- Local latency: wall time of one full-pipeline turn per utterance.

Comparison is canonical, not string-exact: plates compare as
state + zero-padded RTO + series + zero-padded number, so ``MP17S882``,
``MP 17 S 882`` and the stored ``MP 17 S 0882`` are the same plate (and a
stored ``EL`` series is never re-read as the letter-word "el" -> L).
Policy numbers compare compact/upper-case; lists compare sorted/lower-case;
other strings compare stripped/lower-case; booleans compare exactly.

Honest caveat: the dataset is template-generated, so clean 100% is
regression coverage of known utterance shapes, not a real-world accuracy
claim. The noisy variants are the more informative numbers: they show
where the deterministic layer breaks (mostly bare answers wrapped in
filler, and ``peem`` for PM) and therefore where read-back confirmation
and re-asking have to carry the claim.

Usage:
    python3 eval/benchmark.py            # human-readable table
    python3 eval/benchmark.py --json     # machine-readable report
    python3 eval/benchmark.py --repeats 5
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.claim import Claim, apply_extraction, detect_intent, regex_extract

DATA = Path(__file__).parent.parent / "data" / "claim_utterances.jsonl"
ID_FIELDS = ("policy_number", "vehicle_number")

_PLATE_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$")
_BH_PLATE_RE = re.compile(r"^(\d{2})BH(\d{1,4})([A-Z]{1,2})$")


def canonical(field: str, value):
    """Canonical form of a field value for comparison (see module docstring)."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, list):
        return sorted(str(x).strip().lower() for x in value)
    if isinstance(value, str):
        if field == "vehicle_number":
            compact = re.sub(r"[^A-Za-z0-9]", "", value).upper()
            m = _PLATE_RE.match(compact)
            if m:
                return (m.group(1) + m.group(2).zfill(2)
                        + m.group(3) + m.group(4).zfill(4))
            m = _BH_PLATE_RE.match(compact)
            if m:
                return m.group(1) + "BH" + m.group(2).zfill(4) + m.group(3)
            return compact
        if field == "policy_number":
            return re.sub(r"[^A-Za-z0-9]", "", value).upper()
        return value.strip().lower()
    return value


# --------------------------------------------------------------------------
# Pipelines under test
# --------------------------------------------------------------------------

def baseline_pipeline(text: str, pending_field: str | None) -> dict:
    """Regex extraction only — no intent detection, no claim state machine."""
    return regex_extract(text, pending_field)


def full_pipeline(text: str, pending_field: str | None) -> dict:
    """regex_extract + detect_intent + apply_extraction into a fresh Claim."""
    extracted = regex_extract(text, pending_field)
    intent = detect_intent(text)
    claim = Claim()
    apply_extraction(claim, dict(extracted), text, pending_field=pending_field)
    out = dict(claim.fields)
    if intent:
        out["intent"] = intent
    return out


# --------------------------------------------------------------------------
# Deterministic noisy-transcript variants
# --------------------------------------------------------------------------

_EN_TO_HI_DIGITS = {
    "zero": "shunya", "one": "ek", "two": "do", "three": "teen",
    "four": "chaar", "five": "paanch", "six": "chhe", "seven": "saat",
    "eight": "aath", "nine": "nau",
}
_EN_DIGIT_WORD_RE = re.compile(
    r"\b(" + "|".join(_EN_TO_HI_DIGITS) + r")\b", re.I)
_COMPACT_PLATE_RE = re.compile(r"\b([A-Z]{2})(\d{2})([A-Z]{1,3})(\d{4})\b")


def plate_spaces(text: str) -> str:
    """Compact plate -> grouped spaces: KA05MX4321 -> 'KA 05 MX 4321'."""
    return _COMPACT_PLATE_RE.sub(r"\1 \2 \3 \4", text)


def number_word_swap(text: str) -> str:
    """English digit words -> Hindi digit words (five -> paanch, ...)."""
    return _EN_DIGIT_WORD_RE.sub(
        lambda m: _EN_TO_HI_DIGITS[m.group(1).lower()], text)


def aam_peem(text: str) -> str:
    """STT meridiem artefacts: am -> aam, pm -> peem."""
    text = re.sub(r"\bam\b", "aam", text, flags=re.I)
    return re.sub(r"\bpm\b", "peem", text, flags=re.I)


def filler(text: str) -> str:
    """Hesitation filler around the whole answer: 'uh, um, ..., like'."""
    return f"uh, um, {text}, like"


def combined(text: str) -> str:
    """All four corruptions at once, in a fixed order."""
    return filler(aam_peem(number_word_swap(plate_spaces(text))))


VARIANTS = {
    "clean": lambda text: text,
    "plate_spaces": plate_spaces,
    "number_word_swap": number_word_swap,
    "aam_peem": aam_peem,
    "filler": filler,
    "combined": combined,
}

VARIANT_DESCRIPTIONS = {
    "clean": "utterance as written",
    "plate_spaces": "compact plate spaced into groups (KA05MX4321 -> KA 05 MX 4321)",
    "number_word_swap": "English digit words swapped to Hindi (five -> paanch)",
    "aam_peem": "am -> aam, pm -> peem (STT meridiem artefacts)",
    "filler": "wrapped in hesitation filler ('uh, um, ..., like')",
    "combined": "plate spaces + number-word swap + aam/peem + filler together",
}


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def score(rows: list[dict], pipeline, transform) -> dict:
    field_tot: dict[str, int] = defaultdict(int)
    field_ok: dict[str, int] = defaultdict(int)
    failures = []
    for row in rows:
        text = transform(row["utterance"])
        got = pipeline(text, row["pending_field"])
        for field_name, want in row["expected"].items():
            ok = canonical(field_name, got.get(field_name)) == canonical(
                field_name, want)
            field_tot[field_name] += 1
            field_ok[field_name] += ok
            if not ok:
                failures.append({
                    "category": row["category"],
                    "field": field_name,
                    "utterance": text,
                    "want": want,
                    "got": got.get(field_name),
                })
    total = sum(field_tot.values())
    correct = sum(field_ok.values())
    id_total = sum(field_tot[f] for f in ID_FIELDS)
    id_correct = sum(field_ok[f] for f in ID_FIELDS)
    return {
        "field_correct": correct,
        "field_checks": total,
        "field_accuracy": round(correct / total, 4) if total else 0.0,
        "id_correct": id_correct,
        "id_checks": id_total,
        "id_accuracy": round(id_correct / id_total, 4) if id_total else 0.0,
        "by_field": {
            f: {"correct": field_ok[f], "checks": field_tot[f],
                "accuracy": round(field_ok[f] / field_tot[f], 4)}
            for f in sorted(field_tot)
        },
        "failure_count": len(failures),
        "failures": failures[:20],
    }


def _percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * pct // 100))  # ceil without float error
    return ordered[min(len(ordered), int(rank)) - 1]


def measure_latency(rows: list[dict], repeats: int) -> dict:
    """Per-utterance full-pipeline wall time, after one warm-up pass."""
    for row in rows:  # warm-up: imports/caches/regex compilation
        full_pipeline(row["utterance"], row["pending_field"])
    times_ms: list[float] = []
    for _ in range(max(1, repeats)):
        for row in rows:
            start = time.perf_counter_ns()
            full_pipeline(row["utterance"], row["pending_field"])
            times_ms.append((time.perf_counter_ns() - start) / 1e6)
    return {
        "pipeline": "full (regex_extract + detect_intent + apply_extraction)",
        "utterances": len(rows),
        "repeats": max(1, repeats),
        "samples": len(times_ms),
        "median_ms": round(statistics.median(times_ms), 3),
        "p95_ms": round(_percentile(times_ms, 95), 3),
        "mean_ms": round(statistics.mean(times_ms), 3),
    }


def run(repeats: int = 3) -> dict:
    rows = [json.loads(line) for line in open(DATA, encoding="utf-8")]
    field_checks = sum(len(r["expected"]) for r in rows)
    id_checks = sum(
        1 for r in rows for f in r["expected"] if f in ID_FIELDS)
    return {
        "dataset": {
            "path": "data/claim_utterances.jsonl",
            "rows": len(rows),
            "field_checks": field_checks,
            "id_checks": id_checks,
            "languages": sorted({r["language"] for r in rows}),
            "note": ("Synthetic, template-generated utterances; clean 100% is "
                     "regression coverage, not a real-world accuracy claim."),
        },
        "baseline_clean": score(rows, baseline_pipeline, VARIANTS["clean"]),
        "full": {
            name: score(rows, full_pipeline, transform)
            for name, transform in VARIANTS.items()
        },
        "variant_descriptions": VARIANT_DESCRIPTIONS,
        "local_latency": measure_latency(rows, repeats),
    }


def _pct(accuracy: float) -> str:
    return f"{accuracy:.1%}"


def print_table(report: dict) -> None:
    d = report["dataset"]
    print(f"Dataset: {d['path']} — {d['rows']} rows, "
          f"{d['field_checks']} field checks, {d['id_checks']} ID checks")
    print()
    print(f"{'Pipeline / variant':<38} {'Field':>14} {'ID':>14}")
    print("-" * 68)
    base = report["baseline_clean"]
    print(f"{'baseline (regex only), clean':<38} "
          f"{base['field_correct']}/{base['field_checks']} "
          f"{_pct(base['field_accuracy']):>6} "
          f"{base['id_correct']}/{base['id_checks']} "
          f"{_pct(base['id_accuracy']):>6}")
    for name, result in report["full"].items():
        label = f"full, {name}"
        print(f"{label:<38} "
              f"{result['field_correct']}/{result['field_checks']} "
              f"{_pct(result['field_accuracy']):>6} "
              f"{result['id_correct']}/{result['id_checks']} "
              f"{_pct(result['id_accuracy']):>6}")
    print()
    print("Variants (deterministic, full pipeline):")
    for name, desc in report["variant_descriptions"].items():
        if name != "clean":
            print(f"  {name}: {desc}")
    lat = report["local_latency"]
    print()
    print(f"Local deterministic turn ({lat['pipeline']}): "
          f"median {lat['median_ms']} ms, p95 {lat['p95_ms']} ms "
          f"({lat['samples']} samples = {lat['utterances']} utterances x "
          f"{lat['repeats']} repeats, after warm-up)")
    print()
    print("Caveat: template-generated synthetic data — clean 100% is "
          "regression coverage of known shapes, not real-world accuracy. "
          "Noisy variants show where read-back/re-ask must carry the claim.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true",
                        help="print the full report as JSON")
    parser.add_argument("--repeats", type=int, default=3,
                        help="latency timing repeats (default 3)")
    args = parser.parse_args()
    report = run(repeats=args.repeats)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_table(report)


if __name__ == "__main__":
    main()
