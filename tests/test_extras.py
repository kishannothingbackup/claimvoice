import io
import re
import struct
import sys
import threading
import wave
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import extras
from app.extras import (
    TTSCache, add_claim, detect_language, generate_claim_pdf,
    generate_noise_wav, get_claim, list_claims, noisy_transcript_variants,
    reset_store, tts_cache_clear, tts_cache_get, tts_cache_put,
    tts_cache_stats, update_status,
)

REF_RE = re.compile(r"^CV-\d{4}-\d{4}$")


@pytest.fixture(autouse=True)
def fresh_state():
    reset_store()
    tts_cache_clear()
    yield
    reset_store()
    tts_cache_clear()


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(extras.router)
    return TestClient(app)


# ---------------------------------------------------------------- PDF ----

def test_pdf_is_valid_minimal_pdf_with_reference_and_fields():
    pdf, ref = generate_claim_pdf({
        "policy_number": "DEMO123456",
        "vehicle_number": "KL 07 AB 1234",
        "location": "Near Kaloor signal, Kochi",
        "damaged_parts": ["front bumper", "headlight"],
        "anyone_hurt": False,
    })
    assert REF_RE.match(ref)
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"xref" in pdf and b"/Type /Catalog" in pdf
    assert ref.encode() in pdf
    assert b"DEMO123456" in pdf
    assert b"KL 07 AB 1234" in pdf
    assert b"front bumper, headlight" in pdf
    assert b"Anyone hurt: No" in pdf


def test_pdf_keeps_supplied_reference_and_escapes_special_chars():
    pdf, ref = generate_claim_pdf({
        "reference": "CV-2026-0042",
        "location": "Kochi (near) the \\ signal",
        "synthetic": True,
    })
    assert ref == "CV-2026-0042"
    assert rb"Kochi \(near\) the \\ signal" in pdf
    assert b"SYNTHETIC DEMO CLAIM" in pdf


def test_pdf_paginates_long_claims_and_rejects_bad_input():
    long_claim = {key: "word " * 100 for key in (
        "policy_number", "vehicle_number", "incident_datetime",
        "location", "third_party", "third_party_vehicle_registration",
        "anyone_hurt")}
    long_claim["damaged_parts"] = ["word " * 20] * 20
    pdf, _ = generate_claim_pdf(long_claim)
    assert pdf.count(b"/Type /Page /Parent") >= 2
    with pytest.raises(ValueError):
        generate_claim_pdf({"reference": "not-a-reference"})
    with pytest.raises(ValueError):
        generate_claim_pdf({"location": "x" * 501})
    with pytest.raises(ValueError):
        generate_claim_pdf("not a dict")


# ------------------------------------------------------- insurer store ----

def test_store_seeds_labelled_synthetic_claims():
    claims = list_claims()
    assert len(claims) == 3
    assert all(c["synthetic"] is True for c in claims)
    assert all(c["label"] == "Synthetic demo claim" for c in claims)
    assert all(REF_RE.match(c["reference"]) for c in claims)


def test_add_claim_assigns_reference_and_submitted_status():
    stored = add_claim({"policy_number": "POL123456",
                        "vehicle_number": "KL 07 AB 1234"})
    assert REF_RE.match(stored["reference"])
    assert stored["status"] == "Submitted"
    assert stored["synthetic"] is False
    assert get_claim(stored["reference"])["fields"]["policy_number"] == "POL123456"
    assert len(list_claims()) == 4


def test_add_claim_accepts_nested_fields_and_rejects_duplicates():
    stored = add_claim({"reference": "CV-2026-0100",
                        "fields": {"location": "Kochi"}})
    assert stored["fields"]["location"] == "Kochi"
    with pytest.raises(ValueError):
        add_claim({"reference": "CV-2026-0100"})
    with pytest.raises(ValueError):
        add_claim({"status": "Whatever"})
    with pytest.raises(ValueError):
        add_claim({"fields": {"location": {"nested": "no"}}})


def test_update_status_and_list_filter_and_missing_claim():
    ref = list_claims()[0]["reference"]
    updated = update_status(ref, "Surveyor Assigned")
    assert updated["status"] == "Surveyor Assigned"
    assert [c["reference"] for c in list_claims("Surveyor Assigned")] == [ref]
    assert get_claim("CV-2026-9999") is None
    with pytest.raises(KeyError):
        update_status("CV-2026-9999", "Approved")
    with pytest.raises(ValueError):
        update_status(ref, "Done-ish")
    with pytest.raises(ValueError):
        list_claims("Done-ish")


