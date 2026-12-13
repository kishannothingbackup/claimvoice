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
    s = replace_native_spoken_tokens(orig).translate(NATIVE_DIGIT_MAP)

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

    # 6. Spoken years / ordinal days in words -> numerals. People say
    # "two thousand twenty five", "twenty twenty five", "do hazaar pachis",
    # "randayirathi irupathanchu", "December thirteenth" -- never "2025".
    s = convert_spoken_years_and_ordinals(s)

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

# Native-script spoken number words (Prisma returns e.g. Malayalam script
# "പൂജ്യം ഏഴ്" for "zero seven", not romanised "poojyam ezhu"). Digit-by-digit
# ID spelling needs 0-9; datetime needs hours to 12 and common minute values.
NATIVE_NUMBER_WORDS: dict[str, str] = {}
for _words in [
    # Malayalam
    "പൂജ്യം0 ഒന്ന്1 ഒന്നു1 ഒരു1 രണ്ട്2 രണ്ടു2 മൂന്ന്3 മൂന്നു3 നാല്4 നാലു4 അഞ്ച്5 അഞ്ചു5 ആറ്6 ആറു6 ഏഴ്7 ഏഴു7 എട്ട്8 എട്ടു8 ഒമ്പത്9 ഒൻപത്9 ഒമ്പതു9 പത്ത്10 പത്തു10 പതിനൊന്ന്11 പന്ത്രണ്ട്12 ഇരുപത്20 മുപ്പത്30 നാല്പത്40 നാൽപ്പത്40 അമ്പത്50",
    # Hindi (Devanagari)
    "शून्य0 एक1 दो2 तीन3 चार4 पांच5 पाँच5 छह6 छः6 सात7 आठ8 नौ9 दस10 ग्यारह11 बारह12 बीस20 तीस30 चालीस40 पचास50",
    # Marathi (Devanagari)
    "दोन2 पाच5 सहा6 नऊ9 दहा10 अकरा11 बारा12 वीस20",
    # Tamil (+ colloquial)
    "பூஜ்ஜியம்0 சுழியம்0 ஒன்று1 ஒண்ணு1 இரண்டு2 ரெண்டு2 மூன்று3 மூணு3 நான்கு4 நாலு4 ஐந்து5 அஞ்சு5 ஆறு6 ஏழு7 எட்டு8 ஒன்பது9 பத்து10 பதினொன்று11 பன்னிரண்டு12 இருபது20 முப்பது30",
    # Telugu
    "సున్నా0 ఒకటి1 రెండు2 మూడు3 నాలుగు4 ఐదు5 ఆరు6 ఏడు7 ఎనిమిది8 తొమ్మిది9 పది10 పదకొండు11 పన్నెండు12 ఇరవై20 ముప్పై30",
    # Kannada
    "ಸೊನ್ನೆ0 ಒಂದು1 ಎರಡು2 ಮೂರು3 ನಾಲ್ಕು4 ಐದು5 ಆರು6 ಏಳು7 ಎಂಟು8 ಒಂಬತ್ತು9 ಹತ್ತು10 ಹನ್ನೊಂದು11 ಹನ್ನೆರಡು12 ಇಪ್ಪತ್ತು20 ಮೂವತ್ತು30",
    # Bengali
    "শূন্য0 এক1 দুই2 তিন3 চার4 পাঁচ5 ছয়6 সাত7 আট8 নয়9 দশ10 এগারো11 বারো12 বিশ20 ত্রিশ30",
    # Gujarati
    "શૂન્ય0 એક1 બે2 ત્રણ3 ચાર4 પાંચ5 છ6 સાત7 આઠ8 નવ9 દસ10 અગિયાર11 બાર12 વીસ20 ત્રીસ30",
    # Punjabi (Gurmukhi)
    "ਸਿਫ਼ਰ0 ਸੰਨਾ0 ਇੱਕ1 ਦੋ2 ਤਿੰਨ3 ਚਾਰ4 ਪੰਜ5 ਛੇ6 ਸੱਤ7 ਅੱਠ8 ਨੌਂ9 ਦਸ10 ਗਿਆਰਾਂ11 ਬਾਰਾਂ12 ਵੀਹ20 ਤੀਹ30",
]:
    for _pair in _words.split():
        _m = re.fullmatch(r"(.+?)(\d+)", _pair)
        if _m:
            NATIVE_NUMBER_WORDS[_m.group(1)] = _m.group(2)

