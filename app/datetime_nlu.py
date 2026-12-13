"""Multilingual accident date/time normalization and localized formatting.

Separates user interaction language (Malayalam, Hindi, Kannada, Tamil, Telugu,
Bengali, Gujarati, Marathi, Punjabi, English) from canonical stored claim data
(ASCII ISO dates YYYY-MM-DD and 24-hour times HH:MM).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

# Unicode native digits across all 10 UI languages -> ASCII '0'-'9'.
NATIVE_DIGIT_MAP = str.maketrans(
    "०१२३४५६७८९"   # Devanagari (Hindi, Marathi)
    "൦൧൨൩൪൫൬൭൮൯"   # Malayalam
    "௦௧௨௩௪௫௬௭௮௯"   # Tamil
    "೦೧೨೩೪೫೬೭೮೯"   # Kannada
    "౦౧౨౩౪౫౬౭౮౯"   # Telugu
    "০১২৩৪৫৬৭৮৯"   # Bengali
    "૦૧૨૩૪૫૬૭૮૯"   # Gujarati
    "੦੧੨੩੪੫੬੭੮੯",  # Gurmukhi (Punjabi)
    "0123456789" * 8,
)

CANONICAL_MONTH_NAMES = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}

ML_MONTH_NAMES = {
    1: "ജനുവരി",
    2: "ഫെബ്രുവരി",
    3: "മാർച്ച്",
    4: "ഏപ്രിൽ",
    5: "മേയ്",
    6: "ജൂൺ",
    7: "ജൂലൈ",
    8: "ഓഗസ്റ്റ്",
    9: "സെപ്റ്റംബർ",
    10: "ഒക്ടോബർ",
    11: "നവംബർ",
    12: "ഡിസംബർ",
}

HI_MONTH_NAMES = {
    1: "जनवरी", 2: "फ़रवरी", 3: "मार्च", 4: "अप्रैल",
    5: "मई", 6: "जून", 7: "जुलाई", 8: "अगस्त",
    9: "सितंबर", 10: "अक्टूबर", 11: "नवंबर", 12: "दिसंबर",
}

# Multilingual month spellings & spoken variants -> Canonical English month.
# Ordered longest-first at compile time; Indic script entries tolerate attached
# case/postposition suffixes (e.g., ജനുവരിയിൽ, ജനുവരിക്ക്, जनवरी में).
INDIC_SCRIPT_MONTHS: list[tuple[str, int]] = [
    # Malayalam (including common STT chillu/vowel variations)
    ("ജനുവരി", 1), ("ഫെബ്രുവരി", 2), ("ഫെബ്രുവരി", 2),
    ("മാർച്ച്", 3), ("മാര്ച്ച്", 3), ("മാർച", 3), ("മാര്‍ച്ച്", 3),
    ("ഏപ്രിൽ", 4), ("ഏപ്രില്", 4), ("ഏപ്രിൾ", 4),
    ("മേയ്", 5), ("മെയ്", 5),
    ("ജൂൺ", 6), ("ജൂണ്", 6), ("ജൂൻ", 6),
    ("ജൂലൈ", 7), ("ജൂളൈ", 7), ("ജുലൈ", 7),
    ("ഓഗസ്റ്റ്", 8), ("ആഗസ്റ്റ്", 8), ("ആഗസ്ത്", 8), ("ഓഗസ്ത്", 8),
    ("സെപ്റ്റംബർ", 9), ("സെപ്റ്റംബര്", 9), ("സെപ്തംബർ", 9), ("സെപ്തംബര്", 9),
    ("ഒക്ടോബർ", 10), ("ഒക്ടോബര്", 10), ("ഒക്റ്റോബർ", 10), ("ഒക്ടോബര്", 10),
    ("നവംബർ", 11), ("നവംബര്", 11),
    ("ഡിസംബർ", 12), ("ഡിസംബര്", 12),
    # Hindi & Marathi (Devanagari)
    ("जनवरी", 1), ("जनवरि", 1), ("जानेवारी", 1),
    ("फ़रवरी", 2), ("फरवरी", 2), ("फेब्रुवारी", 2),
    ("मार्च", 3),
    ("अप्रैल", 4), ("एप्रिल", 4),
    ("मई", 5), ("मे", 5),
    ("जून", 6),
    ("जुलाई", 7), ("जुलै", 7),
    ("अगस्त", 8), ("ऑगस्ट", 8),
    ("सितंबर", 9), ("सितम्बर", 9), ("सप्टेंबर", 9),
    ("अक्टूबर", 10), ("अक्तूबर", 10), ("ऑक्टोबर", 10),
    ("नवंबर", 11), ("नवम्बर", 11), ("नोव्हेंबर", 11),
    ("दिसंबर", 12), ("दिसम्बर", 12), ("डिसेंबर", 12),
    # Kannada
    ("ಜನವರಿ", 1), ("ಫೆಬ್ರವರಿ", 2), ("ಮಾರ್ಚ್", 3), ("ಏಪ್ರಿಲ್", 4),
    ("ಮೇ", 5), ("ಜೂನ್", 6), ("ಜುಲೈ", 7), ("ಆಗಸ್ಟ್", 8),
    ("ಸೆಪ್ಟೆಂಬರ್", 9), ("ಅಕ್ಟೋಬರ್", 10), ("ನವೆಂಬರ್", 11), ("ಡಿಸೆಂಬರ್", 12),
    # Tamil
    ("ஜனவரி", 1), ("பிப்ரவரி", 2), ("மார்ச்", 3), ("ஏப்ரல்", 4),
    ("மே", 5), ("ஜூன்", 6), ("ஜூலை", 7), ("ஆகஸ்ட்", 8),
    ("செப்டம்பர்", 9), ("அக்டோபர்", 10), ("நவம்பர்", 11), ("டிசம்பர்", 12),
    # Telugu
    ("జనవరి", 1), ("ఫిబ్రవరి", 2), ("మార్చి", 3), ("ఏప్రిల్", 4),
    ("మే", 5), ("జూన్", 6), ("జూలై", 7), ("ఆగస్టు", 8),
    ("సెప్టెంబర్", 9), ("అక్టోబర్", 10), ("నవంబర్", 11), ("డిసेंबर", 12),
    # Bengali
    ("জানুয়ারি", 1), ("জানুয়ারী", 1), ("জানুয়ারি", 1),
    ("ফেব্রুয়ারি", 2), ("ফেব্রুয়ারী", 2), ("ফেব্রুয়ারি", 2),
    ("মার্চ", 3), ("এপ্রিল", 4), ("মে", 5), ("জুন", 6),
    ("জুলাই", 7), ("আগস্ট", 8), ("অগাস্ট", 8),
    ("সেপ্টেম্বর", 9), ("অক্টোবর", 10), ("নভেম্বর", 11), ("ডিসেম্বর", 12),
    # Gujarati
    ("જાન્યુઆરી", 1), ("ફેબ્રુઆરી", 2), ("માર્ચ", 3), ("એપ્રિલ", 4),
    ("મે", 5), ("જૂન", 6), ("જુલાઈ", 7), ("ઑગસ્ટ", 8), ("ઓગસ્ટ", 8),
    ("સપ્ટેમ્બર", 9), ("ઑક્ટોબર", 10), ("ઓક્ટોબર", 10), ("નવેમ્બર", 11), ("ડિસેમ્બર", 12),
    # Punjabi (Gurmukhi)
    ("ਜਨਵਰੀ", 1), ("ਫਰਵਰੀ", 2), ("ਮਾਰਚ", 3), ("ਅਪ੍ਰੈਲ", 4), ("ਅਪਰੈਲ", 4),
    ("ਮਈ", 5), ("ਜੂਨ", 6), ("ਜੁਲਾਈ", 7), ("ਅਗਸਤ", 8),
    ("ਸਤੰਬਰ", 9), ("ਅਕਤੂਬਰ", 10), ("ਨਵੰਬਰ", 11), ("ਦਸੰਬਰ", 12),
]

# Spoken Latin transliterations (Malayalam / Hindi / regional phonetics)
LATIN_TRANSLIT_MONTHS: dict[str, int] = {
    "janavari": 1, "januvari": 1, "janvari": 1,
    "februvari": 2, "phibruvari": 2, "februwari": 2, "farvari": 2, "pharvari": 2,
    "maarch": 3, "marchu": 3,
    "epril": 4, "aprail": 4, "aprilu": 4,
    "mey": 5, "mayu": 5, "mai": 5,
    "joon": 6, "junu": 6,
    "joolai": 7, "julai": 7,
    "ogast": 8, "aagast": 8, "agast": 8,
    "septambar": 9, "septembar": 9, "sitambar": 9,
    "oktobar": 10, "octobar": 10, "aktubar": 10,
    "navambar": 11, "novambar": 11,
    "disambar": 12, "decambar": 12,
}

# Precompile Indic month stems longest-first; allow attached non-space Indic suffixes
# (matras / chillus / postposition endings attached directly to the month stem).
_INDIC_MONTH_MAP = {form.replace("\u200c", "").replace("\u200d", ""): m for form, m in INDIC_SCRIPT_MONTHS}
_INDIC_MONTH_ALT = "|".join(re.escape(k) for k in sorted(_INDIC_MONTH_MAP, key=len, reverse=True))
_INDIC_MONTH_RE = re.compile(
    rf"({_INDIC_MONTH_ALT})[^\s,.;:!?0-9\-]*",
    re.UNICODE,
)

# Relative expressions, weekdays, number words & time anchors in Indic scripts
# normalized deterministically into ASCII English/romanized anchors for the date/time engine.
INDIC_PHRASE_REPLACEMENTS: list[tuple[str, str]] = [
    # Malayalam relative & weekday expressions
    ("മിനിഞ്ഞാന്ന്", " day before yesterday "),
    ("മിനിയാന്ന്", " day before yesterday "),
    ("ദിവസങ്ങൾക്ക് മുമ്പ്", " days ago "),
    ("ദിവസങ്ങൾക്ക് മുൻപ്", " days ago "),
    ("ദിവസം മുമ്പ്", " days ago "),
    ("ദിവസം മുൻപ്", " days ago "),
    ("ആഴ്ചകൾക്ക് മുമ്പ്", " weeks ago "),
    ("ആഴ്ചകൾക്ക് മുൻപ്", " weeks ago "),
    ("ഒരാഴ്ച മുമ്പ്", " 1 week ago "),
    ("ഒരാഴ്ച മുൻപ്", " 1 week ago "),
    ("ആഴ്ച മുമ്പ്", " weeks ago "),
    ("ആഴ്ച മുൻപ്", " weeks ago "),
    ("കഴിഞ്ഞ ആഴ്ച", " last week "),
    ("കഴിഞ്ഞ മാസം", " last month "),
    ("കഴിഞ്ഞ വർഷം", " last year "),
    ("കഴിഞ്ഞ കൊല്ലം", " last year "),
    ("ഈ വർഷം", " this year "),
    ("ഈ കൊല്ലം", " this year "),
    ("ഇന്നലെ", " yesterday "),
    ("ഇന്ന്", " today "),
    ("ഇന്നു", " today "),
    ("കഴിഞ്ഞ", " last "),
    ("ഞായറാഴ്ച", " sunday "), ("ഞായർ", " sunday "),
    ("തിങ്കളാഴ്ച", " monday "), ("തിങ്കൾ", " monday "),
    ("ചൊവ്വാഴ്ച", " tuesday "), ("ചൊവ്വ", " tuesday "),
    ("ബുധനാഴ്ച", " wednesday "), ("ബുധൻ", " wednesday "),
    ("വ്യാഴാഴ്ച", " thursday "), ("വ്യാഴം", " thursday "),
    ("വെള്ളിയാഴ്ച", " friday "), ("വെള്ളി", " friday "),
    ("ശനിയാഴ്ച", " saturday "), ("ശനി", " saturday "),
    # Malayalam time periods & half-hours
    ("അർദ്ധരാത്രി", " midnight "),
    ("അര്ദ്ധരാത്രി", " midnight "),
    ("പുലർച്ചെ", " early morning "),
    ("രാവിലെ", " morning "),
    ("ഉച്ചയ്ക്ക്", " afternoon "),
    ("ഉച്ചക്ക്", " afternoon "),
    ("വൈകുന്നേരം", " evening "),
    ("വൈകിട്ട്", " evening "),
    ("സന്ധ്യക്ക്", " evening "),
    ("രാത്രി", " night "),
    ("ഏകദേശം", " around "),
    ("ഏതാണ്ട്", " around "),
    ("ഒന്നര", " 1:30 "), ("രണ്ടര", " 2:30 "), ("മൂന്നര", " 3:30 "),
    ("നാലര", " 4:30 "), ("അഞ്ചര", " 5:30 "), ("ആറര", " 6:30 "),
    ("ഏഴര", " 7:30 "), ("എട്ടര", " 8:30 "), ("ഒമ്പതര", " 9:30 "),
    ("ഒൻപതര", " 9:30 "), ("പത്തര", " 10:30 "),
    ("മണിക്കാണ്", " mani "), ("മണിയോടെ", " mani around "),
    ("മണിക്ക്", " mani "), ("മണി", " mani "),
    ("തീയതി", " "), ("മാസം", " "),
    # Malayalam numbers (digits / counts)
    ("പന്ത്രണ്ട്", " 12 "), ("പതിനൊന്ന്", " 11 "), ("പത്ത്", " 10 "), ("പത്തു", " 10 "),
    ("ഒമ്പത്", " 9 "), ("ഒൻപത്", " 9 "), ("എട്ട്", " 8 "), ("എട്ടു", " 8 "),
    ("ഏഴ്", " 7 "), ("ഏഴു", " 7 "), ("ആറ്", " 6 "), ("ആറു", " 6 "),
    ("അഞ്ച്", " 5 "), ("അഞ്ചു", " 5 "), ("നാല്", " 4 "), ("നാലു", " 4 "),
    ("മൂന്ന്", " 3 "), ("മൂന്നു", " 3 "), ("രണ്ട്", " 2 "), ("രണ്ടു", " 2 "),
    ("ഒന്ന്", " 1 "), ("ഒരു", " 1 "),
    # Hindi / Devanagari time & relative cues
    ("परसों", " day before yesterday "),
    ("पिछले साल", " last year "),
    ("इस साल", " this year "),
    ("पिछले महीने", " last month "),
    ("पिछले हफ्ते", " last week "),
    ("पिछले", " last "),
    ("दिन पहले", " days ago "),
    ("हफ्ते पहले", " weeks ago "),
    ("सप्ताह पहले", " weeks ago "),
    ("आज", " today "), ("कल", " yesterday "),
    ("रविवार", " sunday "), ("सोमवार", " monday "), ("मंगलवार", " tuesday "),
    ("बुधवार", " wednesday "), ("गुरुवार", " thursday "), ("शुक्रवार", " friday "),
    ("शनिवार", " saturday "),
    ("सुबह", " morning "), ("दोपहर", " afternoon "), ("शाम", " evening "),
    ("रात", " night "), ("बजे", " baje "), ("लगभग", " around "), ("करीब", " around "),
    # Tamil / Kannada / Telugu / Bengali / Gujarati / Punjabi common today/yesterday/period anchors
    ("நேற்று", " yesterday "), ("இன்று", " today "),
    ("ನಿನ್ನೆ", " yesterday "), ("ಇಂದು", " today "),
    ("నిన్న", " yesterday "), ("ఈరోజు", " today "),
    ("গতকাল", " yesterday "), ("আজ", " today "),
    ("ગઈકાલે", " yesterday "), ("આજ", " today "),
    ("ਕੱਲ੍ਹ", " yesterday "), ("ਅੱਜ", " today "),
]

_INDIC_PHRASE_MAP = {k: v for k, v in INDIC_PHRASE_REPLACEMENTS}
_INDIC_PHRASE_ALT = "|".join(re.escape(k) for k in sorted(_INDIC_PHRASE_MAP, key=len, reverse=True))
_INDIC_SUFFIX_OPT = r"(?:ൽ|ിൽ|യിൽ|ക്കു|ക്ക്|യ്ക്ക്|ആണ്|യാണ്|ഓടെ|ത്തെ|ലെ|ക്ക്|യെ)?"
_INDIC_PHRASE_RE = re.compile(
    rf"({_INDIC_PHRASE_ALT}){_INDIC_SUFFIX_OPT}(?=\s|$|[.,!?\-])",
    re.UNICODE,
)

# Attached ordinal/case suffixes after digits in Malayalam & Indian scripts (e.g. "5-ന്", "5ന്", "5-ാം", "2024ൽ")
_DIGIT_SUFFIX_RE = re.compile(
    r"(\d+)\s*-?\s*(?:ാം\s*തീയതി|ാം|ആം|ന്|ൽ|ല്|ലെ|ത്തെ|ஆம்|ம்|ನೇ|వ|वी|वीं|वाँ|तारीख)(?=\s|$|[.,!?\-])",
    re.UNICODE,
)


def normalize_datetime_text(text: str, language: str = "indic-auto") -> dict[str, str]:
    """Normalize multilingual date/time text into an English-compatible parsing string.

    Leaves original transcript untouched. Only normalizes calendar/time tokens
    (month names, Indic digits, weekdays, relative phrases, time periods).
    """
    orig = (text or "").strip()
    if not orig:
        return {"original_transcript": "", "normalized_expression": "", "language": language}

    # 1. Strip zero-width joiners/non-joiners that split Malayalam chillus, and convert digits.
    s = orig.replace("\u200c", "").replace("\u200d", "").translate(NATIVE_DIGIT_MAP)

    # 2. Strip trailing postpositions/ordinals glued onto numbers ("5-ന്", "5ാം", "2024ൽ").
    s = _DIGIT_SUFFIX_RE.sub(r"\1 ", s)

    # 3. Map Indic script month names (plus attached case suffixes) -> Canonical English month.
    s = _INDIC_MONTH_RE.sub(
        lambda m: f" {CANONICAL_MONTH_NAMES[_INDIC_MONTH_MAP[m.group(1)]]} ",
        s,
    )

    # 4. Map Indic relative phrases, weekdays, number words & periods -> canonical ASCII.
    # For Malayalam suffixes glued onto words not caught cleanly, match stem prefixes on whitespace/boundary.
    s = _INDIC_PHRASE_RE.sub(lambda m: _INDIC_PHRASE_MAP[m.group(1)], s)

    # 5. Map Latin-transliterated Indic month variants ("janavari" -> "January").
    lat_alt = "|".join(sorted(LATIN_TRANSLIT_MONTHS, key=len, reverse=True))
    s = re.sub(
        rf"\b({lat_alt})\b",
        lambda m: CANONICAL_MONTH_NAMES[LATIN_TRANSLIT_MONTHS[m.group(1).lower()]],
        s,
        flags=re.I,
    )

    # Collapse spaces cleanly and normalize spaced punctuation like "5 , 2024" -> "5, 2024"
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;!?])", r"\1", s)
    return {
        "original_transcript": orig,
        "normalized_expression": s,
        "language": language,
    }


def format_localized_date(iso_date: str | None, lang_bucket: str = "en") -> str:
    """Format canonical ISO YYYY-MM-DD in the caller's interaction language."""
    if not iso_date:
        return ""
    try:
        dt_obj = date.fromisoformat(iso_date)
    except ValueError:
        return iso_date
    if lang_bucket == "ml":
        return f"{dt_obj.year} {ML_MONTH_NAMES[dt_obj.month]} {dt_obj.day}"
    if lang_bucket == "hi":
        return f"{dt_obj.day} {HI_MONTH_NAMES[dt_obj.month]} {dt_obj.year}"
    day = dt_obj.day
    suffix = "th" if 11 <= (day % 100) <= 13 else ["th", "st", "nd", "rd", "th"][min(day % 10, 4)]
    return f"{day}{suffix} {CANONICAL_MONTH_NAMES[dt_obj.month]} {dt_obj.year}"


