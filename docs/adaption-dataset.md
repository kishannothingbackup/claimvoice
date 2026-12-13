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
- Platform upload pending Adaption account signup via HackOdisha referral.