# Native-script English letter names, for plates/policy spelled in-script
# (e.g. Malayalam "കെ എൽ" = K L, Hindi "के ए" = K A).
NATIVE_LETTER_WORDS: dict[str, str] = {}
for _pairs in [
    "എA ബിB സിC ഡിD ഇE എഫ്F ജിG എച്ച്H ഐI ജെJ കെK എൽL എംM എൻN ഒO പിP ക്യുQ ആർR എസ്S ടിT യുU വിV ഡബ്ല്യുW എക്സ്X വൈY സെഡ്Z",
    "एA बीB सीC डीD ईE एफF जीG एचH आईI जेJ केK एलL एमM एनN ओO पीP क्यूQ आरR एसS टीT यूU वीV डब्ल्यूW एक्सX वाईY ज़ेडZ जेडZ",
]:
    for _pair in _pairs.split():
        _m = re.fullmatch(r"(.+?)([A-Z])", _pair)
        if _m:
            NATIVE_LETTER_WORDS[_m.group(1)] = _m.group(2)

_NATIVE_SPOKEN_MAP = {**NATIVE_NUMBER_WORDS, **NATIVE_LETTER_WORDS}
_NATIVE_SPOKEN_RE = re.compile(
    "|".join(re.escape(k) for k in sorted(_NATIVE_SPOKEN_MAP, key=len, reverse=True))
)


def replace_native_spoken_tokens(text: str) -> str:
    """Replace native-script number/letter words with ASCII digits/letters.

    Whole-token only: a match must not be glued to other Indic letters, so
    ordinary words containing a number stem are left alone.
    """
    if not text:
        return text or ""
    s = text.replace("\u200c", "").replace("\u200d", "")

    def _sub(m: re.Match) -> str:
        before = s[m.start() - 1] if m.start() > 0 else " "
        after = s[m.end()] if m.end() < len(s) else " "
        if before.isalpha() or after.isalpha():
            return m.group(0)
        return f" {_NATIVE_SPOKEN_MAP[m.group(0)]} "

    return _NATIVE_SPOKEN_RE.sub(_sub, s)

