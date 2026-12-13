import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.claim import (Claim, acknowledgement, apply_extraction, detect_injury,
                       normalize_policy_number, normalize_vehicle_number,
                       regex_extract, spell_out, spoken_to_alnum)


def ack_for(c, extracted, text, pending=None):
    before = {k: (list(v) if isinstance(v, list) else v)
              for k, v in c.fields.items()}
    notes = apply_extraction(c, extracted, text, pending_field=pending)
    return acknowledgement(before, c, notes, extracted)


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


def test_policy_answer_mislabelled_as_vehicle_is_reclassified():
    # Regression (13 Dec live): asked policy, user said MX456789, extractor
    # labelled it vehicle_number, policy stayed empty and looped.
    c = Claim()
    c.fields["anyone_hurt"] = False
    notes = apply_extraction(c, {"vehicle_number": "MX456789"}, "MX456789",
                             pending_field="policy_number")
    assert c.fields["policy_number"] == "MX456789"
    assert c.fields["vehicle_number"] is None
    assert "id_reclassified_to_policy" in notes


def test_bare_policy_answer_without_extraction():
    c = Claim()
    apply_extraction(c, {}, "em ex four five six seven eight nine",
                     pending_field="policy_number")
    assert c.fields["policy_number"] == "MX456789"
    assert c.fields["vehicle_number"] is None


def test_vehicle_only_turn():
    c = Claim()
    c.fields["policy_number"] = "MX456789"
    apply_extraction(c, {"vehicle_number": "KL07AB1234"}, "KL 07 AB 1234",
                     pending_field="vehicle_number")
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"
    assert c.fields["policy_number"] == "MX456789"


def test_both_ids_in_one_turn():
    c = Claim()
    apply_extraction(
        c, {"policy_number": "MX456789", "vehicle_number": "KL07AB1234"},
        "policy MX456789, vehicle KL 07 AB 1234",
        pending_field="policy_number")
    assert c.fields["policy_number"] == "MX456789"
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"


def test_invalid_plate_never_stored_as_vehicle():
    c = Claim()
    c.fields["policy_number"] = "POL123456"
    notes = apply_extraction(c, {"vehicle_number": "MX456789"}, "MX456789",
                             pending_field="vehicle_number")
    assert c.fields["vehicle_number"] is None
    assert "vehicle_number_rejected_format" in notes


def test_policy_correction_replaces_and_unconfirms():
    c = Claim()
    apply_extraction(c, {"vehicle_number": "MX456789"}, "MX456789",
                     pending_field="policy_number")
    c.confirmed_ids.add("policy_number")
    apply_extraction(c, {"policy_number": "MK456789"},
                     "nahi, MX nahi, MK456789", pending_field=None)
    assert c.fields["policy_number"] == "MK456789"
    assert "policy_number" not in c.confirmed_ids
    assert c.fields["vehicle_number"] is None


def test_regex_bare_policy_answer():
    out = regex_extract("MX456789", pending_field="policy_number")
    assert out == {"policy_number": "MX456789"}


def test_ack_no_one_hurt():
    c = Claim()
    assert ack_for(c, {"anyone_hurt": False}, "no one is hurt") == \
        "Understood, no one is hurt."


def test_ack_policy_number():
    c = Claim()
    c.fields["anyone_hurt"] = False
    assert ack_for(c, {"vehicle_number": "MX456789"}, "MX456789",
                   pending="policy_number") == \
        "Got it — policy number MX456789."


def test_ack_multi_field_lists_understood():
    c = Claim()
    ack = ack_for(c, {
        "policy_number": "MX456789", "vehicle_number": "KL07AB1234",
        "location": "Kaloor, Kochi", "damaged_parts": ["bumper"],
        "third_party": False, "anyone_hurt": False,
    }, "full details")
    assert ack.startswith("Got it — ")
    for item in ("no one is hurt", "policy number MX456789",
                 "vehicle number KL 07 AB 1234", "location: Kaloor, Kochi",
                 "damaged parts: bumper", "no third party was involved"):
        assert item in ack


def test_ack_correction_says_updated():
    c = Claim()
    apply_extraction(c, {"vehicle_number": "KA 05 MX 4321"}, "vehicle")
    ack = ack_for(c, {"vehicle_number": "KA 05 MK 4321"}, "nahi, MK")
    assert ack == "Updated — vehicle number changed to KA 05 MK 4321."


def test_ack_confirmation_thanked():
    c = Claim()
    apply_extraction(c, {
        "policy_number": "POL123456", "vehicle_number": "KA05MX4321",
        "incident_datetime": "today 9:40 pm", "location": "MG Road",
        "damaged_parts": ["mudguard"], "third_party": "No",
        "anyone_hurt": False,
    }, "full details")
    assert ack_for(c, {}, "correct") == \
        "Thank you — policy number confirmed."


def test_ack_nothing_understood_and_rejected_format():
    c = Claim()
    assert ack_for(c, {}, "hmm") == "Sorry, I didn't catch that."
    c.fields["policy_number"] = "POL123456"
    ack = ack_for(c, {"vehicle_number": "MX456789"}, "MX456789",
                  pending="vehicle_number")
    assert "does not look like a valid vehicle" in ack


def test_ack_injury_pause_unchanged():
    c = Claim()
    assert ack_for(c, {}, "passenger is hurt and bleeding") == ""
    assert "112" in c.next_prompt()


# --- Smartening pass: intent, skip/revisit, partial, deterministic -----------
def _process(monkeypatch):
    import app.main as main
    monkeypatch.setattr(main.gnani, "API_KEY", "")  # deterministic, no Evon
    return main


def test_dont_know_policy_skips_and_revisits(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "i dont remember")
    assert "policy document" in r["agent_text"]
    assert "skip the policy number for now" in r["agent_text"]
    assert "vehicle registration" in r["agent_text"]
    assert c.skipped == {"policy_number"}
    assert r["claim"]["skipped"] == ["policy_number"]
    # Complete everything else; policy is revisited, submit stays blocked.
    for t in ("KL 07 AB 1234", "today around 1:30 pm",
              "near Kaloor signal Kochi", "front bumper and headlight", "no"):
        r = main.process_utterance(c, t)
    assert "come back to the policy number we skipped" in r["agent_text"]
    assert not r["ready_to_submit"]
    r = main.process_utterance(c, "submit")
    assert "still need: policy number" in r["agent_text"]
    assert not c.completed
    r = main.process_utterance(c, "MX456789")
    assert c.fields["policy_number"] == "MX456789"
    assert c.skipped == set()
    main.process_utterance(c, "correct")
    r = main.process_utterance(c, "correct")
    assert r["ready_to_submit"]


