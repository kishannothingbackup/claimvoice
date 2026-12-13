# Dhwani demo script — 60–90 seconds

Live: https://claimvoice-backup20.vercel.app ·
Insurer / noise / benchmark demo: https://claimvoice-backup20.vercel.app/demo

One take, phone-sized window, synthetic data only. Total ≈ 80 seconds of
screen time. A full voice turn can take ~14–18 s of Gnani latency, so if
this is a recorded video, cut the waiting — never fake a faster response.
If the mic fails live, switch to the typed input without apologising:
it drives the exact same state machine.

## Pre-flight (2 minutes before)

- [ ] Open the live site and `/demo` once; confirm both load and the
      insurer list shows the two seeded synthetic claims.
- [ ] Mic permission granted, quiet-ish room, phone on silent.
- [ ] Fresh claim started (not a half-finished one from rehearsal).
- [ ] Say the synthetic IDs once out loud so they come out clean:
      policy `MX456789`, vehicle `KA 05 MX 4321`.
- [ ] Know the honest lines at the end (Adaption, ArgosX) — do not
      upgrade them on the day.

## Shot list

### 0:00–0:08 — The problem (welcome screen)

> "After a crash, nobody can type a form. Dhwani takes the whole
> motor insurance claim by voice — no typing, in the caller's language."

Tap **"Tell everything in one voice note"** — no language screen, no
question list. One line:

> "Every other claim bot interrogates you. Dhwani takes one voice note,
> like WhatsApp — and if anyone is hurt, it pauses and says call 112
> before anything else."

### 0:08–0:28 — One voice note, whole claim + reconstruction

Tap the mic and narrate everything in one breath, Hinglish welcome:

> "No one is hurt. My policy number is M X four five six seven eight
> nine. Vehicle K L zero seven A B one two three four. Signal pe peeche
> se car ne maara today at 4 pm near Kaloor signal, Kochi. Front bumper
> and headlight damaged. Other vehicle K A zero five M X four three
> two one."

Show the banner — **"One voice note → 7 of 7 details captured"** — the
filled claim card, and scroll to the **accident reconstruction**: the
top-down scene diagram (rear-end, impact marker, both vehicles labelled)
with its before → impact → after timeline. Say:

> "It only asks about what's missing — here, nothing. And the narrative
> becomes a scene diagram the surveyor can actually use. Schematic, not
> to scale, no fault claimed." 

### 0:28–0:42 — Read-back and correction (the trust shot)

Let the agent read the vehicle number back character by character.
Deliberately correct it:

> "Nahi, MX nahi, MK."

Show the value change on the card and the re-confirmation prompt. Say:

> "IDs are never trusted from the model alone. They're normalised
> deterministically, validated against the Indian plate format, read
> back character by character, and a correction forces re-confirmation.
> A wrong policy or vehicle number costs double — so this is where the
> design spends its effort."

Confirm both IDs ("correct") when read back.

### 0:42–0:52 — Submit, receipt, PDF

Say "submit" after the full read-back. Show the submission receipt with
the claim reference, then download the claim PDF and flash it open:

> "The caller gets a reference and a PDF summary. Note what it does
> not say: no approval, no amount, no fault — the insurer decides that
> after inspection, and the agent never promises otherwise."

### 0:52–1:04 — Insurer view (`/demo`)

Switch to `/demo`. Show the just-submitted claim in the insurer list
next to the seeded synthetic claims, open it, and move its status
(e.g. Submitted → Under Review):

> "Same claim, insurer side: structured fields, confirmed IDs,
> transcript-backed, ready for a surveyor — instead of a call recording
> someone has to transcribe. This demo store is in-memory and resets;
> it's a demo, not a production insurer backend."

### 1:04–1:16 — Noise demo + benchmark (still on `/demo`)

Play a second of the traffic-noise sample, then run the noisy-transcript
demo on the claim sentence and show extraction surviving the corrupted
variants. Land the measured numbers (`docs/benchmark-results.md`,
reproduce with `python3 eval/benchmark.py`):

> "Measured, not asserted: 1,074 synthetic utterances, 1,274 field
> checks, 540 ID checks. Full pipeline 100% field and ID accuracy
> clean; regex-only baseline 93.7%. Under combined simulated STT noise
> — plate spacing, Hindi number words, aam/peem, filler — 85.9%, and
> every ID failure is a missing value that triggers a re-ask, never a
> wrong ID stored. The deterministic layer runs in about half a
> millisecond; the wait you saw is speech, not parsing."

### 1:16–1:30 — Tracks, honestly (close on the claim card)

> "Three tracks, plainly. **Gnani** is the runtime: Prisma STT with
> insurance keyword biasing, Evon for free-text extraction, Timbre for
> read-back — API platform only, no Agent Builder. **Adaption** was
> used offline on our 1,074-utterance dataset: it deduplicated it to
> 679 rows and scored quality 6.0 to 6.4; its enhanced completions are
> prose, not the JSON extraction we need, so our original expected
> fields stay ground truth — the diagnosis and dedup are the useful
> outputs. **ArgosX** scored Security and Performance 100, overall 94;
> all eight findings are fixed and live, and our re-scan to confirm is
> still pending — so 94 is the number until that lands."

Final line, no new claims:

> "Dhwani: the claim is taken at the roadside, by voice, with the
> IDs proven before submit."

## Extended cut (deadline-extension features)

- Toggle **Hands-free** on the voice screen: answer two questions
  without touching the phone; silence ends each turn, tap mic to stop.
- Reload mid-claim: resume banner restores captured details.
- Submitted screen: **Share summary on WhatsApp** + nearest-help cards.
- `/demo`: analytics strip, review-flag badges with reasons, status
  lookup with progress timeline and share.

## If something breaks

- **Mic/STT stalls:** typed input, same flow, keep narrating. A typed
  turn is ~0.65 s; TTS is ~1.8–2.8 s uncached, ~0.47 s cached.
- **An ID is misheard:** do not restart — correct it by voice. That is
  the designed path and the best shot in the demo.
- **`/demo` or PDF fails:** fall back to the receipt screen and the
  benchmark numbers; do not debug live. (Endpoints behind it:
  `/api/insurer/claims`, `/api/claim/pdf`, `/api/demo/noisy`,
  `/api/demo/noise.wav`, `/api/demo/benchmark`.)
- **Asked "is 100% real?":** "It's regression coverage on a synthetic,
  template-generated set — the noisy variants at 85.9% combined are the
  honest stress number, and real roadside audio is the next test."
