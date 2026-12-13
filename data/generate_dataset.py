"""Generate synthetic ClaimVoice utterance dataset (Adaption track).

All data is synthetic: invented policy/vehicle numbers, places and people.
No real registration numbers or personal details (Gnani PS2 guardrail).
Deterministic seed so the dataset is reproducible.
Usage: python3 data/generate_dataset.py
Writes data/claim_utterances.jsonl and data/claim_utterances.csv
"""
import csv, json, random
from pathlib import Path

rng = random.Random(20261213)
OUT = Path(__file__).parent
rows = []

def add(utterance, language, expected, pending_field=None, category=""):
    rows.append({"utterance": utterance, "language": language,
                 "expected": expected, "pending_field": pending_field,
                 "category": category})

EN_DIGITS = ["zero","one","two","three","four","five","six","seven","eight","nine"]
HI_DIGITS = ["shunya","ek","do","teen","chaar","paanch","chhe","saat","aath","nau"]
ML_DIGITS = ["poojyam","onnu","randu","moonnu","naalu","anju","aaru","ezhu","ettu","onpathu"]
LETTER_WORDS = {"A":"ay","B":"bee","C":"see","D":"dee","E":"ee","F":"ef","G":"jee",
                "H":"aitch","K":"kay","L":"el","M":"em","N":"en","P":"pee","R":"aar",
                "S":"es","T":"tee","V":"vee","X":"ex","Y":"why","Z":"zee"}
STATES = ["KL","KA","TN","MH","DL","TS","AP","WB","GJ","RJ","UP","MP"]
PLACES = ["Kaloor signal","MG Road","Andheri toll","Silk Board junction",
          "Edappally bridge","Hitech City road","Anna Nagar signal",
          "Salt Lake junction","Baner road","Aluva bridge"]
PARTS = [("bumper","front bumper"),("headlight","headlight"),("mudguard","mudguard"),
         ("mirror","side mirror"),("door","door"),("bonnet","bonnet"),
         ("windshield","windshield"),("tyre","tyre"),("tail light","tail light")]

def policy_id():
    return rng.choice(["MX","MK","PL","IN","AX","QR"]) + "".join(
        rng.choice("0123456789") for _ in range(rng.choice([6,7,8])))

def plate():
    return (rng.choice(STATES) + f"{rng.randint(1,99):02d}"
            + "".join(rng.choice("ABCDEFGHJKLMNPRSTUVXYZ") for _ in range(rng.choice([1,2])))
            + f"{rng.randint(100,9999)}")

def spoken_id(value, digits):
    out = []
    for ch in value:
        out.append(digits[int(ch)] if ch.isdigit() else LETTER_WORDS.get(ch, ch.lower()))
    return " ".join(out)

# --- policy number: written, labelled, spoken EN/HI/ML ---
for i in range(160):
    p = policy_id(); kind = i % 5
    if kind == 0: add(p, "en", {"policy_number": p}, "policy_number", "policy_bare")
    elif kind == 1: add(f"my policy number is {p}", "en", {"policy_number": p}, "policy_number", "policy_labelled")
    elif kind == 2: add(f"policy number {spoken_id(p, EN_DIGITS)}", "en", {"policy_number": p}, "policy_number", "policy_spoken_en")
    elif kind == 3: add(f"mera policy number hai {spoken_id(p, HI_DIGITS)}", "hi", {"policy_number": p}, "policy_number", "policy_spoken_hi")
    else: add(f"ente policy number {spoken_id(p, ML_DIGITS)}", "ml", {"policy_number": p}, "policy_number", "policy_spoken_ml")

# --- vehicle number ---
for i in range(160):
    v = plate(); spaced = f"{v[:2]} {v[2:4]} {v[4:-4]} {v[-4:]}"; kind = i % 5
    if kind == 0: add(spaced, "en", {"vehicle_number": v}, "vehicle_number", "vehicle_written")
    elif kind == 1: add(f"vehicle number is {spaced}", "en", {"vehicle_number": v}, "vehicle_number", "vehicle_labelled")
    elif kind == 2: add(f"registration number {spoken_id(v, EN_DIGITS)}", "en", {"vehicle_number": v}, "vehicle_number", "vehicle_spoken_en")
    elif kind == 3: add(f"gaadi ka number hai {spaced}", "hi", {"vehicle_number": v}, "vehicle_number", "vehicle_hi")
    else: add(f"vandi number {spaced}", "ml", {"vehicle_number": v}, "vehicle_number", "vehicle_ml")

# --- both IDs in one utterance ---
for i in range(80):
    p, v = policy_id(), plate()
    spaced = f"{v[:2]} {v[2:4]} {v[4:-4]} {v[-4:]}"
    tmpl = rng.choice([
        "policy {p}, vehicle {v}", "my policy is {p} and vehicle number {v}",
        "policy number {p}, gaadi number {v}"])
    add(tmpl.format(p=p, v=spaced), "hinglish" if "gaadi" in tmpl else "en",
        {"policy_number": p, "vehicle_number": v}, None, "both_ids")