def test_skip_vehicle_and_dont_know_at_revisit(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    main.process_utterance(c, "MX456789")
    r = main.process_utterance(c, "skip")
    assert "skip the vehicle number for now" in r["agent_text"]
    assert "RC book" not in r["agent_text"]  # skip: short, no lecture
    for t in ("today around 1:30 pm", "near Kaloor signal Kochi",
              "front bumper", "no"):
        r = main.process_utterance(c, t)
    assert "come back to the vehicle number we skipped" in r["agent_text"]
    assert "RC book" in r["agent_text"]
    r = main.process_utterance(c, "i don't remember")
    assert "still need the vehicle number" in r["agent_text"]
    assert "number plate" in r["agent_text"]
    assert not r["ready_to_submit"]


def test_partial_id_acknowledged_and_completed(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "m")
    assert "Got M so far for the policy number" in r["agent_text"]
    assert "continue spelling" in r["agent_text"]
    r = main.process_utterance(c, "X456789")
    assert c.fields["policy_number"] == "MX456789"
    assert "Got it — policy number MX456789" in r["agent_text"]


def test_help_why_repeat_greeting(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    r = main.process_utterance(c, "hello")
    assert "hope you are safe" in r["agent_text"]
    assert "Is anyone hurt?" in r["agent_text"]
    r = main.process_utterance(c, "why do you need it")
    assert "Safety comes first" in r["agent_text"]
    r = main.process_utterance(c, "help")
    assert "one at a time" in r["agent_text"]
    assert "don't remember" in r["agent_text"]
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "why do you need that")
    assert "link this claim to your insurance policy" in r["agent_text"]
    r = main.process_utterance(c, "repeat please")
    assert r["agent_text"].startswith("Of course.")
    assert "policy number" in r["agent_text"]


def test_didnt_catch_never_repeats_and_gives_example(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    replies = [main.process_utterance(c, "blah blah")["agent_text"]
               for _ in range(3)]
    assert len(set(replies)) == 3
    assert "MX456789" in replies[0]          # example format
    assert "don't remember" in replies[1]    # skip escape hatch
    assert "type it below" in replies[2]     # typing escape hatch


def test_deterministic_first_extraction():
    from app.claim import deterministic_extract
    assert deterministic_extract("today around 1:30 pm",
                                 "incident_datetime") == \
        {"incident_datetime": "today around 1:30 pm"}
    assert deterministic_extract("no", "third_party") == {"third_party": "No"}
    assert deterministic_extract("yes", "third_party") == {"third_party": "Yes"}
    assert deterministic_extract("no one is hurt")["anyone_hurt"] is False
    assert deterministic_extract("MX456789", "policy_number") == \
        {"policy_number": "MX456789"}
    out = deterministic_extract(
        "vehicle KL 07 AB 1234, policy number MX456789, bumper damaged")
    assert out["vehicle_number"] == "KL07AB1234"
    assert out["policy_number"] == "MX456789"
    assert out["damaged_parts"] == ["bumper"]


def test_intent_detection():
    from app.claim import detect_intent
    assert detect_intent("i dont remember") == "dont_know"
    assert detect_intent("yaad nahi hai") == "dont_know"
    assert detect_intent("skip for now") == "skip"
    assert detect_intent("why do you need it?") == "why"
    assert detect_intent("phir se bolo") == "repeat"
    assert detect_intent("help me") == "help"
    assert detect_intent("namaste") == "greeting"
    assert detect_intent("MX456789") is None
    assert detect_intent("no one is hurt") is None


def test_state_round_trip_skipped_partial_history(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    main.process_utterance(c, "i dont remember")
    restored = Claim.from_dict(c.to_dict())
    assert restored.skipped == {"policy_number"}
    assert restored.pending_field() == "vehicle_number"
    assert restored.history and restored.history[-1]["user"] == "i dont remember"


def test_taxonomy_no_promise_human_privacy_angry(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "how much will I get, will it be approved?")
    assert "cannot promise approval, the amount, or who was at fault" \
        in r["agent_text"]
    r = main.process_utterance(c, "talk to a human")
    assert "noted that you would like a human" in r["agent_text"]
    assert c.context["human_requested"]
    r = main.process_utterance(c, "is this safe, what about privacy")
    assert "never share an OTP" in r["agent_text"]
    r = main.process_utterance(c, "this is useless")
    assert "sorry this is frustrating" in r["agent_text"]


def test_taxonomy_cancel_start_over_go_back_wrong(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    main.process_utterance(c, "MX456789")
    r = main.process_utterance(c, "thats wrong")
    assert "fix the policy number" in r["agent_text"]
    assert c.fields["policy_number"] is None
    main.process_utterance(c, "MK456789")
    r = main.process_utterance(c, "go back")
    assert "redo the policy number" in r["agent_text"]
    r = main.process_utterance(c, "cancel")
    assert "cancelled" in r["agent_text"] and c.cancelled
    r = main.process_utterance(c, "MX456789")
    assert "cancelled" in r["agent_text"]
    r = main.process_utterance(c, "start over")
    assert "start fresh" in r["agent_text"] and not c.cancelled
    assert c.fields["policy_number"] is None


def test_taxonomy_uninsured_expired_borrowed_duplicate(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    r = main.process_utterance(c, "no policy")
    assert "no active policy" in r["agent_text"]
    assert c.fields["anyone_hurt"] is None  # "no policy" != "no one hurt"
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "not my car, KL 07 AB 1234")
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"
    assert c.context["vehicle_borrowed"]
    r = main.process_utterance(c, "policy expired, MX456789")
    assert c.fields["policy_number"] == "MX456789"
    assert c.context["policy_expired"]
    r = main.process_utterance(c, "already filed a claim")
    assert "do not submit a second claim" in r["agent_text"]


def test_taxonomy_language_slower_confusion_joke_identity(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "speak in malayalam")
    assert "Malayalam-il" in r["agent_text"]
    assert c.preferred_language == "malayalam"
    r = main.process_utterance(c, "slow down")
    assert "Slowly, then" in r["agent_text"] and c.slow_mode
    r = main.process_utterance(c, "what?")
    assert "say it simply" in r["agent_text"]
    r = main.process_utterance(c, "who are you")
    assert "automated assistant" in r["agent_text"]
    r = main.process_utterance(c, "tell me a joke")
    assert "not insured" in r["agent_text"]
    r = main.process_utterance(c, "i have a photo of it")
    assert "can't read a photo" in r["agent_text"]


def test_taxonomy_silence_ambiguous_sensitive_emergency(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    r = main.process_utterance(c, "")
    assert "didn't hear anything" in r["agent_text"]
    r = main.process_utterance(c, "maybe")
    assert "call 112" in r["agent_text"]
    main.process_utterance(c, "no one is hurt")
    r = main.process_utterance(c, "my otp is 123456")
    assert "never share an OTP" in r["agent_text"]
    assert "123456" not in r["transcript"]
    assert all("123456" not in h["user"] for h in c.history)
    r = main.process_utterance(c, "the car is on fire")
    assert "112" in r["agent_text"] and c.paused_for_injury
    assert c.fields["anyone_hurt"] is False  # fire != confirmed injury


def test_taxonomy_vague_and_third_party_plate(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    for t in ("no one is hurt", "MX456789", "KL 07 AB 1234", "last night"):
        main.process_utterance(c, t)
    r = main.process_utterance(c, "near my house")
    assert "landmark" in r["agent_text"]
    r = main.process_utterance(c, "continue")
    assert c.fields["location"] == "near my house"
    r = main.process_utterance(c, "full damage")
    assert "Which parts exactly" in r["agent_text"]
    main.process_utterance(c, "continue")
    assert c.fields["damaged_parts"] == ["general damage"]
    r = main.process_utterance(c, "yes, other vehicle KL 39 CD 5678")
    assert c.fields["third_party"] == "Yes, other vehicle KL 39 CD 5678"
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"  # own plate intact


def test_taxonomy_out_of_order_and_relative_date(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "KL 07 AB 1234")       # vehicle before hurt
    main.process_utterance(c, "last night")          # date before hurt
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"
    assert c.fields["incident_datetime"] == "last night"
    assert c.fields["anyone_hurt"] is None


def test_taxonomy_malayalam_numbers_and_plate_confusions():
    assert spoken_to_alnum("em ex onnu randu moonnu") == "MX123"
    assert normalize_vehicle_number("KAO5MX432I") == ("KA 05 MX 4321", True)
    assert normalize_vehicle_number("KL07AB123I") == ("KL 07 AB 1231", True)


def test_policy_dont_know_variants_never_saved_as_policy(monkeypatch):
    main = _process(monkeypatch)
    for phrase in (
        "I don't know",
        "ariyilla",
        "pata nahi",
        "not available",
        "My policy number is not available for now",
        "enikku ariyilla",
        "skip",
    ):
        c = Claim()
        main.process_utterance(c, "no one is hurt")
        r = main.process_utterance(c, phrase)
        assert c.fields["policy_number"] is None, f"Saved {phrase!r} as policy_number"
        assert "policy_number" in c.skipped
        assert "vehicle registration" in r["agent_text"].lower()


def test_strict_policy_validation_rejects_prose_homophones():
    assert normalize_policy_number("not available for now") == (None, False)
    assert normalize_policy_number("my id is not for me now") == (None, False)
    assert normalize_policy_number("I don't know") == (None, False)
    assert normalize_policy_number("ariyilla") == (None, False)
    assert normalize_policy_number("MX456789") == ("MX456789", True)


def test_clarification_questions_do_not_save_or_skip(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    r1 = main.process_utterance(c, "What is a policy number?")
    assert c.fields["policy_number"] is None
    assert "policy_number" not in c.skipped
    assert "alphanumeric" in r1["agent_text"].lower()
    assert "policy number" in r1["agent_text"].lower()

    r2 = main.process_utterance(c, "Policy number enthaanu?", language="ml-IN")
    assert c.fields["policy_number"] is None
    assert "policy_number" not in c.skipped
    assert "kayyil undo" in r2["agent_text"].lower()

    main.process_utterance(c, "MX456789")
    main.process_utterance(c, "KL 07 AB 1234")
    main.process_utterance(c, "today at 4:00 pm")
    main.process_utterance(c, "near Kaloor signal")
    main.process_utterance(c, "front bumper")
    r3 = main.process_utterance(c, "Why do you need third party details?")
    assert c.fields["third_party"] is None
    assert "another vehicle or person" in r3["agent_text"].lower()


def test_unrelated_and_skip_across_other_fields(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    main.process_utterance(c, "MX456789")

    # Unrelated reply when asked for vehicle_number
    r_unrel = main.process_utterance(c, "the weather is really bad and my battery is low")
    assert c.fields["vehicle_number"] is None
    assert "KL 07 AB 1234" in r_unrel["agent_text"]

    # Skip vehicle_number in Malayalam
    r_skip_veh = main.process_utterance(c, "ariyilla", language="ml-IN")
    assert c.fields["vehicle_number"] is None
    assert "vehicle_number" in c.skipped
    assert "kozhappamilla" in r_skip_veh["agent_text"].lower()

    # Unrelated reply when asked for incident_datetime
    main.process_utterance(c, "my phone is getting wet")
    assert c.fields["incident_datetime"] is None

    # Skip location in Hindi
    main.process_utterance(c, "today at 4:00 pm")
    r_skip_loc = main.process_utterance(c, "pata nahi", language="hi-IN")
    assert c.fields["location"] is None
    assert "location" in c.skipped
    assert "koi baat nahi" in r_skip_loc["agent_text"].lower()


def test_evon_analyze_turn_guards_invalid_ids_and_handles_intents(monkeypatch):
    from unittest.mock import patch
    import app.main as main

    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    c = Claim()
    main.process_utterance(c, "no one is hurt")

    # 1) Evon classifies QUESTION_OR_CLARIFICATION -> nothing saved, warm answer
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "QUESTION_OR_CLARIFICATION",
            "fields": {},
            "reply": "Your policy number is the ID printed on your insurance certificate.",
        },
    ):
        rq = main.process_utterance(c, "Could you tell me what that ID means?")
    assert c.fields["policy_number"] is None
    assert "intent_question" in rq["notes"]
    assert "insurance certificate" in rq["agent_text"]

    # 2) Evon classifies OFF_TOPIC_OR_UNRELATED -> nothing saved
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "OFF_TOPIC_OR_UNRELATED",
            "fields": {},
            "reply": "I hear you, let's get back to your claim when ready.",
        },
    ):
        ro = main.process_utterance(c, "Traffic is completely blocked on the highway")
    assert c.fields["policy_number"] is None
    assert "intent_off_topic" in ro["notes"]

    # 3) Even if Evon mistakenly puts prose in policy_number, guardrail rejects it
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "ANSWER_PROVIDED",
            "fields": {"policy_number": "not available for now"},
            "reply": "Got it.",
        },
    ):
        main.process_utterance(c, "maybe later check")
    assert c.fields["policy_number"] is None

    # 4) Evon classifies DONT_KNOW_OR_SKIP -> marks policy_number skipped
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "DONT_KNOW_OR_SKIP",
            "fields": {},
            "reply": "No problem at all, we will skip the policy number for now.",
        },
    ):
        rs = main.process_utterance(c, "I left my papers at home")
    assert c.fields["policy_number"] is None
    assert "policy_number" in c.skipped
    assert "vehicle registration" in rs["agent_text"].lower()


