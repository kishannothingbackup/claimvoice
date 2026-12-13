import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.claim import (Claim, apply_extraction, detect_injury,
                       normalize_policy_number, normalize_vehicle_number,
                       regex_extract, spell_out, spoken_to_alnum)


def test_spoken_plate_english():
    plate, valid = normalize_vehicle_number("K A zero five M X four three two one")
    assert valid and plate == "KA 05 MX 4321"


def test_spoken_plate_hindi_numbers():
    plate, valid = normalize_vehicle_number("K A shunya paanch M X chaar teen do ek")
    assert valid and plate == "KA 05 MX 4321"


def test_compact_plate_and_bh_series():
    assert normalize_vehicle_number("ka05mx4321") == ("KA 05 MX 4321", True)
    assert normalize_vehicle_number("22BH1234AA")[1] is True


def test_invalid_plate_flagged_not_invented():
    plate, valid = normalize_vehicle_number("hello world")
    assert not valid


def test_policy_number_spoken():
    pol, valid = normalize_policy_number("P O L one two three four five")
    assert valid and pol == "POL12345"
    assert normalize_policy_number("abc")[1] is False


def test_double_digit_word():
    assert spoken_to_alnum("double three") == "33"


def test_spell_out():
    assert spell_out("KA 05 MX 4321") == "K, A, 0, 5, M, X, 4, 3, 2, 1"


def test_injury_detection_and_negation():
    assert detect_injury("my friend is hurt and bleeding")
    assert detect_injury("usko chot lagi hai")
    assert not detect_injury("no one is hurt, sab theek hai")
    assert not detect_injury("bike ka mudguard toot gaya")


def test_injury_pauses_claim_and_resume():
    c = Claim()
    notes = apply_extraction(c, {}, "passenger ko chot lagi, khoon aa raha hai")
    assert c.paused_for_injury and "injury_detected" in notes
    assert "112" in c.next_prompt()
    apply_extraction(c, {"location": "MG Road"}, "continue, we are safe now")
    assert not c.paused_for_injury


def test_correction_replaces_vehicle_and_unconfirms():
    c = Claim()
    apply_extraction(c, {"vehicle_number": "KA 05 MX 4321"}, "vehicle KA 05 MX 4321")
    c.confirmed_ids.add("vehicle_number")
    apply_extraction(c, {"vehicle_number": "KA 05 MK 4321"}, "nahi, MX nahi, MK")
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"
    assert "vehicle_number" not in c.confirmed_ids


def test_full_flow_reaches_readback():
    c = Claim()
    apply_extraction(c, {"anyone_hurt": False}, "no one hurt")
    apply_extraction(c, {
        "policy_number": "POL123456", "vehicle_number": "KA05MX4321",
        "incident_datetime": "today 9:40 pm", "location": "MG Road signal",
        "damaged_parts": ["mudguard"], "third_party": "car, number unknown",
    }, "full details")
    assert not c.missing()
    # IDs must be confirmed one by one before read-back/submit.
    assert set(c.unconfirmed_ids()) == {"policy_number", "vehicle_number"}
    apply_extraction(c, {}, "correct")
    apply_extraction(c, {}, "yes correct")
    assert not c.unconfirmed_ids()
    assert "Here is your claim" in c.next_prompt()


def test_regex_fallback_extraction():
    out = regex_extract(
        "signal pe car ne maara, bike ka mudguard toot gaya, around 9:40, "
        "vehicle KA 05 MX 4321, policy number POL123456, koi hurt nahi")
    assert out["vehicle_number"] == "KA05MX4321"
    assert "mudguard" in out["damaged_parts"]
    assert out["anyone_hurt"] is False
