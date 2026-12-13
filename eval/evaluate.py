"""Evaluate ClaimVoice deterministic extraction against the synthetic dataset.

Runtime AI stays Gnani-only (Prisma/Evon/Timbre); this harness measures the
deterministic layer (app.claim.regex_extract + detect_intent) that guards IDs,
dates and yes/no answers. Free-text fields Evon fills in production
(location phrasing, damage narrative) are scored only where the deterministic
layer claims them.
Usage: python3 eval/evaluate.py [--json]
"""
import json, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.claim import regex_extract, detect_intent

DATA = Path(__file__).parent.parent / "data" / "claim_utterances.jsonl"

def norm(field, value):
    if isinstance(value, list):
        return sorted(str(x).lower() for x in value)
    if isinstance(value, str):
        return value.replace(" ", "").upper() if field.endswith("_number") else value.lower()
    return value

def main():
    rows = [json.loads(l) for l in open(DATA)]
    field_tot, field_ok = defaultdict(int), defaultdict(int)
    lang_tot, lang_ok = defaultdict(int), defaultdict(int)
    failures = []
    for r in rows:
        got = regex_extract(r["utterance"], r["pending_field"])
        if "intent" in r["expected"]:
            got = {"intent": detect_intent(r["utterance"])}
        for field, want in r["expected"].items():
            ok = norm(field, got.get(field)) == norm(field, want)
            field_tot[field] += 1; field_ok[field] += ok
            lang_tot[r["language"]] += 1; lang_ok[r["language"]] += ok
            if not ok:
                failures.append({**r, "field": field, "got": got.get(field)})
    total, correct = sum(field_tot.values()), sum(field_ok.values())
    report = {
        "rows": len(rows), "field_checks": total,
        "overall_accuracy": round(correct / total, 4),
        "by_field": {f: round(field_ok[f] / field_tot[f], 4) for f in sorted(field_tot)},
        "by_language": {l: round(lang_ok[l] / lang_tot[l], 4) for l in sorted(lang_tot)},
        "failures": failures[:50], "failure_count": len(failures),
    }
    if "--json" in sys.argv:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"rows={report['rows']} checks={total} accuracy={report['overall_accuracy']:.1%}")
        for k, v in report["by_field"].items(): print(f"  field {k}: {v:.1%}")
        for k, v in report["by_language"].items(): print(f"  lang {k}: {v:.1%}")
        for f in failures[:15]:
            print(f"  FAIL [{f['category']}] {f['utterance']!r} want {f['field']}="
                  f"{f['expected'][f['field']]!r} got {f['got']!r}")

if __name__ == "__main__":
    main()
