"""One-shot voice-note intake + accident reconstruction."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("GNANI_API_KEY", "")

from app import extras, main  # noqa: E402
from app.claim import Claim, deterministic_extract  # noqa: E402
from app.reconstruction import parse_scene, reconstruction  # noqa: E402

FULL_NOTE = (
    "No one is hurt. My policy number is M X four five six seven eight "
    "nine. Vehicle K L zero seven A B one two three four. Accident today "
    "at 4:00 pm near Kaloor signal, Kochi. Front bumper and headlight "
    "damaged. No other vehicle involved."
)
TWO_PLATES = (
    "My vehicle is KL 07 AB 1234 and the other vehicle KA 05 MX 4321 hit "
    "me today around 10:30 am near MG Road Kochi, policy number "
    "MX456789, front bumper damaged, nobody is hurt"
)


def test_one_shot_fills_all_seven_from_one_note():
    claim = Claim()
    resp = main.process_utterance(claim, FULL_NOTE, one_shot=True)
    assert resp["one_shot"]["filled_count"] == 7
    assert resp["one_shot"]["missing"] == []
    # Only ID confirmation remains — never re-ask captured fields.
    assert resp["one_shot"]["unconfirmed_ids"] == [
        "policy_number", "vehicle_number"]
    assert "7 of 7" in resp["agent_text"]
    assert claim.fields["location"] == "Kaloor signal, Kochi"


def test_one_shot_two_plates_own_and_other():
    claim = Claim()
    resp = main.process_utterance(claim, TWO_PLATES, one_shot=True)
    assert claim.fields["vehicle_number"] == "KL 07 AB 1234"
    assert claim.third_party_vehicle_registration == "KA 05 MX 4321"
    assert resp["one_shot"]["filled_count"] == 7
    assert resp["one_shot"]["missing"] == []


def test_one_shot_partial_note_asks_only_missing():
    claim = Claim()
    resp = main.process_utterance(
        claim, "Hello, accident happened near Kaloor, bumper damaged",
        one_shot=True)
    assert resp["one_shot"]["filled_count"] == 2
    assert "anyone_hurt" in resp["one_shot"]["missing"]
    assert "Is anyone hurt?" in resp["agent_text"]


def test_one_shot_injury_pauses_first():
    claim = Claim()
    resp = main.process_utterance(
        claim,
        "My friend is hurt and bleeding, policy MX456789, "
        "vehicle KL 07 AB 1234",
        one_shot=True)
    assert claim.paused_for_injury
    assert "112" in resp["agent_text"]
    assert resp["one_shot"]["filled_count"] >= 1


def test_deterministic_both_plates_and_location():
    out = deterministic_extract(TWO_PLATES, None)
    assert out["vehicle_number"] == "KL07AB1234"
    assert out["third_party_vehicle_registration"] == "KA 05 MX 4321"
    assert out["location"] == "MG Road"


def test_reconstruction_types():
    cases = [
        ("Signal pe peeche se car ne maara", "rear_struck"),
        ("auto hit me from the left side at the junction", "side_left"),
        ("oncoming car, head-on near the bridge", "head_on"),
        ("my parked car was hit, other vehicle ran away", "parked_hit"),
        ("skidded and hit a divider", "single_vehicle"),
        ("accident happened", "generic"),
    ]
    for narrative, expected in cases:
        scene = parse_scene({"fields": {"third_party": "Yes"}}, narrative)
        assert scene["type"] == expected, narrative
    scene = parse_scene({"fields": {}}, "parked car hit, ran away")
    assert scene["hit_and_run"] is True


def test_reconstruction_svg_and_timeline():
    rec = reconstruction(
        {"fields": {"vehicle_number": "KL 07 AB 1234",
                    "location": "Kaloor signal, Kochi",
                    "damaged_parts": ["front bumper"],
                    "third_party": "Yes",
                    "third_party_vehicle_registration": "KA 05 MX 4321"}},
        "peeche se car ne maara near Kaloor signal")
    assert rec["svg"].startswith("<svg")
    assert "not to scale" in rec["svg"]
    assert "KL 07 AB 1234" in rec["svg"]
    assert [s["stage"] for s in rec["timeline"]] == [
        "Before", "Impact", "After"]


def test_turn_response_carries_reconstruction():
    claim = Claim()
    resp = main.process_utterance(claim, FULL_NOTE, one_shot=True)
    assert resp["reconstruction"]["svg"].startswith("<svg")
    assert resp["reconstruction"]["timeline"]


def test_pdf_has_reconstruction_diagram_page():
    pdf, _ = extras.generate_claim_pdf({
        "synthetic": True,
        "fields": {"vehicle_number": "KL 07 AB 1234",
                   "location": "Kaloor signal, Kochi",
                   "damaged_parts": ["front bumper"],
                   "third_party": "Yes"},
        "narrative": "peeche se car ne maara near Kaloor signal",
    })
    assert pdf.startswith(b"%PDF")
    assert b"Accident reconstruction" in pdf
    assert pdf.count(b"/Type /Page") >= 3  # text page(s) + diagram page


def test_insurer_claims_carry_reconstruction():
    claims = extras.list_claims()
    assert claims and all(c["reconstruction"]["svg"].startswith("<svg")
                          for c in claims)