def test_spoken_datetime_variants():
    from app.claim import deterministic_extract
    cases = {
        "Today around ten thirty aam.": "today around 10:30 am",
        "today around ten thirty aa m": "today around 10:30 am",
        "ten thirty pee em": "10:30 pm",
        "yesterday 10.30": "yesterday 10:30",
        "around ten": "around 10:00",
        "last night around eleven": "last night around 11:00 pm",
        "this morning nine fifteen": "this morning 9:15 am",
        "quarter past ten": "10:15",
        "twenty five past ten": "10:25",
        "half past nine aam": "9:30 am",
        "saade das": "10:30",
        "kal raat gyarah baje": "kal raat 11:00 pm",
        "pathu ara": "10:30",
        "yesterday evening seven forty five": "yesterday 7:45 pm",
        "10:30": "10:30",
    }
    for text, expected in cases.items():
        got = deterministic_extract(text, "incident_datetime")
        assert got.get("incident_datetime") == expected, (text, got)


def test_datetime_never_loops(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    for t in ("no one is hurt", "MX456789", "KL 07 AB 1234"):
        main.process_utterance(c, t)
    assert c.pending_field() == "incident_datetime"
    main.process_utterance(c, "Today around ten thirty aam.")
    assert c.fields["incident_datetime"] == "today around 10:30 am"
    # Unparseable answers: accepted as approx after 2 misses, no 3rd re-ask.
    c2 = Claim()
    for t in ("no one is hurt", "MX456789", "KL 07 AB 1234"):
        main.process_utterance(c2, t)
    main.process_utterance(c2, "sometime after lunch maybe")
    main.process_utterance(c2, "when the shop was closing")
    main.process_utterance(c2, "just before the rain started")
    assert c2.fields["incident_datetime"] and \
        "approx" in c2.fields["incident_datetime"]
    # Date-only then time-only merge.
    c3 = Claim()
    for t in ("no one is hurt", "MX456789", "KL 07 AB 1234", "today"):
        main.process_utterance(c3, t)
    main.process_utterance(c3, "ten thirty aam")
    assert c3.fields["incident_datetime"] == "today 10:30 am"


def test_third_party_vehicle_never_overwrites_own_ids_and_locks_confirmed(monkeypatch):
    from unittest.mock import patch
    from app.claim import deterministic_extract
    import app.main as main

    # Deterministic check: plate during third_party routes strictly to third_party.
    ext = deterministic_extract("KL 07 CD 5678", pending_field="third_party")
    assert "vehicle_number" not in ext
    assert "policy_number" not in ext
    assert ext.get("third_party") == "Yes, other vehicle KL 07 CD 5678"

    # Full turn flow: confirm own IDs, fill remaining fields, answer third_party with plate.
    main_det = _process(monkeypatch)
    c = Claim()
    for t in (
        "no one is hurt",
        "POL9842104",
        "KL 07 AB 1234",
        "today at 2:30 PM",
        "Edappally signal",
        "front bumper",
    ):
        main_det.process_utterance(c, t)
    assert c.pending_field() == "third_party"
    main_det.process_utterance(c, "KL 07 CD 5678")
    assert c.fields["policy_number"] == "POL9842104"
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"
    assert c.fields["third_party"] == "Yes, other vehicle KL 07 CD 5678"

    # Even if Evon mistakenly puts the third-party plate in vehicle_number/policy_number, lock prevents overwrite.
    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    c2 = Claim()
    for key, val in (
        ("anyone_hurt", False),
        ("policy_number", "POL9842104"),
        ("vehicle_number", "KL 07 AB 1234"),
        ("incident_datetime", "today 2:30 pm"),
        ("location", "Kalamassery"),
    ):
        c2.fields[key] = val
    c2.confirmed_ids.update({"policy_number", "vehicle_number"})
    c2.fields["damaged_parts"] = ["front bumper"]
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "ANSWER_PROVIDED",
            "fields": {
                "vehicle_number": "MH 12 AB 9999",
                "location": "Wrong Overwrite City",
            },
            "reply": "Noted the other vehicle.",
        },
    ):
        main.process_utterance(c2, "another car came from behind")
    assert c2.fields["vehicle_number"] == "KL 07 AB 1234"
    assert c2.fields["location"] == "Kalamassery"
    assert "MH 12 AB 9999" in (c2.fields["third_party"] or "")


def test_damaged_parts_never_hallucinates_dent(monkeypatch):
    from unittest.mock import patch
    from app.claim import deterministic_extract
    import app.main as main

    for phrase in (
        "I had an accident near Edappally signal",
        "The incident happened today around 2:30 PM",
        "It was a minor accident on NH 66",
    ):
        out = deterministic_extract(phrase, pending_field="location")
        assert "damaged_parts" not in out, f"Hallucinated damaged_parts on {phrase!r}: {out}"

    # Verify full conversation reaches damaged_parts empty and waits for real user input.
    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    c = Claim()
    for key, val in (
        ("anyone_hurt", False),
        ("policy_number", "MX456789"),
        ("vehicle_number", "KL 07 AB 1234"),
        ("incident_datetime", "today 2:30 pm"),
        ("location", "Edappally signal"),
    ):
        c.fields[key] = val
    assert c.pending_field() == "damaged_parts"
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "ANSWER_PROVIDED",
            "fields": {"damaged_parts": ["dent"]},
            "reply": "Tell me more about the accident.",
        },
    ):
        main.process_utterance(c, "the accident happened suddenly")
    assert c.fields["damaged_parts"] is None


def test_natural_dates_times_and_indian_locations(monkeypatch):
    from app.claim import deterministic_extract

    assert deterministic_extract("2 in the afternoon", "incident_datetime").get(
        "incident_datetime"
    ) == "2:00 pm"
    assert deterministic_extract("morning 9", "incident_datetime").get(
        "incident_datetime"
    ) == "9:00 am"
    assert deterministic_extract("around 2:30 PM", "incident_datetime").get(
        "incident_datetime"
    ) == "around 2:30 pm"
    assert deterministic_extract("13/12", "incident_datetime").get(
        "incident_datetime"
    ) == "13/12"
    assert deterministic_extract("innale ravile 9", "incident_datetime").get(
        "incident_datetime"
    ) == "innale ravile 9:00 am"

    # Indian locations without prepositions when asked (and landmarks anywhere).
    for place in ("Kalamassery", "Edappally signal", "NH 66", "MG Road"):
        ext = regex_extract(place, pending_field="location")
        assert ext.get("location") == place, (place, ext)


def test_tts_normalizer_formats_ids_symbols_and_strips_markdown():
    from app.gnani import normalize_tts_text

    out1 = normalize_tts_text("Vehicle No. KL07AB1234 and Policy No. POL-9842104.")
    assert "K L, 0 7, A B, 1 2 3 4" in out1
    assert "P O L, 9 8 4 2 1 0 4" in out1
    assert "Number" in out1

    out2 = normalize_tts_text("**Accident** at 2:30 PM on _NH-66_ / Kalamassery {ok}")
    assert "*" not in out2 and "_" not in out2 and "{" not in out2 and "}" not in out2
    assert "/" not in out2 and "-" not in out2
    assert "P M" in out2

    # Ensure English verb "am" is preserved while "AM" / "9 am" expands cleanly, and idempotent.
    out3 = normalize_tts_text("I am safe, it happened at 9 AM.")
    assert "I am safe" in out3
    assert "9 A M" in out3
    assert normalize_tts_text(out1) == out1


def test_active_field_strict_routing_and_structured_results(monkeypatch):
    from unittest.mock import patch
    from app.claim import deterministic_extract
    import app.main as main

    # 1) Turn 1 policy -> Turn 2 vehicle_number exact scenario + mislabelled LLM guard.
    monkeypatch.setattr(main.gnani, "API_KEY", "test-fake-key")
    c = Claim()
    main.process_utterance(c, "no one is hurt")
    assert c.pending_field() == "policy_number"
    r1 = main.process_utterance(c, "POL123456")
    assert c.fields["policy_number"] == "POL123456"
    assert c.fields["vehicle_number"] is None
    assert r1["extraction_results"][0]["target_field"] == "policy_number"
    assert r1["extraction_results"][0]["requires_confirmation"] is True

    assert c.pending_field() == "vehicle_number"
    with patch.object(
        main.gnani,
        "analyze_turn",
        return_value={
            "intent": "ANSWER_PROVIDED",
            # LLM wrongly puts plate under policy_number while vehicle_number is asked!
            "fields": {"policy_number": "KA05MK4321"},
            "reply": "Got your vehicle number.",
        },
    ):
        r2 = main.process_utterance(c, "KA05MK4321")
    assert c.fields["policy_number"] == "POL123456"
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"
    assert r2["extraction_results"][0]["target_field"] == "vehicle_number"
    assert r2["extraction_results"][0]["extracted_value"] == "KA 05 MK 4321"

    # 2) Partial/invalid plate on vehicle_number never leaks into skipped policy_number.
    assert deterministic_extract("MK4321", pending_field="vehicle_number") == {}
    # Unlabelled policy ID matching plate shape while asking policy_number stays policy_number.
    assert deterministic_extract("MH12AB1234", pending_field="policy_number") == {
        "policy_number": "MH12AB1234"
    }