# --- Spoken year / ordinal conversion -------------------------------------
# Number words 0-99 (romanised + native script) for year suffixes and days.
_NUM_WORDS: dict[str, int] = {}
for _spec in [
    # English
    "zero:0 oh:0 o:0 one:1 two:2 three:3 four:4 five:5 six:6 seven:7 eight:8 nine:9 ten:10 eleven:11 twelve:12 thirteen:13 fourteen:14 fifteen:15 sixteen:16 seventeen:17 eighteen:18 nineteen:19 twenty:20 thirty:30 forty:40 fifty:50 sixty:60 seventy:70 eighty:80 ninety:90",
    # Hindi / Marathi romanised
    "ek:1 do:2 don:2 teen:3 tin:3 char:4 chaar:4 paanch:5 panch:5 chhe:6 chhah:6 saat:7 aath:8 nau:9 das:10 daha:10 gyarah:11 akra:11 barah:12 bara:12 terah:13 chaudah:14 pandrah:15 pandhra:15 solah:16 sola:16 satrah:17 satra:17 atharah:18 athra:18 unnees:19 unnis:19 bees:20 vees:20 ikkees:21 ikkis:21 baees:22 bavis:22 teis:23 tevis:23 chaubees:24 chovis:24 pachis:25 pachees:25 panchvis:25 chhabbis:26 savvis:26 sattais:27 sattavis:27 atthais:28 atthavis:28 untees:29 untis:29 tees:30 iktees:31 battees:32 teintees:33 chauntees:34 paintees:35 chhattees:36 saintees:37 adtees:38 untaalees:39 chaalees:40 chalis:40 iktaalees:41 bayaalees:42 taintaalees:43 chavaalees:44 paintaalees:45 chhiyaalees:46 saintaalees:47 adtaalees:48 unchaas:49 pachaas:50 pachas:50 ikyaavan:51 baavan:52 tirpan:53 chauvan:54 pachpan:55 chhappan:56 sattaavan:57 atthaavan:58 unsath:59 saath:60 iksath:61 baasath:62 tirsath:63 chausath:64 painsath:65 chhiyaasath:66 sadsath:67 adsath:68 unhattar:69 sattar:70 ikhattar:71 bahattar:72 tihattar:73 chauhattar:74 pachhattar:75 chhihattar:76 satahattar:77 athhattar:78 unaasi:79 assi:80 ikyaasi:81 bayaasi:82 tiraasi:83 chauraasi:84 pachaasi:85 chhiyaasi:86 sataasi:87 athaasi:88 nawaasi:89 nabbe:90 navvad:90 ikyaanve:91 baanve:92 tiraanve:93 chauraanve:94 pachaanve:95 chhiyaanve:96 sataanve:97 athaanve:98 ninyaanve:99",
    # Malayalam romanised (compounds + tens)
    "onnu:1 randu:2 moonnu:3 naalu:4 nalu:4 anju:5 aaru:6 ezhu:7 ettu:8 onpathu:9 onbadu:9 pathu:10 pathinonnu:11 panthrandu:12 pathimoonnu:13 pathinaalu:14 pathinanju:15 pathinaaru:16 pathinezhu:17 pathinettu:18 pathonpathu:19 irupathu:20 irupathonnu:21 irupathirandu:22 irupathimoonnu:23 irupathinaalu:24 irupathanchu:25 irupathiyanchu:25 irupathiaaru:26 irupathiezhu:27 irupathiettu:28 irupathonpathu:29 muppathu:30 muppathonnu:31 muppathirandu:32 muppathanchu:35 nalpathu:40 nalpathanchu:45 anpathu:50 anpathanchu:55 arupathu:60 arupathanchu:65 ezhupathu:70 ezhupathanchu:75 enpathu:80 enpathanchu:85 thonnuru:90 thonnutty:90 thonnuttanchu:95 thonnuttionpathu:99",
    # Tamil romanised
    "onnu:1 rendu:2 moonu:3 naalu:4 anju:5 aaru:6 ezhu:7 ettu:8 onbadhu:9 pathu:10 padhinonnu:11 pannirendu:12 padhimoonnu:13 padhinaalu:14 padhinanju:15 padhinaaru:16 padhinezhu:17 padhinettu:18 pathonbadhu:19 irubadhu:20 irubathi:20 irupadhu:20 irubathonnu:21 irubathirendu:22 irubathimoonu:23 irubathinaalu:24 irubathainju:25 irubathiaaru:26 irubathiezhu:27 irubathiettu:28 irubathonbadhu:29 muppadhu:30 muppathi:30 naarpathu:40 aimpathu:50 arubadhu:60 ezhubadhu:70 enbadhu:80 thonnooru:90 thonnootri:90",
    # Telugu / Kannada / Bengali / Gujarati / Punjabi romanised (common)
    "okati:1 rendu:2 moodu:3 nalugu:4 aidu:5 aaru:6 edu:7 enimidi:8 tommidi:9 padi:10 padakondu:11 pannendu:12 padamoodu:13 padnaalugu:14 padaihenu:15 padaharu:16 padihedu:17 paddenimidi:18 pandommidi:19 iravai:20 iravaiokati:21 iravairedu:22 iravaimoodu:23 iravainalugu:24 iravaiaidu:25 muppai:30 nalabhai:40 yaabhai:50 aravai:60 debbhai:70 enabhai:80 tombhai:90",
    "ondu:1 eradu:2 mooru:3 nalku:4 aidu:5 aaru:6 elu:7 entu:8 ombattu:9 hattu:10 hannondu:11 hanneradu:12 hadimooru:13 hadinalku:14 hadinaidu:15 hadinaaru:16 hadinelu:17 hadinentu:18 hattombattu:19 ippattu:20 ippattondu:21 ippatteradu:22 ippattumooru:23 ippattunalku:24 ippattaidu:25 moovattu:30 nalavattu:40 aivattu:50 aravattu:60 eppattu:70 embattu:80 tombattu:90",
    "ek:1 dui:2 tin:3 char:4 panch:5 paanch:5 chhoy:6 shat:7 aat:8 noy:9 dosh:10 egaro:11 baro:12 tero:13 chouddo:14 ponero:15 sholo:16 sotero:17 atharo:18 unish:19 bish:20 ekush:21 baish:22 teish:23 chobbish:24 ponchish:25 chhabbish:26 shatash:27 atash:28 untirish:29 tirish:30 challish:40 ponchash:50 shat:60 shottor:70 ashi:80 nobboi:90",
    "ek:1 be:2 tran:3 char:4 panch:5 chha:6 saat:7 aath:8 nav:9 das:10 agiyar:11 bar:12 ter:13 chaud:14 pandar:15 sol:16 sattar:17 adhar:18 ognis:19 vees:20 ekvees:21 bavees:22 tevees:23 chovees:24 pachis:25 chhavvees:26 satyavees:27 athyavees:28 ognatris:29 tris:30 chalis:40 pachas:50 sath:60 sitter:70 ensi:80 nevu:90",
    "ikk:1 do:2 tinn:3 char:4 panj:5 chhe:6 satt:7 ath:8 nau:9 das:10 giaran:11 baran:12 teran:13 chaudan:14 pandran:15 solan:16 sataran:17 atharan:18 unni:19 veeh:20 ikki:21 bai:22 tei:23 chaubi:24 pachi:25 chhabbi:26 satai:27 athai:28 unti:29 tih:30 chali:40 panjah:50 sath:60 sattar:70 assi:80 nabbe:90",
    # Malayalam script compounds
    "പതിമൂന്ന്:13 പതിനാല്:14 പതിനഞ്ച്:15 പതിനാറ്:16 പതിനേഴ്:17 പതിനെട്ട്:18 പത്തൊമ്പത്:19 ഇരുപത്:20 ഇരുപത്തൊന്ന്:21 ഇരുപത്തിരണ്ട്:22 ഇരുപത്തിമൂന്ന്:23 ഇരുപത്തിനാല്:24 ഇരുപത്തഞ്ച്:25 ഇരുപത്തിയഞ്ച്:25 ഇരുപത്തിയാറ്:26 ഇരുപത്തിയേഴ്:27 ഇരുപത്തിയെട്ട്:28 ഇരുപത്തൊമ്പത്:29 മുപ്പത്:30 മുപ്പത്തഞ്ച്:35 നാല്പത്:40 നാൽപ്പത്:40 നാല്പത്തഞ്ച്:45 അമ്പത്:50 അമ്പത്തഞ്ച്:55 അറുപത്:60 അറുപത്തഞ്ച്:65 എഴുപത്:70 എഴുപത്തഞ്ച്:75 എൺപത്:80 എൺപത്തഞ്ച്:85 തൊണ്ണൂറ്:90 തൊണ്ണൂറ്റഞ്ച്:95 തൊണ്ണൂറ്റൊമ്പത്:99",
    # Hindi script compounds
    "तेरह:13 चौदह:14 पंद्रह:15 सोलह:16 सत्रह:17 अठारह:18 उन्नीस:19 बीस:20 इक्कीस:21 बाईस:22 तेईस:23 चौबीस:24 पच्चीस:25 छब्बीस:26 सत्ताईस:27 अट्ठाईस:28 उनतीस:29 तीस:30 चालीस:40 पचास:50 साठ:60 सत्तर:70 अस्सी:80 नब्बे:90 इक्यानवे:91 बानवे:92 तिरानवे:93 चौरानवे:94 पचानवे:95 छियानवे:96 सत्तानवे:97 अट्ठानवे:98 निन्यानवे:99",
    # Tamil script compounds
    "பதிமூன்று:13 பதினான்கு:14 பதினைந்து:15 பதினாறு:16 பதினேழு:17 பதினெட்டு:18 பத்தொன்பது:19 இருபது:20 இருபத்தொன்று:21 இருபத்திரண்டு:22 இருபத்துமூன்று:23 இருபத்துநான்கு:24 இருபத்தைந்து:25 இருபத்தாறு:26 இருபத்தேழு:27 இருபத்தெட்டு:28 இருபத்தொன்பது:29 முப்பது:30 நாற்பது:40 ஐம்பது:50 அறுபது:60 எழுபது:70 எண்பது:80 தொண்ணூறு:90 தொண்ணூற்றைந்து:95 தொண்ணூற்றொன்பது:99",
]:
    for _pair in _spec.split():
        _w, _v = _pair.rsplit(":", 1)
        _NUM_WORDS[_w] = int(_v)