# --- datetime ---
HOURS = [(9,"nine"),(10,"ten"),(11,"eleven"),(8,"eight"),(7,"seven"),(6,"six")]
MINS = [(0,""),(15,"fifteen"),(30,"thirty"),(45,"forty five")]
for i in range(140):
    h, hw = rng.choice(HOURS); m, mw = rng.choice(MINS); kind = i % 6
    t = f"{h}:{m:02d}"
    if kind == 0:
        add(f"today around {hw} {mw} aam".strip(), "en",
            {"incident_datetime": f"today around {t} am"}, "incident_datetime", "datetime_spoken")
    elif kind == 1:
        add(f"yesterday at {t} pm", "en",
            {"incident_datetime": f"yesterday {t} pm"}, "incident_datetime", "datetime_written")
    elif kind == 2:
        add(f"around {t}", "en", {"incident_datetime": f"around {t}"},
            "incident_datetime", "datetime_bare")
    elif kind == 3:
        add("kal raat gyarah baje", "hi", {"incident_datetime": "kal raat 11:00 pm"},
            "incident_datetime", "datetime_hi")
    elif kind == 4:
        add("saade das baje", "hi", {"incident_datetime": "10:30"},
            "incident_datetime", "datetime_hi_half")
    else:
        add(f"this morning at {hw} {mw}".strip(), "en",
            {"incident_datetime": f"this morning {t} am"}, "incident_datetime", "datetime_morning")

# --- injury yes/no ---
for txt, lang, val in [
    ("no one is hurt","en",False),("nobody was hurt","en",False),
    ("everyone is fine","en",False),("koi nahi ghayal hua","hi",False),
    ("sab theek hai","hi",False),("aarkkum parikkilla","ml",False),
    ("no","en",False),("nahi","hi",False),
    ("yes my friend is hurt","en",True),("haan chot lagi hai","hi",True),
    ("yes","en",True)] * 10:
    add(txt, lang, {"anyone_hurt": val}, "anyone_hurt", "injury")

# --- third party ---
for txt, lang, val in [
    ("no other vehicle was involved","en","No"),("single vehicle, hit a divider","en","No"),
    ("koi aur nahi tha","hi","No"),("no","en","No"),
    ("another car hit us from behind","en","Yes"),
    ("third party was involved","en","Yes"),("yes","en","Yes")] * 12:
    add(txt, lang, {"third_party": val}, "third_party", "third_party")

# --- damage + location ---
for i in range(120):
    (key, phrase), place = rng.choice(PARTS), rng.choice(PLACES)
    kind = i % 3
    if kind == 0:
        add(f"{phrase} damaged near {place}", "en",
            {"damaged_parts": [key], "location": place}, None, "damage_location")
    elif kind == 1:
        add(f"signal pe car ne maara, {phrase} toot gaya", "hinglish",
            {"damaged_parts": [key]}, None, "damage_hinglish")
    else:
        add(f"the {phrase} is broken", "en", {"damaged_parts": [key]},
            "damaged_parts", "damage_only")

# --- full narrative (PS2 example style) ---
for i in range(80):
    (key, phrase), place = rng.choice(PARTS), rng.choice(PLACES)
    h, hw = rng.choice(HOURS)
    add(f"signal pe peeche se car ne maara, {phrase} toot gaya, around {h}:40",
        "hinglish", {"damaged_parts": [key], "incident_datetime": f"around {h}:40"},
        None, "narrative_hinglish")

# --- edge replies / intents ---
for txt, lang, intent, pending in [
    ("i dont remember","en","dont_know","policy_number"),
    ("mujhe yaad nahi","hi","dont_know","policy_number"),
    ("enikku ormayilla","ml","dont_know","vehicle_number"),
    ("skip for now","en","skip","policy_number"),
    ("baad mein bataunga","hi","skip","incident_datetime"),
    ("please repeat that","en","repeat",None),
    ("why do you need this","en","why","policy_number"),
    ("help me","en","help",None),
    ("cancel this claim","en","cancel",None),
    ("start over","en","start_over",None)] * 8:
    add(txt, lang, {"intent": intent}, pending, "edge_intent")

# --- corrections ---
for i in range(60):
    p, v = policy_id(), plate()
    spaced = f"{v[:2]} {v[2:4]} {v[4:-4]} {v[-4:]}"
    if i % 2:
        add(f"nahi, policy number {p} hai", "hinglish",
            {"policy_number": p}, "policy_number", "correction_policy")
    else:
        add(f"wrong, vehicle number is {spaced}", "en",
            {"vehicle_number": v}, "vehicle_number", "correction_vehicle")

rng.shuffle(rows)
with open(OUT / "claim_utterances.jsonl", "w") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(OUT / "claim_utterances.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["utterance", "language", "pending_field", "category", "expected_json"])
    for r in rows:
        w.writerow([r["utterance"], r["language"], r["pending_field"] or "",
                    r["category"], json.dumps(r["expected"], ensure_ascii=False)])
print(f"{len(rows)} rows")
