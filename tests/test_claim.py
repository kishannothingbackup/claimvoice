import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import main, storage
from app.claim import (
    Claim,
    apply_extraction,
    detect_injury,
    is_submit_intent,
    normalize_policy_number,
    normalize_vehicle_number,
    regex_extract,
    spell_out,
    spoken_to_alnum,
)


def test_spoken_plate_english():
    plate, valid = normalize_vehicle_number("K A zero five M X four three two one")
    assert valid and plate == "KA 05 MX 4321"


def test_spoken_plate_hindi_numbers():
    plate, valid = normalize_vehicle_number("K A shunya paanch M X chaar teen do ek")
    assert valid and plate == "KA 05 MX 4321"


def test_compact_plate_and_bh_series():
    assert normalize_vehicle_number("ka05mx4321") == ("KA 05 MX 4321", True)
    assert normalize_vehicle_number("22BH1234AA") == ("22 BH 1234 AA", True)


def test_invalid_and_ambiguous_ids_rejected_not_invented():
    plate, valid = normalize_vehicle_number("hello world")
    assert not valid
    assert normalize_vehicle_number("KA 05 ?X 4321") == (None, False)
    assert normalize_policy_number("POL 12?45") == (None, False)
    assert normalize_policy_number("abc")[1] is False

    c = Claim()
    notes = apply_extraction(c, {"vehicle_number": "KA 05 ?? 4321"}, "vehicle KA 05 something 4321")
    assert c.fields["vehicle_number"] is None
    assert "vehicle_number_clarification_needed" in notes
    assert "repeat" in c.next_prompt().lower()


def test_policy_number_spoken_and_double_triple():
    pol, valid = normalize_policy_number("P O L one two three four five")
    assert valid and pol == "POL12345"
    assert spoken_to_alnum("double three") == "33"
    assert spoken_to_alnum("double A") == "AA"
    assert spoken_to_alnum("triple zero") == "000"
    assert spoken_to_alnum("double you") == "W"


def test_spell_out():
    assert spell_out("KA 05 MX 4321") == "K, A, 0, 5, M, X, 4, 3, 2, 1"


def test_injury_detection_and_clause_aware_negation():
    assert detect_injury("my friend is hurt and bleeding")
    assert detect_injury("usko chot lagi hai")
    # Critical safety cases: leading "No," / "Ok," must NOT suppress injury in next clause.
    assert detect_injury("No, my friend is hurt")
    assert detect_injury("Ok, driver is bleeding")
    assert detect_injury("I am not okay, my leg is hurt")
    assert detect_injury("driver theek nahi hai, chot lagi hai")
    # Safe cases
    assert not detect_injury("no one is hurt, sab theek hai")
    assert not detect_injury("koi hurt nahi hai")
    assert not detect_injury("bike ka mudguard toot gaya")


def test_injury_pauses_claim_and_resume():
    c = Claim()
    notes = apply_extraction(c, {}, "passenger ko chot lagi, khoon aa raha hai")
    assert c.paused_for_injury and "injury_detected" in notes
    assert "112" in c.next_prompt()
    apply_extraction(c, {"location": "MG Road"}, "continue, we are safe now")
    assert not c.paused_for_injury


def test_correction_replaces_only_vehicle_and_unconfirms():
    c = Claim()
    apply_extraction(
        c,
        {"vehicle_number": "KA 05 MX 4321", "location": "Indiranagar"},
        "vehicle KA 05 MX 4321 near Indiranagar",
    )
    c.confirmed_ids.add("vehicle_number")
    apply_extraction(c, {"vehicle_number": "KA 05 MK 4321"}, "nahi, MX nahi, MK")
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"
    assert c.fields["location"] == "Indiranagar"
    assert "vehicle_number" not in c.confirmed_ids