def format_localized_month_year(month: int, year: int | None, lang_bucket: str = "en") -> str:
    """Format month/year phrase in the caller's interaction language."""
    if lang_bucket == "ml":
        m_txt = ML_MONTH_NAMES.get(month, CANONICAL_MONTH_NAMES[month])
        return f"{year} {m_txt}" if year else m_txt
    if lang_bucket == "hi":
        m_txt = HI_MONTH_NAMES.get(month, CANONICAL_MONTH_NAMES[month])
        return f"{m_txt} {year}" if year else m_txt
    m_txt = CANONICAL_MONTH_NAMES[month]
    return f"{m_txt} {year}" if year else m_txt


def format_localized_time(
    hhmm: str | None,
    meta: dict | None = None,
    lang_bucket: str = "en",
) -> str:
    m = meta or {}
    if hhmm and re.fullmatch(r"\d{2}:\d{2}", hhmm):
        hh, mm = map(int, hhmm.split(":"))
        h12 = hh % 12 or 12
        clock_num = f"{h12}:{mm:02d}"
        if lang_bucket == "ml":
            if hh < 12:
                per = "രാവിലെ"
            elif hh < 16:
                per = "ഉച്ചയ്ക്ക്"
            elif hh < 20:
                per = "വൈകുന്നേരം"
            else:
                per = "രാത്രി"
            approx = "ഏകദേശം " if m.get("time_is_approximate") else ""
            return f"{approx}{per} {clock_num}".strip()
        if lang_bucket == "hi":
            per = "सुबह" if hh < 12 else ("दोपहर" if hh < 16 else ("शाम" if hh < 20 else "रात"))
            approx = "लगभग " if m.get("time_is_approximate") else ""
            return f"{approx}{per} {clock_num}".strip()
        suffix = "AM" if hh < 12 else "PM"
        return (
            f"at approximately {clock_num} {suffix}"
            if m.get("time_is_approximate")
            else f"at {clock_num} {suffix}"
        )
    period = m.get("time_period")
    if period:
        if lang_bucket == "ml":
            ml_periods = {
                "early morning": "പുലർച്ചെ",
                "morning": "രാവിലെ",
                "afternoon": "ഉച്ചയ്ക്ക്",
                "evening": "വൈകുന്നേരം",
                "late evening": "രാത്രി",
                "night": "രാത്രി",
                "late night": "രാത്രി",
                "midnight": "അർദ്ധരാത്രി",
            }
            return ml_periods.get(period, period)
        return f"in the {period} (approx)"
    return ""