def test_targeted_revisit_and_chip_correction_update_exact_field(monkeypatch):
    main = _process(monkeypatch)
    c = Claim()
    for t in ("no one is hurt", "POL123456", "KA05MK4321"):
        main.process_utterance(c, t)
    # Skip both incident_datetime and location.
    main.process_utterance(c, "skip")
    main.process_utterance(c, "skip")
    assert c.pending_field() == "damaged_parts"
    main.process_utterance(c, "front bumper")
    main.process_utterance(c, "no")
    # Normal pending field would be incident_datetime, but caller tapped Skipped Location!
    assert c.pending_field() == "incident_datetime"
    r_loc = main.process_utterance(c, "MG Road", target_field="location")
    assert r_loc["active_field"] == "location"
    assert c.fields["location"] == "MG Road"
    assert c.fields["incident_datetime"] is None  # untouched

    # Fill datetime, confirm IDs, then use targeted correction chip for location without "nahi".
    main.process_utterance(c, "today 2:30 pm")
    main.process_utterance(c, "correct")
    main.process_utterance(c, "correct")
    assert c.fields["policy_number"] == "POL123456"
    main.process_utterance(c, "Edappally signal", target_field="location")
    assert c.fields["location"] == "Edappally signal"
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"


def test_end_to_end_api_session_correction_submit_and_storage(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app.main as main

    monkeypatch.setenv("CLAIM_DB_PATH", str(tmp_path / "claims_test.db"))
    monkeypatch.setattr(main.gnani, "API_KEY", "")
    client = TestClient(main.app)

    sess = client.post("/api/session").json()
    sid = sess["session_id"]
    state = sess["claim"]

    turns = [
        ("No one is hurt", None),
        ("POL123456", None),
        ("KA05MK4321", None),
        ("today at 3:15 pm", None),
        ("Kalamassery", None),
        ("front bumper and headlight", None),
        ("No", None),
        ("MG Road junction", "location"),  # targeted correction on review
        ("correct", None),
        ("correct", None),
    ]
    for msg, tgt in turns:
        res = client.post(
            "/api/turn/text",
            json={
                "session_id": sid,
                "text": msg,
                "language": "en-IN",
                "claim_state": state,
                "target_field": tgt,
            },
        )
        assert res.status_code == 200
        state = res.json()["claim"]

    sub = client.post(
        "/api/turn/text",
        json={
            "session_id": sid,
            "text": "submit",
            "language": "en-IN",
            "claim_state": state,
        },
    )
    assert sub.status_code == 200
    body = sub.json()
    assert body["claim"]["completed"] is True
    ref = body["claim"]["reference"]
    assert ref and ref.startswith("CLM-")
    assert body["storage"]["persisted"] is True

    # Retrieve persisted claim record by reference and confirm 1:1 field match.
    fetched = client.get(f"/api/claim/{ref}")
    assert fetched.status_code == 200
    rec = fetched.json()
    assert rec["fields"]["policy_number"] == "POL123456"
    assert rec["fields"]["vehicle_number"] == "KA 05 MK 4321"
    assert rec["fields"]["location"] == "MG Road junction"
    assert rec["fields"]["damaged_parts"] == ["bumper", "headlight"]
    assert rec["fields"]["third_party"] == "No"
    assert rec["fields"]["anyone_hurt"] is False


def test_natural_date_time_parser_table_fixed_reference_date():
    from datetime import datetime
    from app.claim import get_ist_timezone, parse_accident_datetime

    # Fixed reference date: Sunday, 13 December 2026 in Asia/Kolkata
    ref = datetime(2026, 12, 13, 17, 0, tzinfo=get_ist_timezone())

    # Explicit historical & formatted dates
    r = parse_accident_datetime("5th January 2024, 3 PM in the evening.", "incident_datetime", reference_dt=ref)
    assert r["accident_date"] == "2024-01-05"
    assert r["accident_time"] == "15:00"
    assert r["date_is_relative"] is False
    assert r["time_is_approximate"] is False
    assert r["timezone"] == "Asia/Kolkata"

    r_mdy = parse_accident_datetime("January 5, 2024 at 3 PM", "incident_datetime", reference_dt=ref)
    assert r_mdy["accident_date"] == "2024-01-05" and r_mdy["accident_time"] == "15:00"

    r_iso = parse_accident_datetime("2024-01-05", "incident_datetime", reference_dt=ref)
    assert r_iso["accident_date"] == "2024-01-05" and r_iso["status"] == "needs_time"

    r_dmy = parse_accident_datetime("05/01/2024 at 3 PM", "incident_datetime", reference_dt=ref)
    assert r_dmy["accident_date"] == "2024-01-05" and r_dmy["accident_time"] == "15:00"

    # Relative dates resolved against 2026-12-13
    for expr, exp_date, exp_time, exp_approx in [
        ("Today at 5 PM", "2026-12-13", "17:00", False),
        ("Yesterday at 3 PM", "2026-12-12", "15:00", False),
        ("Day before yesterday at 9:40 AM", "2026-12-11", "09:40", False),
        ("10 days ago at 9:30 AM", "2026-12-03", "09:30", False),
        ("2 days ago around 8 PM", "2026-12-11", "20:00", True),
        ("1 week ago at 4 PM", "2026-12-06", "16:00", False),
        ("Two weeks ago around 3 in the afternoon", "2026-11-29", "15:00", True),
        ("Last Sunday at 4 PM", "2026-12-06", "16:00", False),
        ("Last Monday at 9 AM", "2026-12-07", "09:00", False),
        ("Last Friday at 6 PM", "2026-12-11", "18:00", False),
    ]:
        got = parse_accident_datetime(expr, "incident_datetime", reference_dt=ref)
        assert got["accident_date"] == exp_date, (expr, got)
        assert got["accident_time"] == exp_time, (expr, got)
        assert got["time_is_approximate"] is exp_approx, (expr, got)
        assert got["date_is_relative"] is True, (expr, got)

    # Partial time only & partial date only
    r_time_only = parse_accident_datetime("Around 9:40 in the morning", "incident_datetime", reference_dt=ref)
    assert r_time_only["accident_date"] is None
    assert r_time_only["accident_time"] == "09:40"
    assert r_time_only["time_is_approximate"] is True
    assert r_time_only["status"] == "needs_date"

    r_date_only = parse_accident_datetime("5th January 2024", "incident_datetime", reference_dt=ref)
    assert r_date_only["accident_date"] == "2024-01-05"
    assert r_date_only["accident_time"] is None
    assert r_date_only["status"] == "needs_time"

    r_yest_eve = parse_accident_datetime("Yesterday evening", "incident_datetime", reference_dt=ref)
    assert r_yest_eve["accident_date"] == "2026-12-12"
    assert r_yest_eve["accident_time"] is None
    assert r_yest_eve["time_period"] == "evening"
    assert r_yest_eve["status"] == "needs_time"

    # Unambiguous vs ambiguous yearless Month+Day
    r_dec15 = parse_accident_datetime("On the 15th of December", "incident_datetime", reference_dt=ref)
    assert r_dec15["accident_date"] == "2025-12-15"  # 2026-12-15 is future on Dec 13, 2026
    r_jan5 = parse_accident_datetime("January 5th", "incident_datetime", reference_dt=ref)
    assert r_jan5["accident_date"] is None and r_jan5["status"] == "ambiguous_year"

    # Broad expressions must never invent a specific day
    for broad in ("Last month", "Around the beginning of January", "Last weekend"):
        rb = parse_accident_datetime(broad, "incident_datetime", reference_dt=ref)
        assert rb["accident_date"] is None and rb["status"] == "broad_date", (broad, rb)

    # Natural time phrasings + coarse periods + contradictory time
    assert parse_accident_datetime("Around midnight", "incident_datetime", reference_dt=ref)["accident_time"] == "00:00"
    assert parse_accident_datetime("Around half past three afternoon", "incident_datetime", reference_dt=ref)["accident_time"] == "15:30"
    assert parse_accident_datetime("Quarter past five evening", "incident_datetime", reference_dt=ref)["accident_time"] == "17:15"
    assert parse_accident_datetime("10 minutes past 4 pm", "incident_datetime", reference_dt=ref)["accident_time"] == "16:10"
    r_early = parse_accident_datetime("Early morning", "incident_datetime", reference_dt=ref)
    assert r_early["accident_time"] is None and r_early["time_period"] == "early morning"
    r_late = parse_accident_datetime("Late evening", "incident_datetime", reference_dt=ref)
    assert r_late["accident_time"] is None and r_late["time_period"] == "late evening"
    r_contra = parse_accident_datetime("3 AM in the afternoon", "incident_datetime", reference_dt=ref)
    assert r_contra["accident_time"] is None and r_contra["status"] == "contradictory_time"


def test_multilingual_datetime_and_multi_turn_clarification_flow(monkeypatch, tmp_path):
    from datetime import datetime
    from app.claim import get_ist_timezone, parse_accident_datetime
    import app.main as main

    ref = datetime(2026, 12, 13, 17, 0, tzinfo=get_ist_timezone())
    monkeypatch.setattr(main.gnani, "API_KEY", "")
    monkeypatch.setenv("CLAIM_DB_PATH", str(tmp_path / "dt_claims.db"))

    # Multilingual Hinglish & Malayalam natural dates
    r_hi = parse_accident_datetime("do din pehle subah nau baje", "incident_datetime", reference_dt=ref)
    assert r_hi["accident_date"] == "2026-12-11" and r_hi["accident_time"] == "09:00"
    r_hi_wk = parse_accident_datetime("ek hafte pehle shaam chaar baje", "incident_datetime", reference_dt=ref)
    assert r_hi_wk["accident_date"] == "2026-12-06" and r_hi_wk["accident_time"] == "16:00"
    r_ml = parse_accident_datetime("innale ravile 9 mani", "incident_datetime", reference_dt=ref)
    assert r_ml["accident_date"] == "2026-12-12" and r_ml["accident_time"] == "09:00"

    # 1) Historical date accepted on turn 1 without overwriting by today's date + asks for time
    c = Claim()
    for t in ("no one is hurt", "POL123456", "KA05MK4321"):
        main.process_utterance(c, t, reference_dt=ref)
    r_date = main.process_utterance(c, "5th January 2024", reference_dt=ref)
    assert c.accident_date == "2024-01-05"
    assert c.fields["incident_datetime"] is None  # time still missing
    assert "time" in r_date["agent_text"].lower()
    main.process_utterance(c, "3 PM in the evening", reference_dt=ref)
    assert c.accident_date == "2024-01-05"
    assert c.accident_time == "15:00"
    assert "5th January 2024" in c.read_back()
    assert "3:00 PM" in c.read_back()

    # 2) Time-only -> preserves approx time, asks for date -> merges 10 days ago cleanly
    c2 = Claim()
    for t in ("no one is hurt", "POL123456", "KA05MK4321"):
        main.process_utterance(c2, t, reference_dt=ref)
    rt = main.process_utterance(c2, "Around 9:40 in the morning", reference_dt=ref)
    assert c2.accident_time == "09:40"
    assert c2.fields["incident_datetime"] is None
    assert "date" in rt["agent_text"].lower()
    main.process_utterance(c2, "10 days ago", reference_dt=ref)
    assert c2.accident_date == "2026-12-03"
    assert c2.accident_time == "09:40"
    assert "3rd December 2026, at approximately 9:40 AM" in c2.read_back()

    # 3) Ambiguous year clarification -> "last year" resolves 2025-01-05 cleanly
    c3 = Claim()
    for t in ("no one is hurt", "POL123456", "KA05MK4321"):
        main.process_utterance(c3, t, reference_dt=ref)
    ra = main.process_utterance(c3, "January 5th around 4 PM", reference_dt=ref)
    assert c3.accident_date is None and "2026" in ra["agent_text"] and "2025" in ra["agent_text"]
    main.process_utterance(c3, "last year", reference_dt=ref)
    assert c3.accident_date == "2025-01-05" and c3.accident_time == "16:00"

    # 4) Contradictory time clarification + yesterday evening + skip exact clock time
    c4 = Claim()
    for t in ("no one is hurt", "POL123456", "KA05MK4321"):
        main.process_utterance(c4, t, reference_dt=ref)
    rc = main.process_utterance(c4, "Yesterday, 3 AM in the afternoon", reference_dt=ref)
    assert c4.accident_time is None and ("3:00 am or 3:00 pm" in rc["agent_text"].lower() or "morning" in rc["agent_text"].lower())
    ry = main.process_utterance(c4, "Yesterday evening", reference_dt=ref)
    assert c4.accident_date == "2026-12-12"
    assert "time" in ry["agent_text"].lower()
    # Caller doesn't remember exact clock time -> keep date + evening approx without inventing a time
    main.process_utterance(c4, "I don't remember the exact time", reference_dt=ref)
    assert c4.accident_date == "2026-12-12"
    assert c4.accident_time is None
    assert "evening" in (c4.fields["incident_datetime"] or "").lower()


def test_third_party_no_yes_two_step_invalid_and_skip(monkeypatch):
    """Tests 1, 2, invalid third-party plate handling, and third-party skip."""
    from datetime import datetime
    from app.claim import get_ist_timezone

    main = _process(monkeypatch)
    ref = datetime(2026, 12, 13, 18, 0, tzinfo=get_ist_timezone())

    # TEST 1: Third-party involvement = No -> skips third-party vehicle ask
    c_no = Claim()
    for t in (
        "No one is hurt.",
        "POL123456.",
        "KA05MK4321.",
        "Yesterday around 9:40 AM.",
        "Near the signal.",
        "The mudguard and headlight.",
        "No.",
    ):
        r = main.process_utterance(c_no, t, reference_dt=ref)
    assert c_no.third_party_involved is False
    assert c_no.third_party_vehicle_registration is None
    assert c_no.fields["third_party"] == "No"
    assert "third_party_vehicle_registration" not in c_no.missing()
    assert "confirm your policy number" in r["agent_text"].lower()

    # TEST 2: Third-party involvement = Yes -> asks for other vehicle registration number
    c_yes = Claim()
    for t in (
        "No one is hurt.",
        "POL123456.",
        "KA05MK4321.",
        "Yesterday around 9:40 AM.",
        "Near the signal.",
        "The mudguard and headlight.",
    ):
        main.process_utterance(c_yes, t, reference_dt=ref)
    assert c_yes.pending_field() == "third_party"
    r_yes = main.process_utterance(c_yes, "Yes.", reference_dt=ref)
    assert c_yes.third_party_involved is True
    assert c_yes.pending_field() == "third_party_vehicle_registration"
    assert "registration number of the other vehicle" in r_yes["agent_text"].lower()

    # Invalid/ambiguous third-party plate -> targeted retry without advancing or touching own IDs
    r_bad = main.process_utterance(c_yes, "maybe 123", reference_dt=ref)
    assert c_yes.third_party_vehicle_registration is None
    assert "other vehicle's registration number" in r_bad["agent_text"].lower()
    assert c_yes.fields["vehicle_number"] == "KA 05 MK 4321"

    # Valid synthetic third-party plate -> stores cleanly without overwriting policyholder vehicle
    r_tp = main.process_utterance(c_yes, "KA05AB1234.", reference_dt=ref)
    assert c_yes.third_party_involved is True
    assert c_yes.third_party_vehicle_registration == "KA 05 AB 1234"
    assert c_yes.third_party_vehicle_registration_confirmed is False
    assert c_yes.fields["vehicle_number"] == "KA 05 MK 4321"
    assert c_yes.fields["policy_number"] == "POL123456"
    assert "KA 05 AB 1234" in r_tp["agent_text"]
    assert "is that correct" in r_tp["agent_text"].lower()

    # Skipping third-party registration ("I don't know") does not stall the flow
    c_skip = Claim()
    for t in (
        "No one is hurt.",
        "POL123456.",
        "KA05MK4321.",
        "Yesterday around 9:40 AM.",
        "Near the signal.",
        "The mudguard and headlight.",
        "Yes.",
    ):
        main.process_utterance(c_skip, t, reference_dt=ref)
    r_sk = main.process_utterance(c_skip, "I don't know", reference_dt=ref)
    assert c_skip.third_party_involved is True
    assert c_skip.third_party_vehicle_skipped is True
    assert not c_skip.missing()
    assert "confirm your policy number" in r_sk["agent_text"].lower()


def test_third_party_confirmation_correction_and_isolation(monkeypatch):
    """Tests 3, 4, 5: confirmation, rejection/correction, and strict field isolation."""
    from unittest.mock import patch
    import app.main as main_mod
    from datetime import datetime
    from app.claim import get_ist_timezone

    main = _process(monkeypatch)
    ref = datetime(2026, 12, 13, 18, 0, tzinfo=get_ist_timezone())
    c = Claim()
    for t in (
        "No one is hurt.",
        "POL123456.",
        "KA05MK4321.",
        "Yesterday around 9:40 AM.",
        "Near the signal.",
        "The mudguard and headlight.",
        "Yes.",
        "KA05AB1234.",
    ):
        main.process_utterance(c, t, reference_dt=ref)

    # TEST 4a: Reject confirmation with bare "No" -> re-asks third-party vehicle cleanly
    r_rej = main.process_utterance(c, "No.", reference_dt=ref)
    assert c.third_party_vehicle_registration is None
    assert c.third_party_vehicle_registration_confirmed is False
    assert c.pending_field() == "third_party_vehicle_registration"
    assert "registration number of the other vehicle" in r_rej["agent_text"].lower()
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"

    # TEST 4b: Re-enter and replace via direct correction "No, KA05AC9999"
    main.process_utterance(c, "KA05AB1234.", reference_dt=ref)
    r_fix = main.process_utterance(c, "No, KA05AC9999", reference_dt=ref)
    assert c.third_party_vehicle_registration == "KA 05 AC 9999"
    assert c.fields["vehicle_number"] == "KA 05 MK 4321"
    assert c.fields["policy_number"] == "POL123456"
    assert "KA 05 AC 9999" in r_fix["agent_text"]

    # TEST 3: Confirm third-party vehicle -> moves to remaining unconfirmed policyholder IDs
    r_conf = main.process_utterance(c, "Yes.", reference_dt=ref)
    assert c.third_party_vehicle_registration_confirmed is True
    assert "third_party_vehicle_registration" in c.confirmed_ids
    assert "confirm your policy number" in r_conf["agent_text"].lower()

    # TEST 5: Even if Evon mistakenly emits vehicle_number/policy_number on third_party turn,
    # own vehicle & policy remain untouched and third-party plate is stored in its own field.
    monkeypatch.setattr(main_mod.gnani, "API_KEY", "test-fake-key")
    c_iso = Claim()
    for t_key, t_val in (
        ("anyone_hurt", False),
        ("policy_number", "POL123456"),
        ("vehicle_number", "KA 05 MK 4321"),
        ("incident_datetime", "12 December 2026, 09:40"),
        ("location", "Near the signal"),
    ):
        c_iso.fields[t_key] = t_val
    c_iso.fields["damaged_parts"] = ["mudguard", "headlight"]
    c_iso.fields["third_party"] = "Yes"
    c_iso.third_party_involved = True
    c_iso.confirmed_ids.update({"policy_number", "vehicle_number"})
    with patch.object(
        main_mod.gnani,
        "analyze_turn",
        return_value={
            "intent": "ANSWER_PROVIDED",
            "fields": {"vehicle_number": "KA05AB1234", "policy_number": "KA05AB1234"},
            "reply": "Got it.",
        },
    ):
        main_mod.process_utterance(c_iso, "the other car was KA05AB1234", reference_dt=ref)
    assert c_iso.fields["policy_number"] == "POL123456"
    assert c_iso.fields["vehicle_number"] == "KA 05 MK 4321"
    assert c_iso.third_party_vehicle_registration == "KA 05 AB 1234"


def test_third_party_resilience_and_section10_end_to_end_scenario(monkeypatch, tmp_path):
    """Tests 6, 7, 8, 9, 10 + full Section 10 verification scenario via API."""
    from pathlib import Path
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    import app.main as main_mod

    monkeypatch.setattr(main_mod.gnani, "API_KEY", "")
    monkeypatch.setenv("CLAIM_DB_PATH", str(tmp_path / "tp_claims.db"))
    main_mod.sessions.clear()

    client = TestClient(main_mod.app)
    s = client.post("/api/session").json()
    sid = s["session_id"]
    state = s["claim"]

    def send(msg: str, target_field: str | None = None):
        payload = {"session_id": sid, "text": msg, "language": "en-IN", "claim_state": state}
        if target_field:
            payload["target_field"] = target_field
        res = client.post("/api/turn/text", json=payload)
        assert res.status_code == 200
        data = res.json()
        return data

    # Reproduce exact Section 10 conversation step-by-step
    # 1. Safety -> 2. Policy -> 3. Own Vehicle -> 4. DateTime -> 5. Location -> 6. Damage -> 7. Third Party Yes -> 8. Other Plate
    turns = [
        ("No one is hurt.", "policy_number"),
        ("POL123456.", "vehicle_number"),
        ("KA05MK4321.", "incident_datetime"),
        ("Yesterday around 9:40 AM.", "location"),
        ("Near the signal.", "damaged_parts"),
        ("The mudguard and headlight.", "third_party"),
    ]
    for utterance, expected_next in turns:
        res = send(utterance)
        state = res["claim"]
        assert state["missing"][0] == expected_next

    # User says "Yes." to third party -> must transition to third_party_vehicle_registration
    r_tp_yes = send("Yes.")
    state = r_tp_yes["claim"]
    assert state["third_party_involved"] is True
    assert state["missing"][0] == "third_party_vehicle_registration"
    assert "registration number of the other vehicle" in r_tp_yes["agent_text"].lower()

    # TEST 6: Final required field collected ("KA05AB1234.") -> does not freeze, asks confirmation
    r_tp_plate = send("KA05AB1234.")
    state = r_tp_plate["claim"]
    assert state["third_party_vehicle_registration"] == "KA 05 AB 1234"
    assert state["fields"]["vehicle_number"] == "KA 05 MK 4321"
    assert state["fields"]["policy_number"] == "POL123456"
    assert "KA 05 AB 1234" in r_tp_plate["agent_text"]
    assert "is that correct" in r_tp_plate["agent_text"].lower()

    # User confirms third-party plate -> moves to policy confirmation
    r_conf1 = send("Yes.")
    state = r_conf1["claim"]
    assert state["third_party_vehicle_registration_confirmed"] is True

    # Confirm policy & own vehicle -> reaches claim read-back
    r_conf2 = send("Yes.")
    state = r_conf2["claim"]
    r_conf3 = send("Yes.")
    state = r_conf3["claim"]
    assert r_conf3["ready_to_submit"] is True
    assert "Here is your claim" in r_conf3["agent_text"]
    assert "K, A, 0, 5, A, B, 1, 2, 3, 4" in r_conf3["agent_text"]

    # Voice correction of third-party plate at read-back still works & requires re-confirm
    r_corr = send("KA05CD5678", target_field="third_party_vehicle_registration")
    state = r_corr["claim"]
    assert state["third_party_vehicle_registration"] == "KA 05 CD 5678"
    assert state["fields"]["vehicle_number"] == "KA 05 MK 4321"
    r_reconf = send("Yes.")
    state = r_reconf["claim"]
    assert r_reconf["ready_to_submit"] is True

    # TEST 7: TTS endpoint failure returns 502/503 without breaking text flow or frontend safety
    monkeypatch.setattr(main_mod.gnani, "API_KEY", "fake-live-key")
    with patch.object(main_mod.gnani, "synthesize", side_effect=RuntimeError("timbre timeout")):
        tts_res = client.post("/api/tts", json={"text": "Hello", "language": "en-IN"})
        assert tts_res.status_code == 502

    # TEST 8 & TEST 9: Evon timeout/network error falls back safely without losing claim_state
    with patch.object(main_mod.gnani, "analyze_turn", side_effect=TimeoutError("evon timeout")):
        r_fallback = send("Near the signal", target_field="location")
        assert r_fallback["claim"]["fields"]["location"] == "Near the signal"
        assert r_fallback["claim"]["third_party_vehicle_registration"] == "KA 05 CD 5678"
        state = r_fallback["claim"]
    monkeypatch.setattr(main_mod.gnani, "API_KEY", "")

    # TEST 10: Complete final submission & verify stored claim integrity
    r_sub = send("submit")
    assert r_sub["claim"]["completed"] is True
    ref_id = r_sub["claim"]["reference"]
    assert ref_id.startswith("CLM-")
    assert r_sub["storage"]["persisted"] is True

    fetched = client.get(f"/api/claim/{ref_id}").json()
    assert fetched["fields"]["policy_number"] == "POL123456"
    assert fetched["fields"]["vehicle_number"] == "KA 05 MK 4321"
    assert fetched["third_party_involved"] is True
    assert fetched["third_party_vehicle_registration"] == "KA 05 CD 5678"
    assert fetched["third_party_vehicle_registration_confirmed"] is True

    # Verify frontend JS explicitly includes third_party_vehicle_registration confirmation label & fetch timeouts
    app_js = Path("static/app.js").read_text(encoding="utf-8")
    assert "third_party_vehicle_registration" in app_js
    assert "fetchWithTimeout" in app_js
    assert "uk === 'third_party_vehicle_registration'" in app_js


def test_multilingual_english_and_malayalam_date_parsing():
    """English, Malayalam script/translit/numerals, Month+Year, leap years, and invalid dates."""
    from datetime import datetime
    from app.claim import get_ist_timezone, parse_accident_datetime

    # Fixed reference date: Sunday, 13 December 2026 in Asia/Kolkata
    ref = datetime(2026, 12, 13, 17, 0, tzinfo=get_ist_timezone())

    # --- English date tests ---
    for expr in ("5 January 2024", "January 5, 2024", "5th January 2024"):
        r = parse_accident_datetime(expr, "incident_datetime", reference_dt=ref)
        assert r["accident_date"] == "2024-01-05", (expr, r)
        assert r["date_components"] == {"year": 2024, "month": 1, "month_name": "January", "day": 5}

    # Month + Year without day retains month & year and resolves follow-up day
    r_my = parse_accident_datetime("January 2024", "incident_datetime", reference_dt=ref)
    assert r_my["accident_date"] is None
    assert r_my["status"] == "broad_date"
    assert r_my["partial_month"] == 1 and r_my["partial_year"] == 2024
    r_my_follow = parse_accident_datetime("5th", "incident_datetime", reference_dt=ref, prior_partial=r_my)
    assert r_my_follow["accident_date"] == "2024-01-05"

    # Yearless date ("January 5") asks ambiguous year vs ref=2026-12-13
    r_noyr = parse_accident_datetime("January 5", "incident_datetime", reference_dt=ref)
    assert r_noyr["status"] == "ambiguous_year"

    # Invalid calendar dates & leap-year validation
    for bad in ("32 January 2024", "29 February 2023", "31 April 2024", "32 ജനുവരി 2024"):
        rb = parse_accident_datetime(bad, "incident_datetime", reference_dt=ref)
        assert rb["accident_date"] is None
        assert rb["status"] == "invalid_date", (bad, rb)
    r_leap = parse_accident_datetime("29 February 2024", "incident_datetime", reference_dt=ref)
    assert r_leap["accident_date"] == "2024-02-29"

    # --- Malayalam date tests (script, inflections, YMD, mixed EN+ML, translit, ML numerals) ---
    ml_cases = [
        ("അപകടം ജനുവരി 5, 2024-ന് ആയിരുന്നു", "2024-01-05", None),
        ("2024 ജനുവരി 5 വൈകുന്നേരം 5 മണിക്ക്", "2024-01-05", "17:00"),
        ("അപകടം January 5, 2024 വൈകുന്നേരം 5 മണിക്ക്", "2024-01-05", "17:00"),
        ("5 janavari 2024 evening 5 mani", "2024-01-05", "17:00"),
        ("ജനുവരി ൫, ൨൦൨൪", "2024-01-05", None),
        ("ഫെബ്രുവരി 29, 2024 രാവിലെ 9:30", "2024-02-29", "09:30"),
    ]
    for txt, exp_d, exp_t in ml_cases:
        rm = parse_accident_datetime(txt, "incident_datetime", reference_dt=ref, language="ml-IN")
        assert rm["accident_date"] == exp_d, (txt, rm)
        assert rm["accident_time"] == exp_t, (txt, rm)
        assert rm["original_transcript"] == txt
        assert rm["accident_date"].isascii()

    # Malayalam Month + Year ("ജനുവരി 2024")
    r_ml_my = parse_accident_datetime("ജനുവരി 2024-ൽ ആണ് നടന്നത്", "incident_datetime", reference_dt=ref, language="ml-IN")
    assert r_ml_my["status"] == "broad_date"
    assert r_ml_my["partial_month"] == 1 and r_ml_my["partial_year"] == 2024
    assert "2024 ജനുവരി" in r_ml_my["clarification"]
    r_ml_day = parse_accident_datetime("5-ന്", "incident_datetime", reference_dt=ref, prior_partial=r_ml_my, language="ml-IN")
    assert r_ml_day["accident_date"] == "2024-01-05"

    # Malayalam time expressions (including half-past & approximate)
    assert parse_accident_datetime("വൈകുന്നേരം 5 മണിക്ക്", reference_dt=ref, language="ml-IN")["accident_time"] == "17:00"
    assert parse_accident_datetime("രാവിലെ 09:30", reference_dt=ref, language="ml-IN")["accident_time"] == "09:30"
    assert parse_accident_datetime("വൈകുന്നേരം അഞ്ചരയ്ക്ക്", reference_dt=ref, language="ml-IN")["accident_time"] == "17:30"
    r_ml_appx = parse_accident_datetime("ഏകദേശം 5 മണിക്ക്", reference_dt=ref, language="ml-IN")
    assert r_ml_appx["accident_time"] == "05:00" and r_ml_appx["time_is_approximate"] is True
    assert parse_accident_datetime("half past five in the evening", reference_dt=ref)["accident_time"] == "17:30"

    # Malayalam relative dates (deterministic against 2026-12-13)
    assert parse_accident_datetime("ഇന്ന്", reference_dt=ref, language="ml-IN")["accident_date"] == "2026-12-13"
    r_ml_yest = parse_accident_datetime("ഇന്നലെ വൈകുന്നേരം 5 മണിക്ക്", reference_dt=ref, language="ml-IN")
    assert r_ml_yest["accident_date"] == "2026-12-12" and r_ml_yest["accident_time"] == "17:00"
    assert parse_accident_datetime("10 ദിവസം മുമ്പ്", reference_dt=ref, language="ml-IN")["accident_date"] == "2026-12-03"
    assert parse_accident_datetime("കഴിഞ്ഞ ഞായറാഴ്ച", reference_dt=ref, language="ml-IN")["accident_date"] == "2026-12-06"


def test_all_ui_languages_month_normalization_and_all_malayalam_months():
    """Verify month normalization across all 12 Malayalam months and all 10 UI languages."""
    from datetime import datetime
    from app.claim import get_ist_timezone, parse_accident_datetime

    ref = datetime(2026, 12, 13, 17, 0, tzinfo=get_ist_timezone())
    all_ml_months = [
        ("ജനുവരി", 1), ("ഫെബ്രുവരി", 2), ("മാർച്ച്", 3), ("ഏപ്രിൽ", 4),
        ("മേയ്", 5), ("ജൂൺ", 6), ("ജൂലൈ", 7), ("ഓഗസ്റ്റ്", 8),
        ("സെപ്റ്റംബർ", 9), ("ഒക്ടോബർ", 10), ("നവംബർ", 11), ("ഡിസംബർ", 12),
    ]
    for ml_mon, m_num in all_ml_months:
        res = parse_accident_datetime(f"5 {ml_mon} 2024", reference_dt=ref, language="ml-IN")
        assert res["accident_date"] == f"2024-{m_num:02d}-05", (ml_mon, res)

    other_lang_samples = [
        ("hi-IN", "5 जनवरी 2024 शाम 5 बजे", "2024-01-05", "17:00"),
        ("kn-IN", "5 ಜನವರಿ 2024", "2024-01-05", None),
        ("ta-IN", "5 ஜனவரி 2024", "2024-01-05", None),
        ("te-IN", "5 జనవరి 2024", "2024-01-05", None),
        ("bn-IN", "5 জানুয়ারি 2024", "2024-01-05", None),
        ("gu-IN", "5 જાન્યુઆરી 2024", "2024-01-05", None),
        ("mr-IN", "5 जानेवारी 2024", "2024-01-05", None),
        ("pa-IN", "5 ਜਨਵਰੀ 2024", "2024-01-05", None),
    ]
    for lang, text, exp_d, exp_t in other_lang_samples:
        r = parse_accident_datetime(text, reference_dt=ref, language=lang)
        assert r["accident_date"] == exp_d, (lang, text, r)
        assert r["accident_time"] == exp_t, (lang, text, r)


def test_end_to_end_malayalam_and_english_date_collection_submission(monkeypatch, tmp_path):
    """End-to-end API flow in Malayalam (ml-IN) and English preserving year, ISO storage, language, & serverless state."""
    from datetime import datetime
    from fastapi.testclient import TestClient
    from app.claim import get_ist_timezone
    import app.main as main_mod

    monkeypatch.setattr(main_mod.gnani, "API_KEY", "")
    monkeypatch.setenv("CLAIM_DB_PATH", str(tmp_path / "ml_date_claims.db"))
    main_mod.sessions.clear()

    client = TestClient(main_mod.app)

    # 1) Full Malayalam interaction flow
    s_ml = client.post("/api/session").json()
    sid_ml = s_ml["session_id"]
    state_ml = s_ml["claim"]

    def send_ml(msg: str, target_field: str | None = None):
        payload = {"session_id": sid_ml, "text": msg, "language": "ml-IN", "claim_state": state_ml}
        if target_field:
            payload["target_field"] = target_field
        res = client.post("/api/turn/text", json=payload)
        assert res.status_code == 200
        return res.json()

    # Safety + Policy + Own Vehicle -> asks accident date in Malayalam
    r1 = send_ml("ഇല്ല")
    state_ml = r1["claim"]
    assert "പോളിസി നമ്പർ" in r1["agent_text"]

    r2 = send_ml("POL123456")
    state_ml = r2["claim"]
    assert state_ml["fields"]["policy_number"] == "POL123456"
    assert "വാഹനത്തിന്റെ രജിസ്ട്രേഷൻ നമ്പർ" in r2["agent_text"]

    r3 = send_ml("KL 07 AB 1234")
    state_ml = r3["claim"]
    assert state_ml["fields"]["vehicle_number"] == "KL 07 AB 1234"
    assert "അപകടം എന്നാണ് നടന്നത്" in r3["agent_text"]  # Malayalam prompt!

    # Date-only in Malayalam with explicit year ("2024 ജനുവരി 5"):
    # Stores canonical ISO "2024-01-05", reads back in Malayalam with year 2024, asks ONLY for time
    r4 = send_ml("2024 ജനുവരി 5")
    state_ml = r4["claim"]
    assert state_ml["accident_date"] == "2024-01-05"
    assert state_ml["fields"]["incident_datetime"] is None  # waiting only for time
    assert "2024 ജനുവരി 5" in r4["agent_text"]
    assert "എത്ര മണിക്കാണ്" in r4["agent_text"]

    # Caller confirms date in Malayalam ("അതെ") without giving time yet -> preserves accident_date
    r4_conf = send_ml("അതെ")
    state_ml = r4_conf["claim"]
    assert state_ml["accident_date"] == "2024-01-05"
    assert state_ml["partial_datetime_meta"]["confirmed"] is True

    # Caller supplies Malayalam evening time -> preserves date "2024-01-05" & sets "17:00"
    r5 = send_ml("വൈകുന്നേരം 5 മണിക്ക്")
    state_ml = r5["claim"]
    assert state_ml["accident_date"] == "2024-01-05"
    assert state_ml["accident_time"] == "17:00"
    assert "2024 ജനുവരി 5" in r5["agent_text"]
    assert "അപകടം എവിടെയാണ്" in r5["agent_text"]  # Continues in Malayalam!
    # Ensure canonical English/ISO format stored in claim fields, no Malayalam script
    assert "ജനുവരി" not in state_ml["accident_date"]
    assert "2024" in state_ml["fields"]["incident_datetime"]

    # Complete remaining fields in Malayalam -> confirm IDs -> read-back in Malayalam -> submit
    state_ml = send_ml("Edappally signal")["claim"]
    state_ml = send_ml("front bumper")["claim"]
    state_ml = send_ml("No")["claim"]  # third_party = No

    # Targeted time-only correction must NOT overwrite confirmed date or other fields
    r_fix_time = send_ml("രാവിലെ 09:30", target_field="incident_datetime")
    state_ml = r_fix_time["claim"]
    assert state_ml["accident_date"] == "2024-01-05"
    assert state_ml["accident_time"] == "09:30"
    assert state_ml["fields"]["policy_number"] == "POL123456"
    assert state_ml["fields"]["vehicle_number"] == "KL 07 AB 1234"

    # Confirm policy & vehicle IDs in Malayalam -> Readback in Malayalam
    state_ml = send_ml("അതെ")["claim"]
    r_rb = send_ml("അതെ")
    state_ml = r_rb["claim"]
    assert r_rb["ready_to_submit"] is True
    assert "നിങ്ങളുടെ ക്ലെയിം വിവരങ്ങൾ" in r_rb["agent_text"]
    assert "2024 ജനുവരി 5" in r_rb["agent_text"]

    # Serverless session wipe simulation: client sends state_ml -> final submission persists canonical ISO date
    main_mod.sessions.clear()
    r_sub = client.post(
        "/api/turn/text",
        json={"session_id": sid_ml, "text": "submit", "language": "ml-IN", "claim_state": state_ml},
    ).json()
    assert r_sub["claim"]["completed"] is True
    ref_ml = r_sub["claim"]["reference"]
    rec_ml = client.get(f"/api/claim/{ref_ml}").json()
    assert rec_ml["accident_date"] == "2024-01-05"
    assert rec_ml["accident_time"] == "09:30"
    assert rec_ml["fields"]["policy_number"] == "POL123456"

    # 2) Full English verification with explicit historical year ("5 January 2024, 3 PM in the evening")
    s_en = client.post("/api/session").json()
    sid_en = s_en["session_id"]
    state_en = s_en["claim"]
    for t in ("no", "POL123456", "KA05MK4321", "5 January 2024, 3 PM in the evening", "MG Road", "bumper", "no", "yes", "yes"):
        res_en = client.post(
            "/api/turn/text",
            json={"session_id": sid_en, "text": t, "language": "en-IN", "claim_state": state_en},
        ).json()
        state_en = res_en["claim"]
    assert state_en["accident_date"] == "2024-01-05"
    assert state_en["accident_time"] == "15:00"
    r_sub_en = client.post(
        "/api/turn/text",
        json={"session_id": sid_en, "text": "submit", "language": "en-IN", "claim_state": state_en},
    ).json()
    rec_en = client.get(f"/api/claim/{r_sub_en['claim']['reference']}").json()
    assert rec_en["accident_date"] == "2024-01-05"
    assert rec_en["accident_time"] == "15:00"


def test_dhwani_brand_assets_and_harmonized_pages():
    """Verify exact DHWANI logo assets, manifest, and HTML pages serve cleanly without obsolete logos."""
    from fastapi.testclient import TestClient
    import app.main as main_mod

    client = TestClient(main_mod.app)
    for page, markers in (
        ("/", ("DHWANI", "Speak", "Drive Safe", "/static/dhwani-mark.png", "/static/dhwani-logo.png", "/static/dhwani-favicon.png", "/static/manifest.webmanifest")),
        ("/privacy", ("DHWANI", "Speak", "Drive Safe", "/static/dhwani-mark.png", "/static/dhwani-favicon.png", "/static/manifest.webmanifest")),
        ("/demo", ("DHWANI", "Speak", "Drive Safe", "/static/dhwani-mark.png", "/static/dhwani-favicon.png", "/static/manifest.webmanifest")),
    ):
        resp = client.get(page)
        assert resp.status_code == 200, page
        for m in markers:
            assert m in resp.text, (page, m)
        for stale in ("dhwani-symbol", "/static/brand/", "logo-mark.svg", "favicon.svg", "/static/logo.svg"):
            assert stale not in resp.text, (page, stale)

    for asset, content_sub, magic in (
        ("/static/dhwani-logo.png", "image/png", b"\x89PNG"),
        ("/static/dhwani-mark.png", "image/png", b"\x89PNG"),
        ("/static/dhwani-favicon.png", "image/png", b"\x89PNG"),
        ("/static/dhwani-app-icon.png", "image/png", b"\x89PNG"),
        ("/static/dhwani-logo-full.jpg", "image/jpeg", b"\xff\xd8\xff"),
    ):
        r = client.get(asset)
        assert r.status_code == 200, asset
        assert content_sub in r.headers.get("content-type", ""), (asset, r.headers.get("content-type"))
        assert r.content.startswith(magic), asset

    manifest_resp = client.get("/static/manifest.webmanifest")
    assert manifest_resp.status_code == 200
    manifest_data = manifest_resp.json()
    assert manifest_data["short_name"] == "DHWANI"
    assert any("dhwani-app-icon.png" in icon["src"] for icon in manifest_data["icons"])


def test_native_script_number_words_policy_plate_datetime():
    # Prisma returns Malayalam/Hindi script words, not romanised forms.
    assert normalize_policy_number(
        "എം എക്സ് നാല് അഞ്ച് ആറ് ഏഴ് എട്ട് ഒമ്പത്") == ("MX456789", True)
    assert normalize_vehicle_number(
        "കെ എൽ പൂജ്യം ഏഴ് എ ബി ഒന്ന് രണ്ട് മൂന്ന് നാല്") == ("KL 07 AB 1234", True)
    assert normalize_vehicle_number(
        "के ए शून्य पांच एम एक्स चार तीन दो एक") == ("KA 05 MX 4321", True)
    # Mixed English letters + Malayalam number words.
    assert normalize_vehicle_number(
        "K L പൂജ്യം ഏഴ് A B ഒന്ന് രണ്ട് മൂന്ന് നാല്") == ("KL 07 AB 1234", True)
    # Bare answers through extraction, not just normalisers.
    assert regex_extract("എം എക്സ് നാല് അഞ്ച് ആറ് ഏഴ് എട്ട് ഒമ്പത്",
                         pending_field="policy_number") == {"policy_number": "MX456789"}
    c = Claim()
    apply_extraction(c, {}, "കെ എൽ പൂജ്യം ഏഴ് എ ബി ഒന്ന് രണ്ട് മൂന്ന് നാല്",
                     pending_field="vehicle_number")
    assert c.fields["vehicle_number"] == "KL 07 AB 1234"
    # Datetime in Malayalam / Hindi script number words.
    assert regex_extract("ഇന്നലെ വൈകുന്നേരം പത്ത് മുപ്പത്",
                         pending_field="incident_datetime") == {
        "incident_datetime": "yesterday 10:30 pm"}
    assert regex_extract("कल शाम दस तीस",
                         pending_field="incident_datetime") == {
        "incident_datetime": "yesterday 10:30 pm"}
    # Other scripts: Tamil / Telugu / Kannada / Bengali / Gujarati / Punjabi.
    assert normalize_vehicle_number("K L பூஜ்ஜியம் ஏழு A B ஒன்று இரண்டு மூன்று நான்கு")[1]
    assert normalize_vehicle_number("K L సున్నా ఏడు A B ఒకటి రెండు మూడు నాలుగు")[1]
    assert normalize_vehicle_number("K L ಸೊನ್ನೆ ಏಳು A B ಒಂದು ಎರಡು ಮೂರು ನಾಲ್ಕು")[1]
    assert normalize_vehicle_number("K L শূন্য সাত A B এক দুই তিন চার")[1]
    assert normalize_vehicle_number("K L શૂન્ય સાત A B એક બે ત્રણ ચાર")[1]
    assert normalize_vehicle_number("K L ਸਿਫ਼ਰ ਸੱਤ A B ਇੱਕ ਦੋ ਤਿੰਨ ਚਾਰ")[1]


def test_spoken_year_in_words():
    """Years are spoken in words, never numerals: 'two thousand twenty
    five', 'twenty twenty five', Hindi/Malayalam/Tamil equivalents."""
    from datetime import datetime, timedelta, timezone

    from app.claim import parse_accident_datetime

    ref = datetime(2026, 12, 13, 19, 0,
                   tzinfo=timezone(timedelta(hours=5, minutes=30)))
    cases = {
        "13 December two thousand twenty five at 5 pm": "2025-12-13",
        "13 December twenty twenty five": "2025-12-13",
        "December thirteenth twenty twenty six": "2026-12-13",
        "December thirteenth, two thousand twenty five": "2025-12-13",
        "thirteen December two thousand twenty five": "2025-12-13",
        "5 January two thousand twenty five": "2025-01-05",
        "January fifth twenty twenty five": "2025-01-05",
        "13 December do hazaar pachis": "2025-12-13",
        "13 December randayirathi irupathanchu": "2025-12-13",
        "ഡിസംബർ 13 രണ്ടായിരത്തി ഇരുപത്തഞ്ച്": "2025-12-13",
        "13 दिसंबर दो हज़ार पच्चीस": "2025-12-13",
        "13 December irandayiram irubathi anju": "2025-12-13",
        "13 டிசம்பர் இரண்டாயிரத்து இருபத்தைந்து": "2025-12-13",
        "13 December nineteen ninety nine": "1999-12-13",
        "13 December two thousand and five": "2005-12-13",
        "13 December twenty oh five": "2005-12-13",
    }
    for expr, expected in cases.items():
        got = parse_accident_datetime(expr, "incident_datetime", reference_dt=ref)
        assert got["accident_date"] == expected, (expr, got)
    # Month + spoken year without day asks for the day, year retained.
    broad = parse_accident_datetime("December twenty twenty five",
                                    "incident_datetime", reference_dt=ref)
    assert broad["status"] == "broad_date"
    assert "December 2025" in (broad["clarification"] or "")
    # Times that look like year fragments are not mangled.
    t = parse_accident_datetime("today around twenty past five",
                                "incident_datetime", reference_dt=ref)
    assert t["accident_time"] == "05:20"