def test_missing_date_asked_separately_from_time():
    c = Claim()
    apply_extraction(
        c,
        {
            "anyone_hurt": False,
            "policy_number": "POL123456",
            "vehicle_number": "KA05MX4321",
            "accident_time": "9:40 pm",
            "location": "MG Road signal",
            "damaged_parts": ["mudguard"],
            "third_party": "car, number unknown",
        },
        "around 9:40 pm",
    )
    assert c.missing() == ["accident_date"]
    assert "date" in c.next_prompt().lower()


def test_full_flow_reaches_readback_and_submit_intent():
    c = Claim()
    apply_extraction(c, {"anyone_hurt": False}, "no one hurt")
    apply_extraction(
        c,
        {
            "policy_number": "POL123456",
            "vehicle_number": "KA05MX4321",
            "accident_date": "today",
            "accident_time": "9:40 pm",
            "location": "MG Road signal",
            "damaged_parts": ["mudguard"],
            "third_party": "car, number unknown",
        },
        "full details",
    )
    assert not c.missing()
    assert set(c.unconfirmed_ids()) == {"policy_number", "vehicle_number"}
    apply_extraction(c, {}, "correct")
    apply_extraction(c, {}, "yes correct")
    assert not c.unconfirmed_ids()
    rb = c.next_prompt()
    assert "Here is your claim" in rb
    assert "Accident date: today" in rb
    assert "Accident time: 9:40 pm" in rb
    assert is_submit_intent("Submit.")
    assert is_submit_intent("Okay submit")
    assert not is_submit_intent("Don't submit yet")


def test_regex_fallback_codemix_and_correction_and_amounts():
    out = regex_extract(
        "signal pe car ne maara, bike ka mudguard toot gaya, today around 9:40, "
        "damage around 5000 rupees, vehicle KA 05 MX 4321, policy number POL123456, koi hurt nahi"
    )
    assert out["vehicle_number"] == "KA05MX4321"
    assert out["policy_number"] == "POL123456"
    assert out["accident_date"].lower() == "today"
    assert "9:40" in out["accident_time"]
    assert "mudguard" in out["damaged_parts"]
    assert out["anyone_hurt"] is False
    assert "Yes" in out["third_party"]

    corr = regex_extract("nahi, MX nahi, MK", {"vehicle_number": "KA 05 MX 4321"})
    assert corr["vehicle_number"] == "KA 05 MK 4321"


def test_serverless_state_persistence_and_durable_storage(tmp_path, monkeypatch):
    db_file = tmp_path / "claims.db"
    monkeypatch.setenv("CLAIM_DB_PATH", str(db_file))
    monkeypatch.setattr(main.gnani, "API_KEY", "")
    main.sessions.clear()

    client = TestClient(main.app)
    s = client.post("/api/session").json()
    sid = s["session_id"]

    # Turn 1: full synthetic claim in English/code-mix
    r1 = client.post(
        "/api/turn/text",
        json={
            "session_id": sid,
            "text": (
                "No one is hurt. Policy number MX456789. Vehicle KL 07 AB 1234. "
                "Today at 4 pm near Kaloor, Kochi. Front bumper and headlight damaged. "
                "No other vehicle involved."
            ),
            "claim_state": s["claim"],
        },
    ).json()
    assert r1["demo_mode"] is True
    assert r1["claim"]["missing"] == []

    # Simulate Vercel serverless cold start (wipe in-memory sessions)
    main.sessions.clear()
    r2 = client.post(
        "/api/turn/text",
        json={"session_id": sid, "text": "yes correct", "claim_state": r1["claim"]},
    ).json()
    main.sessions.clear()
    r3 = client.post(
        "/api/turn/text",
        json={"session_id": sid, "text": "correct", "claim_state": r2["claim"]},
    ).json()
    assert r3["ready_to_submit"] is True

    main.sessions.clear()
    r4 = client.post(
        "/api/turn/text",
        json={"session_id": sid, "text": "Okay submit.", "claim_state": r3["claim"]},
    ).json()
    ref = r4["claim"]["reference"]
    assert ref and ref.startswith("CLM-")
    assert r4["claim"]["storage_info"]["persisted"] is True

    # Verify durable retrieval via API and storage module
    fetched = client.get(f"/api/claims/{ref}")
    assert fetched.status_code == 200
    assert fetched.json()["fields"]["vehicle_number"] == "KL 07 AB 1234"
    assert storage.get_claim_record(ref, db_path=db_file)["reference"] == ref