_THOUSAND_WORDS = {
    "thousand", "hazaar", "hazar", "ayiram", "aayiram", "aayirathi",
    "ayirathi", "vela", "velu", "savira", "hajar", "hajaar",
    "ആയിരം", "ആയിരത്തി", "हज़ार", "हजार", "ஆயிரம்", "ஆயிரத்து",
    "వేలు", "వెయ్యి", "ಸಾವಿರ", "হাজার", "હજાર", "ਹਜ਼ਾਰ",
}
# Fused "<n> thousand" single tokens -> base year value
_FUSED_THOUSAND = {
    "randayiram": 2000, "randayirathi": 2000, "randayirathu": 2000,
    "irandayiram": 2000, "irandayirathi": 2000, "irandayirathu": 2000,
    "onnayiram": 1000, "onnayirathi": 1000,
    "രണ്ടായിരം": 2000, "രണ്ടായിരത്തി": 2000, "രണ്ടായിരത്ത്": 2000,
    "ഒരായിരം": 1000, "ഒരായിരത്തി": 1000,
    "இரண்டாயிரம்": 2000, "இரண்டாயிரத்து": 2000, "ஓராயிரம்": 1000,
}
_HUNDRED_WORDS = {"hundred", "sau", "nooru", "noor", "nuru", "shambhar"}
_ORDINALS = {
    w: i + 1 for i, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth "
        "eleventh twelfth thirteenth fourteenth fifteenth sixteenth "
        "seventeenth eighteenth nineteenth twentieth twentyfirst "
        "twentysecond twentythird twentyfourth twentyfifth twentysixth "
        "twentyseventh twentyeighth twentyninth thirtieth thirtyfirst".split()
    )
}
_MONTH_TOKEN_RE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\b", re.I)