def test_store_returns_copies_not_live_objects():
    claim = list_claims()[0]
    claim["status"] = "Hacked"
    claim["fields"]["policy_number"] = "Hacked"
    fresh = get_claim(claim["reference"])
    assert fresh["status"] != "Hacked"
    assert fresh["fields"]["policy_number"] != "Hacked"


# ------------------------------------------------------------ noise demo ----

def test_noise_wav_is_parseable_deterministic_and_not_silent():
    wav_bytes = generate_noise_wav(1.0, sample_rate=16_000, seed=3)
    assert wav_bytes == generate_noise_wav(1.0, sample_rate=16_000, seed=3)
    assert wav_bytes != generate_noise_wav(1.0, sample_rate=16_000, seed=4)
    with wave.open(io.BytesIO(wav_bytes)) as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 16_000
        assert wav.getnframes() == 16_000
        frames = wav.readframes(16_000)
    samples = struct.unpack("<16000h", frames)
    assert max(abs(s) for s in samples) > 5_000  # audible, not silence
    with pytest.raises(ValueError):
        generate_noise_wav(60.0)


def test_noisy_variants_are_deterministic_and_actually_corrupt():
    text = ("My policy number is DEMO123456 and the front bumper and "
            "headlight are damaged near the signal yesterday morning")
    first = noisy_transcript_variants(text)
    assert first == noisy_transcript_variants(text)
    assert [v["level"] for v in first] == ["light", "medium", "heavy"]
    assert all(v["text"] != text for v in first)
    assert "DEMO123456" in first[0]["text"]  # IDs survive light noise
    with pytest.raises(ValueError):
        noisy_transcript_variants("   ")
    with pytest.raises(ValueError):
        noisy_transcript_variants("x" * 2001)


# ----------------------------------------------------- language detection ----

def test_detect_language_english_and_scripts():
    assert detect_language("My vehicle was hit near the signal yesterday") == "en-IN"
    assert detect_language("मेरा एक्सीडेंट हो गया है") == "hi-IN"
    assert detect_language("എനിക്ക് ഓർമ്മയില്ല") == "ml-IN"
    assert detect_language("எனக்கு தெரியல") == "ta-IN"
    assert detect_language("") == "en-IN"


def test_detect_language_romanised_hindi():
    assert detect_language(
        "mera accident ho gaya hai, gaadi ka bumper toot gaya") == "hi-IN"
    assert detect_language("mujhe policy number nahi pata") == "hi-IN"
    assert detect_language("koi chot nahi lagi, sab theek hai") == "hi-IN"


def test_detect_language_romanised_malayalam():
    assert detect_language("enikku ormayilla") == "ml-IN"
    assert detect_language("parikkilla, aarum parikk pattiyilla") == "ml-IN"
    assert detect_language("ente vandi idichu, evide aanu ennu ariyilla") == "ml-IN"
    assert detect_language("ormayilla") == "ml-IN"


def test_detect_language_romanised_tamil():
    assert detect_language("enakku theriyala, vandhu adichiduchu") == "ta-IN"


def test_detect_language_switch_sequence_per_turn():
    turns = [
        "My vehicle number is KL 07 AB 1234",
        "mera policy number mujhe nahi pata",
        "enikku ormayilla, parikkilla",
        "Okay, nobody is hurt and the front bumper is damaged",
    ]
    assert [detect_language(t) for t in turns] == [
        "en-IN", "hi-IN", "ml-IN", "en-IN"]


# -------------------------------------------------------------- TTS cache ----

def test_tts_cache_lru_eviction_and_stats():
    cache = TTSCache(maxsize=2)
    cache.put("hello", "en-IN", b"a")
    cache.put("world", "en-IN", b"b")
    assert cache.get("hello", "en-IN") == b"a"      # hello now most-recent
    cache.put("again", "en-IN", b"c")               # evicts world
    assert cache.get("world", "en-IN") is None
    assert cache.get("hello", "hi-IN") is None      # language is part of key
    stats = cache.stats()
    assert stats["size"] == 2 and stats["evictions"] == 1
    assert stats["hits"] == 1 and stats["misses"] == 2


def test_tts_cache_get_or_create_calls_factory_once():
    cache = TTSCache(maxsize=4)
    calls = []
    factory = lambda: calls.append(1) or b"audio"  # noqa: E731
    assert cache.get_or_create("namaste", "hi-IN", factory) == b"audio"
    assert cache.get_or_create("namaste", "hi-IN", factory) == b"audio"
    assert len(calls) == 1
    with pytest.raises(ValueError):
        cache.put("", "en-IN", b"x")
    with pytest.raises(ValueError):
        cache.put("x", "en-IN", b"")


