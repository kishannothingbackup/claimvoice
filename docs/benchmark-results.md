# ClaimVoice benchmark results

Measured 13 Dec 2026 by re-running `python3 eval/benchmark.py` at HEAD
`5ceea79`. The offline accuracy/latency numbers below are from that run;
the live-site timings at the end are from deployed-site checks the same
day. Reproduce the offline part any time with:

```bash
python3 eval/benchmark.py          # table
python3 eval/benchmark.py --json   # full report incl. failure samples
```

## What was measured

- **Dataset:** `data/claim_utterances.jsonl` — **1,074 synthetic
  utterances** (English, Hindi, Hinglish, romanised Malayalam),
  **1,274 expected field checks**, of which **540 are ID checks**
  (270 policy numbers + 270 vehicle numbers). Synthetic only: invented
  IDs, no real registrations or personal details.
- **Baseline pipeline:** `app.claim.regex_extract` alone.
- **Full pipeline:** `regex_extract` + `detect_intent` +
  `apply_extraction` into a fresh `Claim` per utterance, scored on the
  stored claim fields plus the detected intent. This is the deterministic
  layer that guards IDs, dates and yes/no answers in production. Gnani
  Evon fills free-text fields on top of it and is deliberately not in
  this loop, so nothing here depends on network or an API key.
- **Comparison is canonical, not string-exact.** Plates compare as
  state + zero-padded RTO + series + zero-padded number, so `MP17S882`,
  `MP 17 S 882` and the stored `MP 17 S 0882` are the same plate — and a
  stored `EL` series is never re-read as the letter-word "el" → L.
  Policy numbers compare compact/upper-case, lists sorted/lower-case,
  other strings stripped/lower-case, booleans exactly.
- **Noisy variants** are deterministic transcript corruptions (no RNG):
  same input, same variant, every run.

## Results

| Pipeline / variant | Field accuracy | ID accuracy |
|---|---|---|
| Baseline (regex only), clean | 1194/1274 — **93.7%** | 540/540 — **100%** |
| Full, clean | 1274/1274 — **100%** | 540/540 — **100%** |
| Full, plate spaces | 1274/1274 — **100%** | 540/540 — **100%** |
| Full, number-word swap | 1262/1274 — **99.1%** | 540/540 — **100%** |
| Full, aam/peem | 1250/1274 — **98.1%** | 540/540 — **100%** |
| Full, filler | 1130/1274 — **88.7%** | 506/540 — **93.7%** |
| Full, combined noise | 1094/1274 — **85.9%** | 506/540 — **93.7%** |

Variant definitions:

- **Plate spaces** — compact plate spaced into groups
  (`KA05MX4321` → `KA 05 MX 4321`).
- **Number-word swap** — English digit words swapped to Hindi
  (`five` → `paanch`, `nine` → `nau`, …).
- **Aam/peem** — STT meridiem artefacts: `am` → `aam`, `pm` → `peem`.
- **Filler** — every answer wrapped in hesitation filler:
  `uh, um, <utterance>, like`.
- **Combined** — all four corruptions at once, in that fixed order.

## Reading the numbers honestly

- **The baseline gap is entirely intent.** Regex alone gets every
  field right except the 80 edge-intent checks (don't-know, skip,
  repeat, why, cancel, start-over…) — 0/80. `detect_intent` plus the
  claim state machine is what closes 93.7% → 100%. IDs are 100% even
  for the baseline on clean text, which is the point of the design: a
  wrong policy/vehicle number costs double, so IDs never depend on the
  LLM.
- **Clean 100% is regression coverage, not a real-world claim.** The
  dataset is template-generated; 100% means known utterance shapes in
  four languages keep parsing, not that roadside speech is solved. The
  noisy variants are the informative numbers.
- **Plate spacing and Hindi digit words cost nothing on IDs.** Both
  keep ID accuracy at 100%. The 12 number-word-swap failures are all
  datetimes like "nau forty paanch", where the Hindi minute tail is
  dropped (9:45 heard as 9:40) — a read-back-visible error, not a
  silent ID error.
- **Aam is handled, peem is not.** All 24 aam/peem failures are written
  PM times ("yesterday at 9:45 peem" → meridiem lost). The dataset
  already contained `aam` artefacts and the parser covers them; `peem`
  is the exposed gap this benchmark found.
- **Filler is the real weakness, and it fails safe.** Wrapping bare
  answers in "uh, um, …, like" drops field accuracy to 88.7%: bare
  policy numbers (32), bare yes/no injury and third-party answers
  (30 + 24), intents (16), 2 spoken plates, and 40 locations that keep
  a trailing ", like". Crucially, **every ID failure under filler and
  combined noise is a missing value, never a wrong ID stored**
  (104 of the 144 filler failures are missing values; the 40
  wrong-values are the trailing-`like` locations). In the live flow a
  missing value triggers a re-ask, and every ID still has to survive
  character-by-character read-back confirmation before submit — so the
  failure mode is an extra question, not a corrupted claim.
- **Combined noise (85.9%)** is roughly the sum of the individual
  losses, with no interaction blow-up: 104 missing + 76 wrong-value
  (40 locations, 36 datetimes), ID accuracy still 93.7% with zero
  wrong IDs.

## Latency

Local deterministic turn (full pipeline, this machine, 1,074 utterances
× 3 repeats after warm-up, 3,222 samples):

- **Median 0.568 ms, p95 0.999 ms** per utterance. The deterministic
  layer is effectively free next to speech recognition/synthesis.

Live site (https://claimvoice-backup20.vercel.app, checked 13 Dec 2026):

- **Typed turn ≈ 0.65 s** end to end.
- **TTS (Timbre) ≈ 1.8–2.8 s uncached, ≈ 0.47 s cached** — the cache is
  why repeated prompts and read-backs feel fast after the first play.
- A full voice turn is dominated by Gnani STT/LLM/TTS latency
  (~14–18 s per turn in earlier live checks), not by anything measured
  in this benchmark; that is stated plainly rather than hidden behind
  the sub-millisecond local number.

## What this does not show

- Real STT errors on real roadside audio (accents, traffic noise,
  phone mics). The noise variants imitate transcript artefacts only.
  The `/demo` noise demo exists so judges can hear/see that gap being
  tested rather than asserted away.
- Evon free-text extraction quality (location/damage phrasing beyond
  the deterministic shapes in the dataset).
- Anything about claim outcomes: ClaimVoice never promises approval,
  amount or fault, and no benchmark here changes that.
