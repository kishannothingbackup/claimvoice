# Prompt relay — Gokul → Sydney

Gokul's Antigravity quota is exhausted, so this file is the relay. Gokul writes
prompts here, Kishan tells Sydney (on call/chat) to check this file, Sydney
executes them, and the result is recorded back here. No need to wait for quota.

## How it works

1. **Gokul:** add your prompt under **Queue** below. Use the template. Commit
   and push to `main` (pull first). One prompt per entry; number them in order.
2. **Kishan:** tell Sydney "check PROMPTS.md" (call or chat). That's the trigger —
   Sydney does not poll this file.
3. **Sydney:** pull latest `main` first, execute queued prompts top to bottom,
   run tests, push to `main` (auto-deploys), then move each entry to **Done**
   with the result and commit SHA. If a prompt is unclear or risky, note the
   question under the entry instead of guessing.
4. **Gokul:** pull to see results. If something's wrong, add a follow-up prompt
   referencing the entry number.

## Rules (both sides)

- Pull/rebase before every push. Never force-push. Small commits.
- Don't edit the same files at the same time without noting it in the prompt —
  say which files/areas your prompt touches.
- Keep prompts self-contained: what to change, where, how it should behave,
  and how to verify. Screenshots/bug reports: describe what you saw vs expected.
- Secrets never go in this file (no API keys, passwords, tokens).
- Runtime AI stays Gnani-only (Prisma STT / Evon LLM / Timbre TTS) — track rule.
- Synthetic data only; never promise claim approval, amount, or fault.

## Template

```md
### Q1 — <short title> (13 Dec 2026, 18:55 IST)
Prompt: <what Sydney should do, in your own words>
Touches: <files/areas, if known>
Verify: <how to check it worked>
```

---

## Queue

_(empty — Gokul, add prompts here)_

---

## Done

_(Sydney moves completed entries here with result + commit)_