def test_tts_cache_module_wrappers_and_thread_safety():
    tts_cache_put("hello", "en-IN", b"a")
    assert tts_cache_get("hello", "en-IN") == b"a"
    assert tts_cache_stats()["hits"] == 1

    cache = TTSCache(maxsize=16)

    def worker(n):
        for i in range(50):
            cache.put(f"text {n}-{i}", "en-IN", b"x")
            cache.get(f"text {n}-{i}", "en-IN")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(cache) <= 16
    assert cache.stats()["hits"] + cache.stats()["misses"] == 400


# -------------------------------------------------------------- endpoints ----

def test_insurer_endpoints_round_trip(client):
    listed = client.get("/api/insurer/claims")
    assert listed.status_code == 200
    assert listed.json()["count"] == 3

    created = client.post("/api/insurer/claims", json={
        "policy_number": "POL123456", "vehicle_number": "KL 07 AB 1234",
        "location": "Kochi"})
    assert created.status_code == 201
    ref = created.json()["reference"]
    assert REF_RE.match(ref)
    assert created.json()["status"] == "Submitted"

    patched = client.patch(f"/api/insurer/claims/{ref}/status",
                           json={"status": "Under Review"})
    assert patched.status_code == 200
    assert patched.json()["status"] == "Under Review"
    assert client.get(f"/api/insurer/claims/{ref}").json()["status"] == "Under Review"
    assert client.get("/api/insurer/claims",
                      params={"status": "Under Review"}).json()["count"] >= 1


def test_insurer_endpoints_validation(client):
    assert client.patch("/api/insurer/claims/CV-2026-9999/status",
                        json={"status": "Approved"}).status_code == 404
    ref = list_claims()[0]["reference"]
    assert client.patch(f"/api/insurer/claims/{ref}/status",
                        json={"status": "Nope"}).status_code == 422
    assert client.post("/api/insurer/claims",
                       json={"reference": ref}).status_code == 409
    assert client.post("/api/insurer/claims",
                       json={"location": "x" * 501}).status_code == 422
    assert client.get("/api/insurer/claims/CV-2026-9999").status_code == 404