def _num_at(tokens: list[str], i: int) -> tuple[int, int] | None:
    """Parse a 0-999 number-word sequence at tokens[i]; (value, next_i)."""
    if i >= len(tokens):
        return None
    t = tokens[i].strip(",.;:!?").lower()
    if t.isdigit():
        return int(t), i + 1
    if t not in _NUM_WORDS:
        return None
    val, j = _NUM_WORDS[t], i + 1
    # "oh five" = 05 (year suffix)
    if val == 0 and j < len(tokens):
        nxt = tokens[j].strip(",.;:!?").lower()
        if nxt in _NUM_WORDS and 1 <= _NUM_WORDS[nxt] <= 9:
            return _NUM_WORDS[nxt], j + 1
    # "<ones> hundred [and] <rest>"
    if val <= 9 and j < len(tokens) and tokens[j].strip(",.").lower() in _HUNDRED_WORDS:
        val, j = val * 100, j + 1
        if j < len(tokens) and tokens[j].lower() == "and":
            j += 1
        rest = _num_at(tokens, j)
        if rest and rest[0] < 100:
            return val + rest[0], rest[1]
        return val, j
    # tens + ones ("twenty five", "irubathi anju")
    if val >= 20 and val % 10 == 0 and j < len(tokens):
        nxt = tokens[j].strip(",.;:!?").lower()
        if nxt in _NUM_WORDS and 1 <= _NUM_WORDS[nxt] <= 9:
            return val + _NUM_WORDS[nxt], j + 1
        if nxt.isdigit() and 1 <= int(nxt) <= 9:
            return val + int(nxt), j + 1
    return val, j