def test_api_failure_and_empty_stt_handling(monkeypatch):
    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    main.sessions.clear()
    client = TestClient(main.app)
    s = client.post("/api/session").json()
    sid = s["session_id"]

    # 1. STT empty transcript must NOT pretend recognition succeeded
    with patch.object(main.gnani, "transcribe", return_value={"transcript": "", "detected_language_code": None}):
        resp = client.post(
            "/api/turn/audio",
            data={"session_id": sid, "language": "indic-auto", "claim_state": "{}"},
            files={"audio": ("test.wav", b"RIFF1234WAVE", "audio/wav")},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["transcript"] == ""
    assert "stt_empty" in body["notes"]
    assert "could not hear" in body["agent_text"].lower()

    # 2. STT network/API failure returns 502 cleanly
    with patch.object(main.gnani, "transcribe", side_effect=RuntimeError("network timeout")):
        resp_err = client.post(
            "/api/turn/audio",
            data={"session_id": sid, "language": "indic-auto", "claim_state": "{}"},
            files={"audio": ("test.wav", b"RIFF1234WAVE", "audio/wav")},
        )
    assert resp_err.status_code == 502

    # 3. LLM failure falls back to regex extraction without dead-ending caller
    with patch.object(main.gnani, "extract_fields", side_effect=RuntimeError("evon timeout")):
        r_fb = client.post(
            "/api/turn/text",
            json={
                "session_id": sid,
                "text": "Koi hurt nahi, vehicle KA 05 MX 4321",
                "claim_state": s["claim"],
            },
        )
    assert r_fb.status_code == 200
    assert r_fb.json()["claim"]["fields"]["vehicle_number"] == "KA 05 MX 4321"


def test_realtime_stt_websocket_stream(monkeypatch):
    from gnani.stt.client import StreamTranscriptEvent

    class FakeStream:
        def __init__(self):
            self.is_connected = False
            self.sent_frames = 0
            self._emitted = False

        async def connect(self):
            self.is_connected = True

        async def send_audio(self, chunk: bytes):
            self.sent_frames += 1

        async def close(self):
            self.is_connected = False
            return []

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._emitted:
                self._emitted = True
                return StreamTranscriptEvent(
                    text="No one is hurt, vehicle KA 05 MX 4321",
                    audio_duration_ms=1000,
                    segment_id="seg-1",
                    segment_index="0",
                    latency=120,
                    timestamp="2026-12-13T00:00:00Z",
                    raw={},
                    detected_language_code="en-IN",
                )
            raise StopAsyncIteration

    fake = FakeStream()
    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    main.sessions.clear()
    client = TestClient(main.app)
    sid = client.post("/api/session").json()["session_id"]

    with patch.object(main.gnani, "create_stt_stream", return_value=fake), patch.object(
        main.gnani,
        "extract_fields",
        return_value={"anyone_hurt": False, "vehicle_number": "KA 05 MX 4321"},
    ):
        with client.websocket_connect(f"/api/stt/stream?session_id={sid}&language=indic-auto") as ws:
            assert ws.receive_json()["type"] == "connected"
            ws.send_bytes(b"\x01\x00" * 1024)
            ws.send_text('{"type": "stop"}')
            msgs = []
            while True:
                msg = ws.receive_json()
                msgs.append(msg)
                if msg["type"] == "turn_result":
                    break
            assert any(m["type"] == "transcript" for m in msgs)
            final = msgs[-1]
            assert final["claim"]["fields"]["vehicle_number"] == "KA 05 MX 4321"
            assert final["detected_language_code"] == "en-IN"
            assert fake.sent_frames > 0