def test_pdf_endpoint_download(client):
    resp = client.post("/api/claim/pdf", json={
        "policy_number": "DEMO123456", "vehicle_number": "KL 07 AB 1234"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert "attachment" in resp.headers["content-disposition"]
    assert ".pdf" in resp.headers["content-disposition"]
    assert resp.content.startswith(b"%PDF-")


def test_demo_endpoints(client):
    noise = client.get("/api/demo/noise.wav", params={"duration": 1})
    assert noise.status_code == 200
    assert noise.headers["content-type"].startswith("audio/wav")
    assert noise.content[:4] == b"RIFF"
    assert client.get("/api/demo/noise.wav",
                      params={"duration": 99}).status_code == 422

    noisy = client.post("/api/demo/noisy", json={
        "text": "my vehicle number is KL 07 AB 1234 near Kaloor signal"})
    assert noisy.status_code == 200
    body = noisy.json()
    assert body["language"] == "en-IN"
    assert len(body["variants"]) == 3
    assert "vehicle_number" in body["extraction"]
    assert all("extraction" in v for v in body["variants"])
    assert client.post("/api/demo/noisy",
                       json={"text": "x" * 2001}).status_code == 422

    lang = client.post("/api/demo/language",
                       json={"text": "enikku ormayilla"})
    assert lang.json()["language"] == "ml-IN"

    bench = client.get("/api/demo/benchmark")
    assert bench.status_code == 200
    assert bench.json()["status"] == "measured"


# ------------------------------------------------- duplicates + status ----

def _dup_claim(plate="KL 07 AB 1234", date="2026-12-12", **extra):
    claim = {
        "accident_date": date,
        "fields": {
            "policy_number": "DEMO123456",
            "vehicle_number": plate,
            "incident_datetime": "today 9:40 pm",
            "location": "Near Kaloor signal, Kochi",
        },
    }
    claim.update(extra)
    return claim


def test_duplicate_flag_same_plate_and_date_despite_spacing_and_case():
    # Seed CV-YYYY-0001 is KL 07 AB 1234 on 2026-12-12.
    stored = add_claim(_dup_claim(plate="kl07ab1234"))
    assert stored["possible_duplicate"] is True
    # Seeds 0001 and 0003 already share this plate + date (flag demo).
    assert list_claims()[0]["reference"] in stored["duplicate_of"]
    assert len(stored["duplicate_of"]) == 2
    seed = get_claim(list_claims()[0]["reference"])
    assert seed["possible_duplicate"] is True
    assert stored["reference"] in seed["duplicate_of"]
    other = [c for c in list_claims() if c["reference"] not in
             (stored["reference"], seed["reference"])]
    # Only seed 0003 (the planted duplicate) is flagged among the rest.
    assert [c["possible_duplicate"] for c in other].count(True) == 1


def test_no_duplicate_flag_for_different_date_or_plate():
    assert add_claim(_dup_claim(date="2026-12-10"))["possible_duplicate"] is False
    assert add_claim(_dup_claim(plate="KL 07 AB 9999"))["possible_duplicate"] is False


def test_no_duplicate_flag_when_plate_or_date_missing():
    no_plate = _dup_claim()
    del no_plate["fields"]["vehicle_number"]
    assert add_claim(no_plate)["possible_duplicate"] is False
    no_date = _dup_claim()
    del no_date["accident_date"]
    no_date["fields"]["incident_datetime"] = "last night"
    assert add_claim(no_date)["possible_duplicate"] is False


def test_status_lookup_by_user_and_insurer_reference(client):
    stored = add_claim(_dup_claim(plate="KL 39 ZZ 1111", date="2026-12-13",
                                  user_reference="CLM-12345678"))
    by_user = client.get("/api/claim/status/CLM-12345678")
    assert by_user.status_code == 200
    assert by_user.json()["status"] == "Submitted"
    assert by_user.json()["insurer_reference"] == stored["reference"]

    update_status(stored["reference"], "Under Review")
    by_insurer = client.get(f"/api/claim/status/{stored['reference'].lower()}")
    assert by_insurer.status_code == 200
    assert by_insurer.json()["status"] == "Under Review"
    assert by_insurer.json()["reference"] == "CLM-12345678"


def test_status_lookup_unknown_reference_is_graceful_404(client):
    resp = client.get("/api/claim/status/CLM-99999999")
    assert resp.status_code == 404
    assert "could not find" in resp.json()["detail"]


def test_review_flags_policy_future_and_invalid_dates():
    a = add_claim({"policy_number": "POL777", "vehicle_number": "KL 01 AA 0001",
                   "incident_datetime": "2026-12-01 10:00 IST"})
    b = add_claim({"policy_number": "pol-777", "vehicle_number": "KL 02 BB 0002",
                   "incident_datetime": "2999-01-01 10:00 IST"})
    codes_a = {f["code"] for f in get_claim(a["reference"])["review_flags"]}
    codes_b = {f["code"] for f in get_claim(b["reference"])["review_flags"]}
    assert "same_policy_number_multiple_claims" in codes_a
    assert "future_incident_date" in codes_b
    bad = add_claim({"incident_datetime": "2026-02-30 10:00 IST"})
    assert "invalid_incident_date" in {
        f["code"] for f in get_claim(bad["reference"])["review_flags"]}
    # Neutral wording: flags ask for review, never accuse.
    for claim in list_claims():
        for flag in claim["review_flags"]:
            assert "fraud" not in flag["reason"].lower()


def test_status_timeline_and_analytics(client):
    ref = list_claims()[1]["reference"]  # seed 0002, Submitted
    update_status(ref, "Under Review")
    data = client.get(f"/api/claim/status/{ref}").json()
    stages = [(t["stage"], t["state"]) for t in data["timeline"]]
    assert stages == [("Submitted", "done"), ("Under Review", "current"),
                      ("Surveyor Assigned", "upcoming"), ("Settled", "upcoming")]
    analytics = client.get("/api/insurer/analytics").json()
    assert analytics["total_claims"] == 3
    assert analytics["synthetic_claims"] == 3
    assert analytics["injury_claims"] == 1
    assert analytics["flagged_for_review"] >= 2
    assert analytics["languages"]["hi-IN"] == 1
    assert 0 < analytics["avg_completion_pct"] <= 100


def test_status_lookup_normalises_reference_variants(client):
    from app.extras import add_claim
    add_claim({"reference": None, "user_reference": "CLM-89400949",
               "status": "Submitted"})
    for variant in ("CLM-89400949", "clm-89400949", "clm89400949",
                    "CLM 89400949", "89400949"):
        resp = client.get(f"/api/claim/status/{variant}")
        assert resp.status_code == 200, variant
        assert resp.json()["reference"] == "CLM-89400949"
    for variant in ("CV-2026-0002", "cv20260002", "cv-2026-0002"):
        resp = client.get(f"/api/claim/status/{variant}")
        assert resp.status_code == 200, variant
