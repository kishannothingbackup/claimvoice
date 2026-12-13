# ClaimVoice user-reply taxonomy

Every way a real caller derails a form-filling flow, and what ClaimVoice
does. Intent is detected **before** extraction (`detect_intent` /
`handle_intent` in `app/claim.py`); IDs, dates, yes/no and injury are
deterministic; Gnani Evon only fills free-text (location, damage,
third-party detail). The agent never promises approval, amount or fault.

| User reply | Example | Handling |
|---|---|---|
| Don't know / remember | "i dont remember", "yaad nahi", "ariyilla" | Empathy + where to find it (policy doc/email/app; RC/plate for vehicle); field marked **skipped**, flow continues, revisited before submit; submit blocked until filled |
| Skip / later | "skip", "baad mein" | Skipped + revisit, same as above (safety question cannot be skipped) |
| Partial / spelled slowly | "m", then "X456789" | Fragment acknowledged ("Got M so far… continue spelling"), combined into MX456789 |
| Wrong / correction | "that's wrong", "nahi, MX nahi, MK" | Last field reopened, or corrected value replaces + forces re-confirmation |
| Repeat / say again | "repeat", "phir se bolo" | Re-asks, simpler wording in slow mode |
| Slower | "slow down", "dheere bolo" | Slow mode: short simple prompts with examples |
| Language switch / code-mix | "speak in Malayalam" | Acknowledged in that language, selector hint; STT code-mix handles mixed speech |
| Help | "help", "what do I say" | Explains flow, skip option, typing option, then re-asks |
| Why do you need this | "why do you need it" | Per-field reason, then re-asks |
| Privacy concern | "is this safe?" | Only claim details; never OTP/password/PIN/bank; synthetic demo data |
| Sensitive data spoken | "my otp is 123456" | Warned, digits redacted from transcript/history, never stored |
| Angry / frustrated | "this is useless" | De-escalation, one step at a time, skip/type options; answer in same breath still extracted |
| Jokes / smalltalk / greetings | "tell a joke", "namaste" | Brief light reply, redirect to claim |
| Identity | "who are you", "are you a robot" | Honest automated-assistant answer |
| Ambiguous yes/no | "maybe", "I think so" | Hurt: check + 112. Third party: noted "not sure". Else simple re-ask + skip offer |
| Confusion | "what?", "huh", "I'm confused" | Simple rephrasing with example |
| Silence / empty | (no audio) | "Didn't hear anything", mic hint, then typing hint; never identical twice |
| Gibberish / not caught | "blah blah" ×3 | Varied re-asks: example format → where to find + skip offer → type/skip escape |
| Multiple answers at once | "policy…, vehicle…, bumper…" | All fields extracted in one turn, acknowledgement lists each |
| Out-of-order answers | vehicle/date before hurt answer | Captured anyway; pending question re-asked. Plate-shaped ID is always vehicle, never policy |
| Amount / approval / fault | "how much will I get?" | **No promise**: insurer decides after inspection; recording continues |
| Asking for human | "talk to a human" | Honest no-transfer, human-follow-up noted in claim context, details still recorded |
| Emergency / injury mid-flow | "car is on fire", "passenger bleeding" | Claim pauses, call 112 first, resumes only on "continue/safe" |
| Third-party details | "yes, other vehicle KL 39 CD 5678" | Stored as third-party detail; own vehicle number never overwritten |
| Relative dates | "last night", "few hours ago", "today" | Deterministic capture; date-only asks for the time |
| Vague location | "near my house" | Asks once for landmark; "continue" accepts as-is |
| Vague damage | "full damage" | Asks once which parts; "continue" notes general damage |
| Policy in document/photo | "I have a photo of it" | Can't read photos; read it out or type; where-to-find hint |
| Vehicle not mine / borrowed | "not my car, KL 07 AB 1234" | Noted; claim under vehicle's policy; plate still captured |
| Expired policy | "policy expired, MX456789" | Noted, insurer verifies period, no outcome promise; number captured |
| No policy / uninsured | "no policy" | Honest: claim usually cannot be filed; details still recorded; not mistaken for "no one hurt" |
| Duplicate claim | "already filed" | Warns against second submission, first reference stands |
| Cancel | "cancel" | Claim cancelled, nothing submitted; later answers get cancelled notice |
| Start over | "start over", "shuru se" | State reset, fresh greeting |
| Go back | "go back" | Last answered field cleared and re-asked |
| Confirm wrong | "that's wrong" at read-back | Correct ID asked character-by-character, re-confirmation forced |
| Hindi/Malayalam/Tamil numbers | "em ex onnu randu moonnu", Devanagari/Malayalam/Tamil digits | Deterministic spoken-ID normalisation |
| O/0, I/1 confusion | "KAO5MX432I" | Position-aware plate repair → KA 05 MX 4321, still read back for confirmation |

State carried client-side (serverless-safe): fields, skipped fields,
partial ID, miss streak, conversation history, context flags
(borrowed/expired/uninsured/duplicate/human-requested), preferred
language, slow mode, cancelled, field history, provisional vague answers.
