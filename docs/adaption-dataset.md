# Adaption dataset

- File: `data/claim_utterances.jsonl` (also `.csv` for upload)
- Rows: 1,074 synthetic utterances; languages en/hi/hinglish/ml (romanised)
- Schema: `utterance`, `language`, `pending_field`, `category`, `expected`
  (field → value JSON; intent rows use `{"intent": ...}`)
- Regenerate: `python3 data/generate_dataset.py` (seeded, deterministic)
- Evaluate: `python3 eval/evaluate.py` (add `--json` for machine-readable)
- Baseline 80.5% → 100% field accuracy on this synthetic set after
  dataset-driven parser fixes. Template-generated: regression coverage,
  not a real-world accuracy claim.
- Runtime remains Gnani-only; Adaption is offline dataset optimisation.

## Adaption run (13 Dec 2026)

- Uploaded to Adaption as "ClaimVoice claim utterances"
  (dataset `4a75f0c4-f3b1-486d-9388-78eb3c7f9834`): 1,074 rows,
  `utterance` as prompt/input, `expected_json` as completion/output;
  instruction dataset, no expansion, Prompt Deduplication and
  House Special defaults kept.
- Adaption diagnosis of the upload: quality **6/10, "Poor quality"** —
  strengths: valid JSON, consistent formatting, clear task;
  weaknesses: sparse completions and repeated prompt patterns.
- Cost: **11 credits** (balance 1,250 → 1,239 on the Free plan).
  Export used the free-plan public export; no purchase/upgrade.
- Adapted version `5b6f79e4-be57-4de2-bdb8-3ef4a6dcb1f4` finished with
  status Success. Adaption Measure tab: quality **6.0 → 6.4 (+6.7%)**,
  grade C → C, percentile 3.3 → 5.7.
- Export saved at
  `data/adapted/ClaimVoice_claim_utterances_adapted.csv`:
  **679 rows** (deduplicated down from 1,074; 647 unique utterances),
  languages en 422 / hinglish 114 / hi 77 / ml 66, all 26 categories kept.
  Columns: `utterance`, `expected_json`, `enhanced_prompt` (empty),
  `enhanced_completion`, `category`, `language`, `pending_field`.

## Evaluating the adapted export

`python3 eval/evaluate_adapted.py` (results in
`data/adapted/evaluation.json`):

- `enhanced_completion` is verbose assistant prose (median 125 words,
  mean 150.4), **not structured JSON: 0/679 rows parse as JSON**, so it
  cannot be scored with `eval/evaluate.py`'s field-extraction comparison
  or dropped into ClaimVoice's extraction contract as-is.
- Expected field values still appear in the enhanced text in
  **615/824 checks (74.6%)**; 474/679 rows contain all their expected
  values. By field: location 97.0%, damaged_parts 95.2%,
  vehicle_number 93.3%, policy_number 68.9%, third_party 50.0%,
  intent 46.7%, incident_datetime 27.6%.

Honest takeaway: Adaption's deduplication (1,074 → 679) and its
diagnosis (sparse completions, repeated prompt patterns) are the useful
outputs here. The enhanced completions optimise for a chatty assistant
answer, which is the opposite of the terse JSON extraction ClaimVoice
needs — so the original `expected_json` remains the ground truth for
`eval/evaluate.py`, and the adapted file is kept as evidence of the run,
not as a replacement training/eval set.
