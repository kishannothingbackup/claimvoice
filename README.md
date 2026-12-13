# DHWANI — Voice Insurance Assistance

<p align="center"><img src="static/dhwani-logo.png" alt="DHWANI — Voice Insurance Assistance" width="220"></p>

*Formerly ClaimVoice (renamed 13 Dec 2026; repo and live URL unchanged).*

HackOdisha 6.0 · Gnani Problem Statement 2 (Insurance)

**After a crash, nobody can type a form — and nobody wants an
interrogation either.** Dhwani's headline mode is **one voice note**:
the policyholder narrates everything once, like a WhatsApp voice message
(up to 60 seconds, any supported language, English code-mix welcome),
and the whole claim card fills itself — policy, vehicle, date/time,
location, damage, third party (including the other vehicle's plate),
anyone hurt. Dhwani then asks **only** about what is missing and reads
the ID numbers back for confirmation. No question-by-question form.
From that same narrative it also draws an **accident reconstruction**:
a top-down scene diagram (vehicles, impact point, damage highlight)
with a before → impact → after timeline, shown on the claim card,
read-back and receipt, in the claim PDF, and in the insurer view —
labelled schematic, not to scale, fault not determined. A guided
step-by-step mode remains as fallback.
IDs are normalised deterministically, validated, and read back
character-by-character for explicit confirmation before submit — a wrong
policy or vehicle number costs double, so it is never trusted from the
model alone. Injury pauses the claim with 112 first; approval, amount
and fault are never promised. Built **only** on the Gnani API Platform —
no Agent Builder.

**Live:** https://claimvoice-backup20.vercel.app ·
**Insurer / noise / benchmark demo:** https://claimvoice-backup20.vercel.app/demo ·
**Demo script (60–90 s):** [`docs/demo-script.md`](docs/demo-script.md)

> Synthetic policies and vehicles only. No real registration numbers or
> personal details are used anywhere in this project or its tests.

**After submission:** callers track progress by reference
(Submitted → Under Review → Surveyor Assigned → Settled timeline on the
welcome screen and `/demo`), share the summary on WhatsApp, and resume an
interrupted claim after reload (on-device persistence + resume banner).
Hands-free mode auto-listens after each spoken reply and stops on
silence, with push-to-talk as fallback. The insurer view shows an
analytics strip (totals, completion, languages, injury and flagged
counts) and neutral review flags — possible duplicates, same
policy/plate across claims, impossible incident dates — worded as
"please check", never an accusation. Nearest-help cards (hospital /
garage / police, 112 first) are static demo guidance, labelled as such.
Status lookup is
`GET /api/claim/status/{reference}` — status and timeline only, never a
promise. **Poor network:** if submission fails or the phone
is offline, the completed claim is saved on the device and auto-submits
when connectivity returns.

## Tracks

| Track | How Dhwani uses it |
|---|---|
| **Gnani** (runtime) | Prisma v3.0 code-mix STT with insurance keyword biasing, Evon v3.5 for free-text extraction, Timbre v3.0 TTS read-back. API platform only, key server-side. |
| **Adaption** (offline) | Dataset optimisation on our 1,074 synthetic claim utterances: deduplicated to 679 rows, quality 6.0 → 6.4. Enhanced completions are prose, not extraction JSON, so the original expected fields stay ground truth — see [`docs/adaption-dataset.md`](docs/adaption-dataset.md). Runtime stays Gnani-only. |
| **ArgosX** | Security 100, Performance 100, **overall 94**. All 8 findings fixed and live; re-scan to confirm still pending, so 94 is the honest number until it lands. |

## Benchmark (measured, reproducible)

`python3 eval/benchmark.py` — 1,074 synthetic utterances, 1,274 field
checks, 540 ID checks. Full pipeline = `regex_extract` + `detect_intent`
+ `apply_extraction`; noisy variants are deterministic STT-artefact
corruptions. Full method, failure analysis and caveats:
[`docs/benchmark-results.md`](docs/benchmark-results.md).

| Pipeline / variant | Field accuracy | ID accuracy |
|---|---|---|
| Baseline (regex only), clean | 1194/1274 — 93.7% | 540/540 — 100% |
| Full, clean | 1274/1274 — 100% | 540/540 — 100% |
| Full, plate spaces | 100% | 100% |
| Full, number-word swap (en→hi) | 99.1% | 100% |
| Full, aam/peem | 98.1% | 100% |
| Full, filler ("uh, um, …, like") | 88.7% | 93.7% |
| Full, combined noise | 85.9% | 93.7% |

Local deterministic turn: median 0.568 ms, p95 0.999 ms. Live typed turn
≈ 0.65 s; TTS ≈ 1.8–2.8 s uncached, ≈ 0.47 s cached. Honest caveat:
the dataset is template-generated, so clean 100% is regression coverage
of known utterance shapes, not a real-world accuracy claim — and every
ID failure under noise is a missing value that triggers a re-ask, never
a wrong ID stored.

## How it maps to the judging criteria

| Judged on | How Dhwani handles it |
|---|---|
| IDs/numbers under noise (wrong policy/vehicle number costs double) | Prisma v3.0 code-mix STT with insurance **keyword biasing** + topic context; deterministic normalisation of spoken IDs (English + Hindi number words, Devanagari digits, "double three"); Indian plate format validation (incl. BH series); every ID is **read back character-by-character** and must be explicitly confirmed before submit |
| Structured claim + read-back + voice corrections | Claim state machine (client-held, serverless-safe); deterministic-first extraction for IDs/dates/yes-no/injury, Evon v3.5 only for free-text (location/damage/third-party) with few-shot examples + conversation history; corrections ("nahi, MX nahi, MK") replace the value and force re-confirmation; full read-back via Timbre TTS before submission |
| Real-caller replies | Exhaustive intent taxonomy before extraction — don't-know/skip with revisit, partial spelling, help/why/repeat/slower, language switch, privacy, anger, amount/approval/fault (never promised), human request, cancel/start-over/go-back, uninsured/expired/borrowed/duplicate, vague answers, silence/gibberish with varied re-asks. See `docs/user-reply-taxonomy.md` |
| Injury comes first | Deterministic injury detection on the raw transcript (English/Hindi/Hinglish/Devanagari) runs **before** LLM extraction — if anyone may be hurt, the claim pauses and the caller is told to call **112** first; resumes only on an explicit "continue" |
| No promises | Agent never confirms approval, amount, or fault — submission response says so explicitly |
| Live testing in any supported language | Language selector + `indic-auto` auto-detect; Prisma/Timbre cover Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Punjabi, Tamil, Telugu |

## Architecture

```
Phone browser (push-to-talk, MediaRecorder)
   │  audio upload                    ▲ TTS audio (WAV)
   ▼                                  │
FastAPI backend ──► Gnani Prisma v3.0 STT (prisma-v3.0, codemix, keywords)
   │                Gnani Evon v3.5 LLM  (evon-v3.5, JSON field extraction)
   │                Gnani Timbre v3.0 TTS (timbre-v3.0, read-back voice)
   ▼
Claim state machine + deterministic ID normalisation/validation (app/claim.py)
```

- `app/main.py` — FastAPI endpoints: `/api/session`, `/api/turn/audio`,
  `/api/turn/text` (typed fallback), `/api/tts`, `/api/health`.
- `app/gnani.py` — Gnani integration, verified against `gnani-vachana`
  SDK 0.12.0: STT `transcribe_bytes(model="prisma-v3.0", format="codemix")`,
  LLM `POST https://api.vachana.ai/v1/chat/completions` (model `evon-v3.5`,
  `X-API-Key-ID` header), TTS `synthesize(model="timbre-v3.0")`.
  The API key is used **server-side only** and never reaches the browser.
- `app/claim.py` — state machine, spoken-ID normalisation, plate/policy
  validation, injury detection, read-back spelling. Pure Python, unit-tested.
- `static/index.html` — mobile-first 7-screen Stitch UI: welcome, language
  selector, emergency safety check (112), push-to-talk voice claim,
  claim details & follow-up, read-back & correction, and submission receipt.

**Demo mode:** with no `GNANI_API_KEY` on the server, the app still runs —
a banner labels it clearly, voice is disabled, and the typed input drives
the exact same state machine (regex extraction fallback) so judges can test
the full flow, corrections, injury pause, and read-back without a key.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then put your key from https://app.gnani.ai/voice
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` (mic access needs HTTPS or localhost — use a
tunnel such as `ngrok http 8000` for phone testing).

## Tests

```bash
python -m pytest tests/ -q
```

Covers spoken plate/policy normalisation (English/Hindi/Malayalam/Tamil
number words, O/0–I/1 plate repair), BH-series plates, injury/emergency
pause + resume, corrections, acknowledgements, the full user-reply
taxonomy (don't-know/skip/revisit, partial IDs, help/why/repeat, cancel/
go-back, uninsured/expired/borrowed, vague answers, sensitive-data
redaction), and the full flow to read-back.

## Try this script (synthetic data)

1. "Signal pe peeche se car ne maara, bike ka mudguard toot gaya, around 9:40. Koi hurt nahi hai."
2. Answer the follow-ups: policy number, vehicle number
   ("K A zero five M X four three two one"), location, third party.
3. Confirm each ID when read back — or correct one: "nahi, MX nahi, MK".
4. Say "submit" after the full read-back.

## Adaption track — synthetic dataset & evaluation

Dhwani's runtime AI is **Gnani-only** (Prisma STT, Evon LLM, Timbre TTS),
per the Gnani PS2 rules. Adaption is used **offline**, where it genuinely
helps: building and optimising the dataset of messy roadside claim utterances
that our deterministic extraction layer (IDs, dates, yes/no, intents — the
fields where a wrong value costs double) is measured against.

- `data/generate_dataset.py` — reproducible generator (seeded, synthetic
  only: invented policy/vehicle numbers, no real registrations or personal
  details).
- `data/claim_utterances.jsonl` / `.csv` — **1,074 utterances** in English,
  Hindi, Hinglish and romanised Malayalam: written/spoken policy and vehicle
  numbers, both IDs in one utterance, spoken dates/times (including STT
  artefacts like "ten thirty aam"), injury/third-party yes-no, damage +
  location, full Hinglish narratives, corrections, and edge replies
  (don't-know, skip, repeat, why, cancel, start-over). Each row carries the
  expected fields JSON and the pending question context. Upload-ready for
  Adaption dataset optimisation.
- `eval/evaluate.py` — runs deterministic extraction
  (`app.claim.regex_extract` + intent detection) against the dataset and
  reports field accuracy overall, by field and by language.

Measured results (`python3 eval/evaluate.py`):

- Baseline before dataset-driven fixes: **80.5%** field accuracy
  (policy numbers only 37.4% — spoken IDs truncated, policy segment
  overrunning into the vehicle number).
- After fixing the failure patterns the dataset exposed (policy-segment
  trimming, spoken letter aliases, pending-field ID choice, injury phrases,
  plate spacing variants, Malayalam don't-know): **100%** on the 1,274
  field checks in this synthetic set, with the existing 49-test suite green.

Honest caveat: the dataset is template-generated, so 100% is regression
coverage of known utterance shapes, not a real-world accuracy claim. Its
value is catching parser regressions across languages and formats before
judges do; Adaption optimisation is the path to widening coverage beyond
these templates.

### Adaption run result (13 Dec 2026)

The 1,074-row dataset was uploaded to Adaption ("Dhwani claim
utterances"). Adaption diagnosed it **6/10, "Poor quality"** — valid JSON
and a clear task, but sparse completions and repeated prompt patterns.
The adaptation cost **11 credits** on the Free plan and finished
successfully: Adaption's Measure tab reports quality **6.0 → 6.4
(+6.7%)**, and deduplication cut the set to **679 rows**.

The free-plan public export is saved at
`data/adapted/Dhwani_claim_utterances_adapted.csv` and evaluated by
`eval/evaluate_adapted.py` (results: `data/adapted/evaluation.json`).
Honest finding: the `enhanced_completion` column is verbose assistant
prose (median 125 words; **0/679 rows parse as JSON**), and expected
field values survive in it in 615/824 checks (74.6%). That optimises for
a chatty answer, not the terse JSON extraction Dhwani needs, so the
original `expected_json` stays the ground truth for `eval/evaluate.py`.
The useful outputs of the run are the deduplication and the diagnosis.
Full details: `docs/adaption-dataset.md`.