def convert_spoken_years_and_ordinals(s: str) -> str:
    """'two thousand twenty five'/'twenty twenty five'/'do hazaar pachis'/
    'randayirathi irupathanchu'/script forms -> '2025'; ordinal day words
    ('December thirteenth') and day words next to a month -> numerals."""
    if not s:
        return s
    s = " ".join(s.split())  # earlier replacements leave double spaces
    # Ordinal words -> digit (day context is the only sane reading here)
    s = re.sub(
        r"\b(" + "|".join(sorted(_ORDINALS, key=len, reverse=True)) + r")\b",
        lambda m: str(_ORDINALS[m.group(1).lower()]), s, flags=re.I)
    # "twenty first" style two-token ordinals handled above via fused forms;
    # also "twenty-first" hyphenated:
    s = re.sub(r"\btwenty[-\s](first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)\b",
               lambda m: str(20 + _ORDINALS[m.group(1).lower()]), s, flags=re.I)
    s = re.sub(r"\bthirty[-\s]first\b", "31", s, flags=re.I)

    has_month = bool(_MONTH_TOKEN_RE.search(s))
    tokens = s.split(" ")
    out: list[str] = []
    i = 0
    while i < len(tokens):
        raw = tokens[i]
        t = raw.strip(",.;:!?()").lower()
        # Fused thousand: randayirathi irupathanchu -> 2025
        if t in _FUSED_THOUSAND:
            base, j = _FUSED_THOUSAND[t], i + 1
            if j < len(tokens) and tokens[j].lower() == "and":
                j += 1
            rest = _num_at(tokens, j)
            if rest and rest[0] < 1000:
                out.append(str(base + rest[0])); i = rest[1]; continue
            out.append(str(base)); i = j; continue
        # <n> thousand [and] <rest>: two thousand twenty five / do hazaar pachis
        first = _num_at(tokens, i)
        if first and 1 <= first[0] <= 9 and first[1] < len(tokens) and \
                tokens[first[1]].strip(",.").lower() in _THOUSAND_WORDS:
            base, j = first[0] * 1000, first[1] + 1
            if j < len(tokens) and tokens[j].lower() == "and":
                j += 1
            rest = _num_at(tokens, j)
            if rest and rest[0] < 1000:
                out.append(str(base + rest[0])); i = rest[1]; continue
            out.append(str(base)); i = j; continue
        # Century style: twenty twenty five / nineteen ninety nine /
        # twenty oh five. Only with date context (month present, 'year',
        # or the whole utterance is the year) so times aren't mangled.
        if t in ("nineteen", "twenty"):
            rest = _num_at(tokens, i + 1)
            whole = len([x for x in tokens if x.strip(",.;:!?")]) <= 4
            ctx = has_month or whole or "year" in s.lower() or \
                any(x.strip(",.").isdigit() and len(x.strip(",.")) <= 2
                    for x in tokens[max(0, i - 3):i])
            nxt_word = tokens[rest[1]].strip(",.").lower() if rest and rest[1] < len(tokens) else ""
            if rest and rest[0] <= 99 and ctx and nxt_word not in (
                    "past", "to", "minutes", "minute", "am", "pm", "aam"):
                century = 1900 if t == "nineteen" else 2000
                # "twenty twenty" alone = 2020 only in date context
                out.append(str(century + rest[0])); i = rest[1]; continue
        out.append(raw); i += 1
    s = " ".join(out)
    # Day word next to a month: "thirteen December" / "December thirteen"
    num_alt = "|".join(re.escape(w) for w in sorted(_NUM_WORDS, key=len, reverse=True)
                       if w.isascii() and 1 <= _NUM_WORDS[w] <= 31)
    mon = r"(january|february|march|april|may|june|july|august|september|october|november|december)"
    s = re.sub(rf"\b({num_alt})\s+{mon}\b",
               lambda m: f"{_NUM_WORDS[m.group(1).lower()]} {m.group(2)}", s, flags=re.I)
    s = re.sub(rf"\b{mon}\s+({num_alt})\b",
               lambda m: f"{m.group(1)} {_NUM_WORDS[m.group(2).lower()]}", s, flags=re.I)
    return s
