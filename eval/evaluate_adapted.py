"""Evaluate the Adaption-exported dataset in data/adapted/.

The adapted export keeps the original utterance + expected_json columns and
adds an `enhanced_completion`. That completion is verbose assistant prose,
not structured JSON, so it cannot be scored with eval/evaluate.py's
field-extraction comparison directly. This harness measures what the export
actually contains:

- row/language/category counts after Adaption deduplication,
- whether enhanced_completion parses as JSON (the format ClaimVoice needs),
- how often each expected field value still appears in the enhanced text
  (normalised alphanumeric containment), overall and by field.

Usage: python3 eval/evaluate_adapted.py [--json]
"""
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DATA = (Path(__file__).parent.parent / "data" / "adapted"
        / "ClaimVoice_claim_utterances_adapted.csv")


def norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def main():
    rows = list(csv.DictReader(open(DATA, encoding="utf-8-sig")))
    field_tot, field_ok = defaultdict(int), defaultdict(int)
    json_ok = 0
    rows_all_values = 0
    word_counts = []
    for r in rows:
        enhanced = r["enhanced_completion"]
        word_counts.append(len(enhanced.split()))
        try:
            json.loads(enhanced)
            json_ok += 1
        except (ValueError, TypeError):
            pass
        haystack = norm(enhanced)
        all_hit = True
        for field, want in json.loads(r["expected_json"]).items():
            for value in want if isinstance(want, list) else [want]:
                if isinstance(value, bool) or value is None:
                    continue
                hit = bool(norm(value)) and norm(value) in haystack
                field_tot[field] += 1
                field_ok[field] += hit
                all_hit = all_hit and hit
        rows_all_values += all_hit
    total, correct = sum(field_tot.values()), sum(field_ok.values())
    word_counts.sort()
    report = {
        "rows": len(rows),
        "unique_utterances": len({r["utterance"] for r in rows}),
        "by_language": dict(sorted(Counter(r["language"] for r in rows).items())),
        "categories": len({r["category"] for r in rows}),
        "enhanced_completion_valid_json_rows": json_ok,
        "enhanced_completion_words_median": word_counts[len(word_counts) // 2],
        "enhanced_completion_words_mean": round(sum(word_counts) / len(word_counts), 1),
        "expected_value_checks": total,
        "expected_values_present_in_enhanced": correct,
        "expected_value_presence": round(correct / total, 4) if total else None,
        "rows_with_all_expected_values_present": rows_all_values,
        "by_field_presence": {
            f: round(field_ok[f] / field_tot[f], 4) for f in sorted(field_tot)
        },
    }
    if "--json" in sys.argv:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"rows={report['rows']} unique_utterances={report['unique_utterances']}")
        print(f"enhanced_completion valid JSON: {json_ok}/{len(rows)} rows")
        print(f"expected values present in enhanced text: "
              f"{correct}/{total} = {report['expected_value_presence']:.1%}")
        for f, v in report["by_field_presence"].items():
            print(f"  field {f}: {v:.1%}")


if __name__ == "__main__":
    main()
