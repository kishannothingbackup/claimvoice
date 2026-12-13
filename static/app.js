/* DHWANI — Speak · Claim · Drive Safe | 7-Screen Unified Emerald & Ivory UI */
(function () {
  'use strict';

  const STORE_KEY = 'claimvoice_session_v3';
  const RECEIPTS_KEY = 'dhwani_claim_receipts_v1';
  const FIELD_ORDER = [
    'policy_number',
    'vehicle_number',
    'incident_datetime',
    'location',
    'damaged_parts',
    'third_party',
    'anyone_hurt',
  ];

  const FIELD_LABELS = {
    policy_number: 'Policy number',
    vehicle_number: 'Vehicle registration',
    incident_datetime: 'Date & time of accident',
    location: 'Accident location',
    damaged_parts: 'Damaged parts',
    third_party: 'Third-party involvement',
    third_party_vehicle_registration: 'Other vehicle registration',
    anyone_hurt: 'Anyone injured',
  };

  const MISSING_HINTS = {
    policy_number: 'Say your policy number character by character',
    vehicle_number: 'Say plate e.g. KA 05 MX 4321',
    incident_datetime: 'Say date and time, e.g. today around 4:00 pm',
    location: 'Speak nearby landmark or road',
    damaged_parts: 'Describe which parts were damaged',
    third_party: 'Say yes or no; if yes, share other vehicle plate',
    third_party_vehicle_registration: 'Say other vehicle plate e.g. KA 05 AB 1234',
    anyone_hurt: 'Confirm whether anyone is injured',
  };

  const LANG_META = {
    'indic-auto': { name: 'Auto-detect', short: 'AUTO (EN/HI)', tts: 'en-IN' },
    'en-IN': { name: 'English', short: 'EN', tts: 'en-IN' },
    'hi-IN': { name: 'हिंदी (Hindi)', short: 'HI', tts: 'hi-IN' },
    'kn-IN': { name: 'ಕನ್ನಡ (Kannada)', short: 'KN', tts: 'kn-IN' },
    'ml-IN': { name: 'മലയാളം (Malayalam)', short: 'ML', tts: 'ml-IN' },
    'ta-IN': { name: 'தமிழ் (Tamil)', short: 'TA', tts: 'ta-IN' },
    'te-IN': { name: 'తెలుగు (Telugu)', short: 'TE', tts: 'te-IN' },
    'bn-IN': { name: 'বাংলা (Bengali)', short: 'BN', tts: 'bn-IN' },
    'gu-IN': { name: 'ગુજરાતી (Gujarati)', short: 'GU', tts: 'gu-IN' },
    'mr-IN': { name: 'मराठी (Marathi)', short: 'MR', tts: 'mr-IN' },
    'pa-IN': { name: 'ਪੰਜਾਬੀ (Punjabi)', short: 'PA', tts: 'pa-IN' },
  };

  // --- Application State -----------------------------------------------------
  let sid = null;
  let lastClaim = null;
  let lastResponse = null;
  let demoMode = false;
  let busy = false;
  let voiceOn = true;
  let highContrast = false;
  let handsFree = true; // hands-free is the default mode
  let hfHeardSpeech = false;
  let hfLastLoudAt = 0;
  let selectedLang = 'indic-auto';
  let currentScreen = 'welcome';
  let langReturnScreen = 'welcome';
  let prevReadyToSubmit = false;
  let currentAudio = null;
  let currentAudioUrl = null;
  let currentTtsAbort = null;
  let playbackId = 0;
  let turnSeq = 0;
  let sessionPromise = null;
  let navBusy = false;
  let activeTargetField = null;
  let oneShotArmed = false; // next turn is a whole-claim voice note
  let typedFallbackVisible = false;

  // WebAudio WAV recording state (16kHz mono PCM WAV — Gnani Prisma compatible)
  let activeMicTarget = 'voice';
  let recCtx = null;
  let recStream = null;
  let recProc = null;
  let recPcmChunks = [];
  let recStarting = false;
  let recCancelledBeforeReady = false;
  let recReleasePending = false;
  let recStopping = false;
  let recStart = 0;
  let recInt = null;

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // --- Persistence -----------------------------------------------------------
  function saveLocalState() {
    try {
      const payload = JSON.stringify({
        sid, claim: lastClaim, lastResponse, selectedLang,
        voiceOn, highContrast, handsFree, currentScreen,
        savedAt: Date.now(),
      });
      sessionStorage.setItem(STORE_KEY, payload);
      localStorage.setItem(STORE_KEY, payload);
    } catch (_) {}
  }

  function clearLocalState() {
    try {
      sessionStorage.removeItem(STORE_KEY);
      localStorage.removeItem(STORE_KEY);
    } catch (_) {}
  }

  // --- Submitted-claim receipts (local fallback for status lookup) ----------
  // Server demo store is in-memory/serverless and can reset, so keep the
  // receipt on this device: status lookup falls back to it with a timeline.
  function normaliseRef(ref) {
    const compact = String(ref || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    let m = compact.match(/^(?:CLM)?(\d{8})$/);
    if (m) return 'CLM-' + m[1];
    m = compact.match(/^CV(\d{4})([A-Z0-9]{4})$/);
    if (m) return 'CV-' + m[1] + '-' + m[2];
    return String(ref || '').trim().toUpperCase();
  }
  function readReceipts() {
    try { return JSON.parse(localStorage.getItem(RECEIPTS_KEY) || '[]'); }
    catch (_) { return []; }
  }
  function saveReceipt(claim) {
    if (!claim || !claim.reference) return;
    try {
      const ref = normaliseRef(claim.reference);
      const receipts = readReceipts().filter((r) => normaliseRef(r.reference) !== ref);
      receipts.unshift({
        reference: ref, status: 'Submitted',
        submitted_at: new Date().toISOString(),
        vehicle_number: (claim.fields || {}).vehicle_number || null,
      });
      localStorage.setItem(RECEIPTS_KEY, JSON.stringify(receipts.slice(0, 10)));
    } catch (_) {}
  }
  function findLocalReceipt(ref) {
    const wanted = normaliseRef(ref);
    // Also honour a completed claim still in the saved session state.
    const saved = lastClaim && lastClaim.completed && lastClaim.reference
      ? [{ reference: lastClaim.reference, status: 'Submitted' }] : [];
    return readReceipts().concat(saved)
      .find((r) => normaliseRef(r.reference) === wanted) || null;
  }

  // --- Navigation ------------------------------------------------------------
  const SCREEN_IDS = ['welcome', 'language', 'emergency', 'voice', 'details', 'readback', 'submitted'];

  function showScreen(name) {
    if (!SCREEN_IDS.includes(name)) name = 'welcome';
    const changed = currentScreen !== name;
    currentScreen = name;
    if (changed) {
      stopAllAudio();
      if (name !== 'details' && name !== 'readback') {
        activeTargetField = null;
      }
    }
    SCREEN_IDS.forEach((s) => {
      const el = $('screen-' + s);
      if (el) el.hidden = s !== name;
    });
    window.scrollTo({ top: 0, behavior: 'instant' });
    saveLocalState();
  }

  function openLanguagePicker(returnTo) {
    langReturnScreen = returnTo || currentScreen || 'welcome';
    showScreen('language');
  }

  // --- Formatting Helpers ----------------------------------------------------
  function formatResolvedAccidentDateTime(claim, raw) {
    if (claim && (claim.accident_date || claim.accident_time)) {
      const m = claim.accident_datetime_meta || {};
      const dateStr = claim.accident_date || 'Date pending';
      let timeStr = '';
      if (claim.accident_time) {
        timeStr = m.time_is_approximate ? `around ${claim.accident_time}` : claim.accident_time;
      } else if (m.time_period) {
        timeStr = `${m.time_period} (approx)`;
      }
      if (claim.accident_date && timeStr) return `${dateStr} · ${timeStr}`;
      if (claim.accident_date) return dateStr;
      return `Date pending · ${timeStr}`;
    }
    if (raw === null || raw === undefined || raw === '') return null;
    return String(raw);
  }

  function formatFieldValue(key, raw, claim) {
    if (key === 'anyone_hurt') {
      if (raw === null || raw === undefined) return null;
      return raw ? 'Yes — injury reported' : 'No one injured';
    }
    if (key === 'incident_datetime') {
      if (raw === null || raw === undefined || raw === '') {
        return null;
      }
      return formatResolvedAccidentDateTime(claim, raw);
    }
    if (key === 'third_party_vehicle_registration') {
      return (claim && claim.third_party_vehicle_registration) || null;
    }
    if (key === 'third_party') {
      if (claim && claim.third_party_involved === true && claim.third_party_vehicle_registration) {
        return `Yes · Other vehicle: ${claim.third_party_vehicle_registration}`;
      }
      if (raw === null || raw === undefined || raw === '') return null;
      return String(raw);
    }
    if (Array.isArray(raw)) {
      return raw.length ? raw.join(', ') : null;
    }
    if (raw === null || raw === undefined || raw === '') return null;
    return String(raw);
  }

  function spellOutValue(val) {
    const tokens = String(val || '')
      .toUpperCase()
      .match(/[A-Z]+|\d+/g);
    if (!tokens) return '';
    return tokens.map((tok) => tok.split('').join(' ')).join(', ');
  }

  function normalizeTtsText(text) {
    let s = String(text || '');
    if (!s.trim()) return '';
    // Strip markdown formatting & JSON punctuation so TTS never speaks them aloud.
    s = s.replace(/[*#`_{}\[\]]+/g, ' ');
    s = s.replace(/\s*[—–]\s*/g, ', ');
    s = s.replace(/\bNo\.(?=\s|$|\d)/gi, 'Number');

    const formatId = (groups) =>
      groups
        .filter(Boolean)
        .map((g) => g.toUpperCase().split('').join(' '))
        .join(', ');

    // Indian vehicle plates: KL07AB1234 / KL 07 AB 1234 -> "K L, 0 7, A B, 1 2 3 4"
    s = s.replace(
      /\b([A-Za-z]{2})[\s-]?(\d{1,2})[\s-]?([A-Za-z]{1,3})[\s-]?(\d{3,4})\b/g,
      (_, g1, g2, g3, g4) => formatId([g1, g2, g3, g4])
    );
    s = s.replace(
      /\b(\d{2})[\s-]?(BH)[\s-]?(\d{4})[\s-]?([A-Za-z]{1,2})\b/gi,
      (_, g1, g2, g3, g4) => formatId([g1, g2, g3, g4])
    );
    // Policy & reference IDs: POL-9842104, MX456789, CLM-12345678
    s = s.replace(
      /\b(?=[A-Za-z0-9-]{6,22}\b)(?=[A-Za-z0-9-]*[A-Za-z]{2,})(?=[A-Za-z0-9-]*\d{2,})[A-Za-z]{2,8}-?[A-Za-z0-9-]+\b/g,
      (tok) => {
        const runs = tok.match(/[A-Za-z]+|\d+/g);
        return runs ? formatId(runs) : tok;
      }
    );

    // Expand AM/PM without mutating lowercase English verb "am"
    s = s.replace(/\ba\.?\s?m\.?\b(?=\s|$|[.,?!])/g, (m) =>
      m.includes('.') || m === m.toUpperCase() ? 'A M' : m
    );
    s = s.replace(/\bp\.?\s?m\.?\b(?=\s|$|[.,?!])/g, (m) =>
      m.includes('.') || m === m.toUpperCase() ? 'P M' : m
    );
    s = s.replace(/(?<=\d)\s*a\.?\s?m\.?\b/gi, ' A M');
    s = s.replace(/(?<=\d)\s*p\.?\s?m\.?\b/gi, ' P M');

    s = s.replace(/[/\-]+/g, ' ');
    s = s.replace(/\s+([,?.!])/g, '$1');
    s = s.replace(/,\s*,+/g, ',');
    return s.replace(/\s+/g, ' ').trim();
  }

  function buildReadBackText(claim) {
    if (!claim || !claim.fields) return '';
    const f = claim.fields;
    const hurt = f.anyone_hurt ? 'yes' : 'no';
    const parts = Array.isArray(f.damaged_parts) ? f.damaged_parts.join(', ') : f.damaged_parts || '';
    const dtDisplay = formatFieldValue('incident_datetime', f.incident_datetime, claim) || f.incident_datetime || '';
    const tpRead = (claim.third_party_involved && claim.third_party_vehicle_registration)
      ? `Yes, other vehicle ${spellOutValue(claim.third_party_vehicle_registration)}`
      : (f.third_party || '');
    return (
      'Here is your claim. ' +
      `Policy number: ${spellOutValue(f.policy_number || '')}. ` +
      `Vehicle number: ${spellOutValue(f.vehicle_number || '')}. ` +
      `Accident date and time: ${dtDisplay}. ` +
      `Location: ${f.location || ''}. ` +
      `Damaged parts: ${parts}. ` +
      `Third party: ${tpRead}. ` +
      `Anyone hurt: ${hurt}. ` +
      "Say 'submit' to file this claim, or tell me what to correct."
    );
  }

  function formatTimestamp(iso) {
    const dt = iso ? new Date(iso) : new Date();
    if (Number.isNaN(dt.getTime())) return new Date().toLocaleString();
    return dt.toLocaleString(undefined, {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  // --- Language UI -----------------------------------------------------------
  function updateLanguageUI() {
    const meta = LANG_META[selectedLang] || LANG_META['indic-auto'];
    $('welcomeLangLabel').textContent = meta.short;
    $('voiceLangPill').textContent = meta.short;
    $('detailsLangPill').textContent = meta.short;
    $('selectedLangNote').textContent = `Selected: ${meta.name} — You can switch languages anytime during your claim.`;

    document.querySelectorAll('.lang-card').forEach((card) => {
      const active = card.getAttribute('data-lang-code') === selectedLang;
      card.setAttribute('aria-pressed', String(active));
      const chk = card.querySelector('.lang-check');
      if (chk) chk.hidden = !active;
    });
  }

  // --- Voice UI State Machine ------------------------------------------------
  function setVoiceState(state, customSub) {
    const micBtn = $('micPrimaryBtn');
    const micIcon = $('micIcon');
    const micTitle = $('micStatusTitle');
    const micSub = $('micStatusSub');
    const waveform = $('waveformContainer');
    const errorBanner = $('voiceErrorBanner');

    const detailsMicBtn = $('detailsMicBtn');
    const detailsMicIcon = $('detailsMicIcon');
    const detailsMicTitle = $('detailsMicTitle');
    const detailsWaveform = $('detailsWaveformContainer');

    const readbackMicBtn = $('readbackMicBtn');
    const readbackMicIcon = $('readbackMicIcon');
    const readbackMicStatus = $('readbackMicStatus');

    errorBanner.hidden = true;
    waveform.hidden = true;
    detailsWaveform.hidden = true;

    micBtn.className =
      'ptt-btn mic-primary w-24 h-24 rounded-full bg-forest text-white flex items-center justify-center shadow-[0_8px_24px_rgba(15,61,46,0.24)] transition-all hover:bg-forest-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-forest';
    detailsMicBtn.className =
      'ptt-btn w-[72px] h-[72px] rounded-full bg-forest text-white flex items-center justify-center shadow-[0_8px_22px_rgba(15,61,46,0.22)] hover:bg-forest-hover transition-all';
    readbackMicBtn.className =
      'ptt-btn w-14 h-14 rounded-full bg-forest text-white flex items-center justify-center shadow-md hover:bg-forest-hover';

    if (state === 'IDLE') {
      micIcon.textContent = 'mic';
      micTitle.textContent = demoMode ? 'Voice disabled in demo mode' : 'Tap and hold to speak';
      micSub.textContent = customSub || (demoMode ? 'Use the typed input below' : 'Release when finished speaking');
      detailsMicIcon.textContent = 'mic';
      detailsMicTitle.textContent = demoMode ? 'Type missing detail below' : 'Tap and hold to answer';
      readbackMicIcon.textContent = 'mic';
      readbackMicStatus.textContent = demoMode ? 'Use typed correction below' : 'Hold mic to speak correction';
    } else if (state === 'LISTENING') {
      micBtn.className =
        'ptt-btn mic-primary mic-listening-ring w-24 h-24 rounded-full bg-emerald text-white ring-4 ring-sage-soft flex items-center justify-center shadow-lg';
      micIcon.textContent = 'mic';
      waveform.hidden = false;
      micTitle.textContent = 'Listening...';
      micSub.textContent = customSub || 'Speak clearly. Release when finished.';

      detailsMicBtn.className =
        'ptt-btn mic-listening-ring w-[72px] h-[72px] rounded-full bg-emerald text-white ring-4 ring-sage-soft flex items-center justify-center shadow-lg';
      detailsMicIcon.textContent = 'mic';
      detailsWaveform.hidden = false;
      detailsMicTitle.textContent = 'Listening... release to send';

      readbackMicBtn.className =
        'ptt-btn mic-listening-ring w-14 h-14 rounded-full bg-emerald text-white ring-4 ring-sage-soft flex items-center justify-center shadow-lg';
      readbackMicIcon.textContent = 'mic';
      readbackMicStatus.textContent = 'Listening... release when finished';
    } else if (state === 'PROCESSING') {
      micBtn.className =
        'ptt-btn mic-primary w-24 h-24 rounded-full bg-sage-soft text-forest border-2 border-emerald flex items-center justify-center';
      micIcon.textContent = 'hourglass_top';
      micTitle.textContent = 'Understanding your response...';
      micSub.textContent = customSub || 'Extracting claim details';

      detailsMicBtn.className =
        'ptt-btn w-[72px] h-[72px] rounded-full bg-sage-soft text-forest border-2 border-emerald flex items-center justify-center';
      detailsMicIcon.textContent = 'hourglass_top';
      detailsMicTitle.textContent = 'Understanding your response...';

      readbackMicBtn.className =
        'ptt-btn w-14 h-14 rounded-full bg-sage-soft text-forest border-2 border-emerald flex items-center justify-center';
      readbackMicIcon.textContent = 'hourglass_top';
      readbackMicStatus.textContent = 'Applying correction...';
    } else if (state === 'SPEAKING') {
      micBtn.className =
        'ptt-btn mic-primary w-24 h-24 rounded-full bg-sage-soft text-forest border-2 border-emerald flex items-center justify-center';
      micIcon.textContent = 'volume_up';
      waveform.hidden = false;
      micTitle.textContent = 'DHWANI is speaking...';
      micSub.textContent = 'Hold mic anytime to reply';
    } else if (state === 'ERROR') {
      micBtn.className =
        'ptt-btn mic-primary w-24 h-24 rounded-full bg-err-red text-white flex items-center justify-center shadow-md';
      micIcon.textContent = 'mic_off';
      errorBanner.hidden = false;
      const errMsg = customSub || 'Could not hear clearly — try again or type below';
      if (customSub) $('voiceErrorDetail').textContent = customSub;
      micTitle.textContent = 'Tap to try again';
      micSub.textContent = customSub || 'Hold the mic closer or type below';
      detailsMicTitle.textContent = errMsg;
      readbackMicStatus.textContent = errMsg;
    }
  }

  function setBusy(b, label) {
    busy = b;
    const disableMic = b || demoMode;
    $('micPrimaryBtn').disabled = disableMic;
    $('detailsMicBtn').disabled = disableMic;
    $('readbackMicBtn').disabled = disableMic;
    $('voiceTypedSend').disabled = b;
    $('voiceTypedInput').disabled = b;
    $('detailsTypedSend').disabled = b;
    $('detailsTypedInput').disabled = b;
    $('readbackTypedSend').disabled = b;
    $('readbackTypedInput').disabled = b;

    if (b) {
      $('voiceConnDot').className = 'inline-block w-2 h-2 rounded-full bg-[#D99A32]';
      $('voiceConnText').textContent = label || 'Transcribing...';
      setVoiceState('PROCESSING', label);
    } else {
      $('voiceConnDot').className = 'inline-block w-2 h-2 rounded-full ' + (demoMode ? 'bg-[#D99A32]' : 'bg-emerald');
      $('voiceConnText').textContent = demoMode ? 'Demo mode' : 'Connected';
    }
  }

  // --- Conversation Log ------------------------------------------------------
  function appendLog(who, text) {
    if (!text) return;
    const d = document.createElement('div');
    d.className =
      who === 'you'
        ? 'self-end max-w-[88%] rounded-2xl rounded-br-sm bg-forest text-white px-3.5 py-2 text-[13px]'
        : 'self-start max-w-[88%] rounded-2xl rounded-bl-sm bg-sage-tint border border-hairline text-charcoal px-3.5 py-2 text-[13px]';
    d.innerHTML =
      `<span class="block text-[10.5px] font-semibold uppercase tracking-wider opacity-75 mb-0.5">${who === 'you' ? 'You' : 'DHWANI'}</span>` +
      esc(text);
    $('conversationLog').appendChild(d);
    $('conversationLog').scrollTop = $('conversationLog').scrollHeight;
  }

  // --- Field Status Badge Helper --------------------------------------------
  function fieldStatusInfo(claim, key) {
    const rawVal = key === 'third_party_vehicle_registration'
      ? claim.third_party_vehicle_registration
      : (claim.fields && claim.fields[key]);
    const val = formatFieldValue(key, rawVal, claim);
    const skipped = Array.isArray(claim.skipped) && claim.skipped.includes(key);
    const unconfirmed = Array.isArray(claim.unconfirmed_ids) && claim.unconfirmed_ids.includes(key);
    const missing = Array.isArray(claim.missing) && claim.missing.includes(key);
    if (key === 'third_party_vehicle_registration') {
      if (!val) return { state: 'missing', label: 'Missing', val: null };
      if (unconfirmed) return { state: 'confirm', label: 'Confirm ID', val };
      return { state: 'verified', label: 'Verified', val };
    }
    if (key === 'third_party') {
      if (claim.third_party_involved === true && Array.isArray(claim.missing) && claim.missing.includes('third_party_vehicle_registration')) {
        return { state: 'missing', label: 'Other vehicle needed', val: 'Yes (other vehicle number needed)' };
      }
      if (claim.third_party_vehicle_registration && Array.isArray(claim.unconfirmed_ids) && claim.unconfirmed_ids.includes('third_party_vehicle_registration')) {
        return { state: 'confirm', label: 'Needs confirmation', val };
      }
    }
    if (key === 'incident_datetime' && val === null && claim.accident_date && !skipped) {
      return { state: 'missing', label: 'Time needed', val: `${claim.accident_date} (time needed)` };
    }
    if (val === null && skipped) {
      return { state: 'skipped', label: 'Skipped — Tap to Revisit', val: 'Skipped for now' };
    }
    if (val === null || (missing && !skipped)) {
      return { state: 'missing', label: 'Missing', val: null };
    }
    if ((key === 'policy_number' || key === 'vehicle_number') && unconfirmed) {
      return { state: 'confirm', label: 'Needs confirmation', val };
    }
    return { state: 'verified', label: 'Verified', val };
  }

  function renderBadgeHtml(state, fieldKey) {
    if (state === 'verified') {
      return '<span class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-sage-soft text-forest shrink-0"><span class="material-symbols-outlined filled text-[14px] text-emerald" aria-hidden="true">check_circle</span><span class="text-[11.5px] font-semibold">Verified</span></span>';
    }
    if (state === 'skipped') {
      return `<button type="button" data-revisit-field="${esc(fieldKey || '')}" title="Tap to revisit this skipped field" class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-warn-bg border border-[#E8C57B] text-warn-ink shrink-0 hover:bg-[#FCE8C3] cursor-pointer transition-colors"><span class="material-symbols-outlined text-[14px]" aria-hidden="true">schedule</span><span class="text-[11.5px] font-semibold">Skipped — Tap to Revisit</span></button>`;
    }
    if (state === 'confirm') {
      return '<span class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-warn-bg border border-[#E8C57B] text-warn-ink shrink-0"><span class="material-symbols-outlined text-[14px]" aria-hidden="true">help</span><span class="text-[11.5px] font-semibold">Confirm ID</span></span>';
    }
    return '<span class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-warn-bg/70 text-warn-ink shrink-0"><span class="material-symbols-outlined text-[14px]" aria-hidden="true">radio_button_unchecked</span><span class="text-[11.5px] font-semibold">Missing</span></span>';
  }

  // --- Main Render Across All Screens ----------------------------------------
  function render(r, options) {
    const opts = options || {};
    lastResponse = r;
    demoMode = Boolean(r.demo_mode);
    const c = r.claim;
    lastClaim = c;

    $('demoBannerWelcome').hidden = !demoMode;
    $('demoBannerVoice').hidden = !demoMode;
    $('micPrimaryBtn').disabled = demoMode || busy;
    $('detailsMicBtn').disabled = demoMode || busy;
    $('readbackMicBtn').disabled = demoMode || busy;

    if (demoMode) {
      $('voiceTypedRow').hidden = false;
    }

    $('voiceConnDot').className = 'inline-block w-2 h-2 rounded-full ' + (demoMode ? 'bg-[#D99A32]' : 'bg-emerald');
    $('voiceConnText').textContent = demoMode ? 'Demo mode' : 'Connected';

    if (!opts.skipLog) {
      if (r.transcript) appendLog('you', r.transcript);
      if (r.agent_text) appendLog('agent', r.agent_text);
    }

    let filled = 0;
    FIELD_ORDER.forEach((k) => {
      if (k === 'third_party' && Array.isArray(c.missing) && c.missing.includes('third_party_vehicle_registration')) {
        return;
      }
      if (formatFieldValue(k, c.fields[k], c) !== null) filled += 1;
    });
    const pct = Math.round((filled / FIELD_ORDER.length) * 100);
    const missing = Array.isArray(c.missing) ? c.missing : [];
    const skipped = Array.isArray(c.skipped) ? c.skipped : [];
    const unconfirmed = Array.isArray(c.unconfirmed_ids) ? c.unconfirmed_ids : [];
    const notes = Array.isArray(r.notes) ? r.notes : [];

    // Screen 4: Progress, prompt, transcript, preview
    const askableFirst = missing.find((m) => !skipped.includes(m)) || missing[0];
    const nextFieldKey = askableFirst || unconfirmed[0] || null;
    const stepText = c.completed
      ? 'Claim submitted'
      : c.cancelled
      ? 'Claim cancelled — say "start over" to begin again'
      : nextFieldKey
      ? `Step ${Math.min(filled + 1, FIELD_ORDER.length)} of ${FIELD_ORDER.length} – ${FIELD_LABELS[nextFieldKey]}`
      : `All ${FIELD_ORDER.length} details captured – Ready to submit`;
    $('voiceStepLabel').textContent = stepText;
    $('voiceProgressPct').textContent = `${pct}%`;
    $('voiceProgressBar').style.width = `${pct}%`;
    $('voiceCapturedCount').textContent = `(${filled} of ${FIELD_ORDER.length} captured)`;

    $('agentQuestionText').textContent = r.agent_text || '';
    $('detailsFollowUpText').textContent = r.agent_text || '';

    // Inline validation feedback on Screen 5 when format rejected
    const validationHint = $('detailsValidationHint');
    if (notes.includes('vehicle_number_rejected_format')) {
      validationHint.textContent = 'Vehicle registration did not match an Indian plate format (e.g. KA 05 MX 4321). Please repeat or type it clearly.';
      validationHint.hidden = false;
    } else if (notes.includes('third_party_vehicle_rejected_format')) {
      validationHint.textContent = "Couldn't recognize the other vehicle's registration number (e.g. KA 05 AB 1234). Please repeat slowly or say 'I don't know'.";
      validationHint.hidden = false;
    } else if (notes.includes('policy_number_rejected_format')) {
      validationHint.textContent = 'Policy number needs 6–20 letters and numbers (e.g. MX456789). Please repeat slowly.';
      validationHint.hidden = false;
    } else {
      validationHint.hidden = true;
    }

    const isSilenceNote = notes.includes('intent_silence');
    if (r.transcript) {
      $('liveTranscriptCard').hidden = false;
      $('liveTranscriptText').innerHTML = `You said: "<span class="font-mono tabular-nums">${esc(r.transcript)}</span>"`;
      $('transcriptLangBadge').textContent = r.detected_language_code
        ? `Heard in ${r.detected_language_code}`
        : 'Captured';
    } else if (isSilenceNote) {
      $('transcriptLangBadge').textContent = 'Unclear audio';
      setVoiceState('ERROR', r.agent_text || 'Roadside traffic noise made it hard to hear. Try again or type below.');
    }

    // Captured Context Pill on Screen 4
    if (c.fields.policy_number || c.fields.vehicle_number) {
      const parts = [];
      if (c.fields.policy_number) parts.push(`Policy: ${c.fields.policy_number}`);
      if (c.fields.vehicle_number) parts.push(`Vehicle: ${c.fields.vehicle_number}`);
      $('capturedContextText').textContent = parts.join(' · ');
      $('capturedContextPill').hidden = false;
    } else {
      $('capturedContextPill').hidden = true;
    }

    // Screen 4 compact preview
    const previewKeys = ['policy_number', 'vehicle_number', askableFirst || 'location'].filter(
      (v, idx, arr) => v && arr.indexOf(v) === idx
    );
    $('voiceDetailsPreview').innerHTML = previewKeys
      .map((k) => {
        const info = fieldStatusInfo(c, k);
        const isMono = k === 'policy_number' || k === 'vehicle_number';
        return (
          '<div class="flex items-center justify-between gap-3 py-1.5 border-b border-hairline last:border-b-0">' +
          '<div class="min-w-0">' +
          `<span class="block text-[11.5px] font-medium text-slate-muted">${esc(FIELD_LABELS[k])}</span>` +
          `<span class="${isMono ? 'font-mono text-[13.5px] tabular-nums' : 'text-[13.5px]'} ${info.val ? 'font-semibold text-charcoal' : 'text-slate-muted'}">${esc(info.val || 'Not yet captured')}</span>` +
          '</div>' +
          renderBadgeHtml(info.state, k) +
          '</div>'
        );
      })
      .join('');

    // Screen 5: All 7 fields
    const remainingCount = missing.length + unconfirmed.length;
    $('detailsRemainingBadge').textContent =
      remainingCount === 0 ? 'Ready for review' : `${remainingCount} item${remainingCount === 1 ? '' : 's'} left`;
    $('detailsSummaryCount').textContent = `(${filled}/${FIELD_ORDER.length} captured)`;

    $('summaryBody').innerHTML = FIELD_ORDER.map((k) => {
      const info = fieldStatusInfo(c, k);
      const isMono = k === 'policy_number' || k === 'vehicle_number';
      const isHighlightMissing = info.state === 'missing' && askableFirst === k;
      const rowBg = isHighlightMissing ? ' bg-warn-bg/45 -mx-4 px-4' : '';
      const displayVal = info.val || MISSING_HINTS[k];
      return (
        `<div class="py-3.5 flex items-center justify-between gap-3${rowBg}" data-detail-row="${k}">` +
        '<div class="min-w-0">' +
        `<span class="block text-[12px] font-medium text-slate-muted">${esc(FIELD_LABELS[k])}</span>` +
        `<span class="${isMono && info.val && info.state !== 'skipped' ? 'font-mono text-[14.5px] tabular-nums' : 'text-[14.5px]'} ${info.val && info.state !== 'skipped' ? 'font-semibold text-charcoal' : 'text-slate-muted'} break-words">${esc(displayVal)}</span>` +
        '</div>' +
        '<div class="flex items-center gap-1.5 shrink-0">' +
        (info.state === 'confirm' && missing.length === 0
          ? `<button type="button" data-quick-confirm="${k}" class="cv-btn-primary h-8 px-3 text-[12px] font-semibold">Confirm</button>`
          : '') +
        renderBadgeHtml(info.state, k) +
        '</div>' +
        '</div>'
      );
    }).join('');

    // Skipped & Quick-Confirm handlers are bound once via delegated click listener.

    // Screen 6: Read-back & Correction
    $('readbackFieldsList').innerHTML = FIELD_ORDER.map((k) => {
      const info = fieldStatusInfo(c, k);
      const isMono = k === 'policy_number' || k === 'vehicle_number';
      const needsAttn = info.state === 'confirm';
      const rowCls = needsAttn
        ? 'py-3.5 flex items-center justify-between gap-3 bg-warn-bg/45 -mx-4 px-4'
        : 'py-3.5 flex items-center justify-between gap-3';
      return (
        `<div class="${rowCls}">` +
        '<div class="flex items-center gap-2 shrink-0">' +
        `<span class="text-[13.5px] font-medium text-slate-muted">${esc(FIELD_LABELS[k])}</span>` +
        (info.state === 'confirm'
          ? '<span class="px-2 py-0.5 rounded-full bg-warn-bg border border-[#E8C57B] text-warn-ink text-[11px] font-semibold">Confirming</span>'
          : info.state === 'skipped'
          ? '<span class="px-2 py-0.5 rounded-full bg-warn-bg border border-[#E8C57B] text-warn-ink text-[11px] font-semibold">Skipped</span>'
          : '') +
        '</div>' +
        `<span class="${isMono && info.val && info.state !== 'skipped' ? 'font-mono text-[14.5px] tabular-nums' : 'text-[14.5px]'} ${info.val ? 'font-semibold text-charcoal' : 'text-slate-muted'} text-right break-words">${esc(info.val || '—')}</span>` +
        '</div>'
      );
    }).join('');

    // Screen 6 Interactive ID Confirmation Callout
    if (unconfirmed.length > 0 && missing.length === 0 && !c.completed) {
      const uk = unconfirmed[0];
      const uVal =
        uk === 'third_party_vehicle_registration'
          ? c.third_party_vehicle_registration || ''
          : (c.fields && c.fields[uk]) || '';
      const uLabel = FIELD_LABELS[uk] || 'ID';
      $('correctionCallout').hidden = false;
      $('correctionTitle').textContent = `Confirm ${uLabel.toLowerCase()}: ${spellOutValue(uVal)}`;
      $('correctionDetail').textContent = `Tap confirm if "${uVal}" is accurate, or speak/type a correction.`;
      $('confirmCorrectionBtn').hidden = false;
    } else {
      $('correctionCallout').hidden = true;
    }

    // Screen 6 Submission buttons state
    $('confirmClaimBtn').hidden = Boolean(c.completed);
    $('makeCorrectionFooterBtn').hidden = Boolean(c.completed);
    $('backToReceiptBtn').hidden = !Boolean(c.completed);
    if (c.cancelled) {
      $('confirmClaimBtnLabel').textContent = 'Start over';
      $('confirmClaimBtn').disabled = false;
    } else if (r.ready_to_submit) {
      $('confirmClaimBtnLabel').textContent = 'Confirm & Submit Claim';
      $('confirmClaimBtn').disabled = false;
    } else if (missing.length > 0) {
      $('confirmClaimBtnLabel').textContent = `Complete ${missing.length} missing detail${missing.length === 1 ? '' : 's'} first`;
      $('confirmClaimBtn').disabled = false;
    } else if (unconfirmed.length > 0) {
      $('confirmClaimBtnLabel').textContent = 'Confirm highlighted ID above first';
      $('confirmClaimBtn').disabled = false;
    }

    // Screen 7: Submitted Receipt
    if (c.completed && c.reference) {
      saveReceipt(c);
      $('submittedRef').textContent = c.reference;
      const waBtn = $('shareWhatsAppBtn');
      if (waBtn) waBtn.href = 'https://wa.me/?text=' +
        encodeURIComponent(buildReceiptText(c));
      $('submittedTime').textContent = formatTimestamp();
      $('submittedVehicle').textContent = c.fields.vehicle_number || '—';
      const st = r.storage;
      $('submittedStorage').textContent =
        st && st.persisted
          ? `Saved (${st.backend}) · Ref verified`
          : 'Recorded for insurer assessment';
    }

    // Accident reconstruction diagram (details / readback / submitted).
    if (r.reconstruction && r.reconstruction.svg) {
      const rec = r.reconstruction;
      const filledCount = FIELD_ORDER.filter(
        (k) => formatFieldValue(k, c.fields[k], c) !== null).length;
      ['details', 'readback', 'submitted'].forEach((prefix) => {
        const box = $(prefix + 'Recon');
        if (!box) return;
        box.hidden = filledCount < 3;
        const img = $(prefix + 'ReconImg');
        img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(rec.svg);
        img.alt = rec.label + '. Schematic, not to scale.';
        $(prefix + 'ReconBadge').textContent = rec.confidence || '';
        $(prefix + 'ReconTimeline').innerHTML = (rec.timeline || [])
          .map((step) => `<li><strong>${esc(step.stage)}:</strong> ${esc(step.text)}</li>`)
          .join('');
      });
    }

    // One-shot voice note: show what the single recording captured.
    const osBox = $('oneShotSummary');
    if (osBox && r.one_shot) {
      const os = r.one_shot;
      const miss = (os.missing || []).map((f) => FIELD_LABELS[f] || f);
      $('oneShotSummaryText').textContent =
        `One voice note → ${os.filled_count} of ${os.total} details captured.` +
        (miss.length ? ` Still needed: ${miss.join(', ')}.` : ' Nothing missing — just confirm the ID numbers.');
      osBox.hidden = false;
    } else if (osBox && !oneShotArmed) {
      osBox.hidden = true;
    }

    // Automatic Safety & Flow Routing
    if (c.paused_for_injury && !c.completed) {
      $('safetyCheckView').hidden = true;
      $('emergencyView').hidden = false;
      $('emergencyBodyText').textContent =
        r.agent_text ||
        'I have paused your claim. Please call 112 first and make sure everyone gets medical help.';
      showScreen('emergency');
    } else if (c.completed && c.reference && !opts.stayOnReadback) {
      showScreen('submitted');
    } else if (!prevReadyToSubmit && r.ready_to_submit && (currentScreen === 'voice' || currentScreen === 'details')) {
      showScreen('readback');
    } else if (r.one_shot && currentScreen === 'voice') {
      // Show the filled claim card; follow-up question + mic/type live there.
      showScreen('details');
    }
    prevReadyToSubmit = Boolean(r.ready_to_submit);

    if (!busy && !isSilenceNote) {
      setVoiceState('IDLE');
    }

    saveLocalState();
    if (!opts.skipSpeak && r.agent_text) {
      speak(r.agent_text);
    }
  }

  // --- Global Single Audio Controller (/api/tts) ----------------------------
  function stopAllAudio(opts) {
    const options = opts || {};
    playbackId += 1;

    if (currentTtsAbort) {
      try {
        currentTtsAbort.abort();
      } catch (_) {}
      currentTtsAbort = null;
    }

    if ('speechSynthesis' in window && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch (_) {}
    }

    if (currentAudio) {
      try {
        currentAudio.onended = null;
        currentAudio.onerror = null;
        currentAudio.pause();
        currentAudio.currentTime = 0;
        currentAudio.removeAttribute('src');
        currentAudio.load();
      } catch (_) {}
      currentAudio = null;
    }

    if (currentAudioUrl) {
      try {
        URL.revokeObjectURL(currentAudioUrl);
      } catch (_) {}
      currentAudioUrl = null;
    }

    if (!options.keepPlaybackStatus && !demoMode && $('playbackStatus') && currentScreen === 'readback') {
      $('playbackStatus').textContent = 'Ready to read back your policy & claim summary';
    }

    if (!options.keepVoiceState && !busy && !recStream && !recStarting) {
      setVoiceState('IDLE');
    }
  }

  async function speak(text, force) {
    const cleanText = normalizeTtsText(text);
    if (demoMode || (!voiceOn && !force) || !cleanText) return;
    if (recStream || recStarting || recReleasePending) return;

    stopAllAudio({ keepVoiceState: true, keepPlaybackStatus: true });
    const myPlaybackId = playbackId;
    const abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    currentTtsAbort = abortCtrl;
    const ttsTimeout = abortCtrl ? setTimeout(() => { try { abortCtrl.abort(); } catch (_) {} }, 12000) : null;

    try {
      const meta = LANG_META[selectedLang] || LANG_META['indic-auto'];
      const res = await fetch('/api/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: cleanText, language: meta.tts }),
        signal: abortCtrl ? abortCtrl.signal : undefined,
      });
      if (ttsTimeout) clearTimeout(ttsTimeout);
      if (myPlaybackId !== playbackId || recStream || recStarting) return;
      if (!res.ok) {
        if (!busy) setVoiceState('IDLE');
        if (!demoMode && $('playbackStatus') && currentScreen === 'readback') {
          $('playbackStatus').textContent = 'Voice playback unavailable — text summary is shown below';
        }
        return;
      }

      const blob = await res.blob();
      if (myPlaybackId !== playbackId || recStream || recStarting || !blob || !blob.size) {
        if (!busy && !recStream && !recStarting) setVoiceState('IDLE');
        if (!demoMode && $('playbackStatus') && currentScreen === 'readback') {
          $('playbackStatus').textContent = 'Ready to read back your policy & claim summary';
        }
        return;
      }

      if (currentAudio) {
        try {
          currentAudio.onended = null;
          currentAudio.onerror = null;
          currentAudio.pause();
          currentAudio.currentTime = 0;
          currentAudio.removeAttribute('src');
        } catch (_) {}
        currentAudio = null;
      }
      if (currentAudioUrl) {
        try {
          URL.revokeObjectURL(currentAudioUrl);
        } catch (_) {}
        currentAudioUrl = null;
      }

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      currentAudioUrl = url;
      currentAudio = audio;
      if (currentTtsAbort === abortCtrl) currentTtsAbort = null;

      setVoiceState('SPEAKING');

      const cleanupFinished = () => {
        if (currentAudio === audio) {
          currentAudio.onended = null;
          currentAudio.onerror = null;
          currentAudio = null;
        }
        if (currentAudioUrl === url) {
          currentAudioUrl = null;
        }
        try {
          URL.revokeObjectURL(url);
        } catch (_) {}
        if (myPlaybackId === playbackId && !busy && !recStream && !recStarting) {
          setVoiceState('IDLE');
          if (!demoMode && $('playbackStatus') && currentScreen === 'readback') {
            $('playbackStatus').textContent = 'Ready to read back your policy & claim summary';
          }
        }
      };

      audio.onended = () => { cleanupFinished(); maybeHandsFreeListen(); };
      audio.onerror = cleanupFinished;

      await audio.play();
      if (myPlaybackId !== playbackId || recStream || recStarting) {
        try {
          audio.pause();
          audio.currentTime = 0;
        } catch (_) {}
        cleanupFinished();
      }
    } catch (_) {
      if (ttsTimeout) clearTimeout(ttsTimeout);
      if (currentTtsAbort === abortCtrl) currentTtsAbort = null;
      if (myPlaybackId === playbackId && !busy && !recStream && !recStarting) {
        setVoiceState('IDLE');
        if (!demoMode && $('playbackStatus') && currentScreen === 'readback') {
          $('playbackStatus').textContent = 'Voice playback unavailable — text summary is shown below';
        }
      }
    }
  }

  function maybeHandsFreeListen() {
    if (!handsFree || demoMode || busy || recStream || recStarting) return;
    if (currentScreen !== 'voice') return;
    if (lastClaim && (lastClaim.completed || lastClaim.paused_for_injury)) return;
    setTimeout(() => {
      if (handsFree && !busy && !recStream && currentScreen === 'voice') {
        startRec(null, 'voice');
      }
    }, 350);
  }

  // --- REST Helpers ----------------------------------------------------------
  async function fetchWithTimeout(url, fetchOpts, timeoutMs) {
    const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = ctrl && timeoutMs ? setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, timeoutMs) : null;
    try {
      return await fetch(url, { ...(fetchOpts || {}), signal: ctrl ? ctrl.signal : undefined });
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function postJSON(url, body) {
    const res = await fetchWithTimeout(
      url,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
      25000
    );
    if (!res.ok) throw new Error((await res.text()).slice(0, 300));
    return res.json();
  }

  async function ensureSession() {
    if (sid && lastClaim) return;
    if (!sessionPromise) {
      sessionPromise = postJSON('/api/session', {})
        .then((r) => {
          sid = r.session_id;
          render(r, { skipSpeak: true });
        })
        .finally(() => {
          sessionPromise = null;
        });
    }
    await sessionPromise;
  }

  // --- Offline submission queue -------------------------------------------
  // Roadside signal is patchy: if a completed claim cannot submit, keep it
  // on this phone (localStorage) and auto-retry when connectivity returns.
  const QUEUE_KEY = 'claimvoice_pending_submit_v1';
  const SUBMIT_INTENTS = ['submit', 'file', 'submit claim', 'file claim', 'confirm and submit'];
  const QUEUE_MSG =
    "You're offline. Your completed claim is saved on this phone and will " +
    "submit automatically when you're back online.";
  let queueRetryInFlight = false;

  function readQueue() {
    try {
      return JSON.parse(localStorage.getItem(QUEUE_KEY) || 'null');
    } catch (_) {
      return null;
    }
  }

  function showQueueBanner(msg) {
    const b = $('offlineQueueBanner');
    if (!b) return;
    $('offlineQueueText').textContent = msg || QUEUE_MSG;
    b.hidden = false;
  }

  function hideQueueBanner() {
    const b = $('offlineQueueBanner');
    if (b) b.hidden = true;
  }

  function queueSubmission() {
    try {
      localStorage.setItem(
        QUEUE_KEY,
        JSON.stringify({
          claim_state: lastClaim,
          language: selectedLang,
          queued_at: new Date().toISOString(),
        })
      );
    } catch (_) {}
    showQueueBanner(QUEUE_MSG);
  }

  async function retryQueuedSubmission() {
    const q = readQueue();
    if (!q) return;
    if (!navigator.onLine) {
      showQueueBanner(QUEUE_MSG);
      return;
    }
    if (queueRetryInFlight || busy) return;
    queueRetryInFlight = true;
    try {
      await ensureSession();
      const r = await postJSON('/api/turn/text', {
        session_id: sid,
        text: 'submit',
        language: q.language || selectedLang,
        claim_state: q.claim_state || {},
        target_field: null,
      });
      if (r.claim && r.claim.completed) {
        try {
          localStorage.removeItem(QUEUE_KEY);
        } catch (_) {}
        hideQueueBanner();
        render(r, {});
      } else {
        showQueueBanner(
          'Your saved claim needs a quick check before it can submit — ' +
            'please confirm the details below.'
        );
        render(r, { skipSpeak: true });
      }
    } catch (_) {
      showQueueBanner(QUEUE_MSG);
    } finally {
      queueRetryInFlight = false;
    }
  }

  window.addEventListener('online', retryQueuedSubmission);
  if (readQueue()) showQueueBanner(QUEUE_MSG);
  setTimeout(retryQueuedSubmission, 1500);

  // --- Claim status lookup (welcome screen) --------------------------------
  async function checkWelcomeStatus() {
    const input = $('welcomeStatusRef');
    const out = $('welcomeStatusResult');
    if (!input || !out) return;
    const ref = normaliseRef(input.value);
    if (!ref) {
      out.textContent = 'Type the reference number from your claim receipt first.';
      return;
    }
    out.textContent = 'Checking claim ' + ref + '…';
    try {
      const res = await fetch('/api/claim/status/' + encodeURIComponent(ref));
      if (!res.ok) throw new Error('not found');
      const data = await res.json();
      out.textContent =
        'Claim ' + data.reference + ': ' + data.status +
        '. Approval, amount and fault are decided after inspection.';
      const tl = $('welcomeStatusTimeline');
      if (tl) {
        tl.innerHTML = '';
        (data.timeline || []).forEach((step) => {
          const li = document.createElement('li');
          li.textContent = (step.state === 'done' ? '✓ ' : step.state === 'current' ? '● ' : '○ ') + step.stage;
          if (step.state === 'current') li.setAttribute('aria-current', 'step');
          tl.appendChild(li);
        });
      }
    } catch (_) {
      const local = findLocalReceipt(ref);
      if (local) {
        out.textContent =
          'Claim ' + normaliseRef(local.reference) + ': ' + (local.status || 'Submitted') +
          ' (receipt saved on this device; the demo server store may have reset). ' +
          'Approval, amount and fault are decided after inspection.';
        const tl = $('welcomeStatusTimeline');
        if (tl) {
          tl.innerHTML = '';
          ['Submitted', 'Under Review', 'Surveyor Assigned', 'Settled'].forEach((stage, i) => {
            const li = document.createElement('li');
            li.textContent = (i === 0 ? '● ' : '○ ') + stage;
            if (i === 0) li.setAttribute('aria-current', 'step');
            tl.appendChild(li);
          });
        }
        return;
      }
      out.textContent =
        'We could not find a claim with reference "' + ref +
        '". Please check the reference on your claim receipt and try again.';
    }
  }

  if ($('welcomeStatusBtn')) {
    $('welcomeStatusBtn').addEventListener('click', checkWelcomeStatus);
    $('welcomeStatusRef').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') checkWelcomeStatus();
    });
  }

  async function sendText(text, opts) {
    const t = (text || '').trim();
    if (!t || busy || recStream || recStarting) return;
    const isSubmit = SUBMIT_INTENTS.includes(t.toLowerCase());
    if (isSubmit && !navigator.onLine) {
      queueSubmission();
      return;
    }
    stopAllAudio({ keepVoiceState: true });
    const myTurnId = ++turnSeq;
    const reqTarget =
      opts && Object.prototype.hasOwnProperty.call(opts, 'targetField')
        ? opts.targetField
        : activeTargetField;
    setBusy(true, 'Understanding...');
    try {
      await ensureSession();
      if (myTurnId !== turnSeq) return;
      const wasOneShot = oneShotArmed;
      oneShotArmed = false;
      const r = await postJSON('/api/turn/text', {
        session_id: sid,
        text: t,
        language: selectedLang,
        claim_state: lastClaim || {},
        target_field: wasOneShot ? null : (reqTarget || null),
        mode: wasOneShot ? 'one_shot' : '',
      });
      if (myTurnId !== turnSeq) return;
      if (reqTarget && reqTarget === activeTargetField) {
        activeTargetField = null;
      }
      setBusy(false);
      if (isSubmit && r.claim && r.claim.completed) {
        try {
          localStorage.removeItem(QUEUE_KEY);
        } catch (_) {}
        hideQueueBanner();
      }
      render(r, opts);
    } catch (_) {
      if (myTurnId === turnSeq) {
        setBusy(false);
        if (isSubmit) {
          // Submission failed (likely connectivity): keep the completed
          // claim on this phone and auto-retry when back online.
          queueSubmission();
        } else {
          setVoiceState('ERROR', "Sorry, that didn't go through. Please try again.");
        }
      }
    }
  }

  // --- Audio Helpers: 16 kHz mono Int16 PCM WAV ------------------------------
  function downsampleTo16kInt16(float32, inRate) {
    if (inRate === 16000) {
      const out = new Int16Array(float32.length);
      for (let i = 0; i < float32.length; i++) {
        const s = Math.max(-1, Math.min(1, float32[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return out;
    }
    const ratio = inRate / 16000;
    const newLen = Math.round(float32.length / ratio);
    const out = new Int16Array(newLen);
    for (let i = 0; i < newLen; i++) {
      const idx = i * ratio;
      const lo = Math.floor(idx);
      const hi = Math.min(lo + 1, float32.length - 1);
      const frac = idx - lo;
      const sample = float32[lo] * (1 - frac) + float32[hi] * frac;
      const s = Math.max(-1, Math.min(1, sample));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }

  function encodeWav16(pcmChunks, sampleRate) {
    let total = 0;
    for (const c of pcmChunks) total += c.length;
    const buf = new ArrayBuffer(44 + total * 2);
    const view = new DataView(buf);
    const ws = (o, s) => {
      for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i));
    };
    ws(0, 'RIFF');
    view.setUint32(4, 36 + total * 2, true);
    ws(8, 'WAVE');
    ws(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    ws(36, 'data');
    view.setUint32(40, total * 2, true);
    let off = 44;
    for (const c of pcmChunks) {
      for (let i = 0; i < c.length; i++, off += 2) view.setInt16(off, c[i], true);
    }
    return new Blob([buf], { type: 'audio/wav' });
  }

  async function uploadWav(pcmChunks) {
    await ensureSession();
    const blob = encodeWav16(pcmChunks, 16000);
    const reqTarget = activeTargetField;
    const fd = new FormData();
    fd.append('session_id', sid);
    fd.append('language', selectedLang);
    fd.append('claim_state', JSON.stringify(lastClaim || {}));
    if (reqTarget && !oneShotArmed) {
      fd.append('target_field', reqTarget);
    }
    if (oneShotArmed) {
      fd.append('mode', 'one_shot');
      oneShotArmed = false;
    }
    fd.append('audio', blob, 'audio.wav');
    const res = await fetchWithTimeout('/api/turn/audio', { method: 'POST', body: fd }, 30000);
    if (!res.ok) throw new Error((await res.text()).slice(0, 300));
    const json = await res.json();
    if (reqTarget && reqTarget === activeTargetField) {
      activeTargetField = null;
    }
    return json;
  }

  function cleanupMic() {
    clearInterval(recInt);
    $('recTimer').hidden = true;
    $('detailsRecTimer').hidden = true;
    if (recProc) {
      try {
        recProc.disconnect();
      } catch (_) {}
      recProc = null;
    }
    if (recCtx) {
      try {
        recCtx.close();
      } catch (_) {}
      recCtx = null;
    }
    if (recStream) {
      recStream.getTracks().forEach((t) => t.stop());
      recStream = null;
    }
  }

  // --- Push-to-Talk Recording (16kHz WAV upload -> /api/turn/audio) ----------
  async function startRec(e, targetName) {
    if (e) e.preventDefault();
    if (demoMode || busy || recStream || recStarting || recReleasePending) return;
    stopAllAudio({ keepVoiceState: true });
    recStarting = true;
    recCancelledBeforeReady = false;
    recReleasePending = false;
    activeMicTarget = targetName || 'voice';
    try {
      if (e && e.currentTarget) e.currentTarget.setPointerCapture(e.pointerId);
    } catch (_) {}

    recPcmChunks = [];
    recStopping = false;

    try {
      await ensureSession();
      if (recCancelledBeforeReady) {
        recStarting = false;
        return;
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      if (recCancelledBeforeReady) {
        stream.getTracks().forEach((t) => t.stop());
        recStarting = false;
        return;
      }
      recStream = stream;
      recStarting = false;

      const AC = window.AudioContext || window.webkitAudioContext;
      recCtx = new AC({ sampleRate: 16000 });
      if (recCtx.state === 'suspended') await recCtx.resume();
      const src = recCtx.createMediaStreamSource(recStream);
      recProc = recCtx.createScriptProcessor(4096, 1, 1);
      const silentGain = recCtx.createGain();
      silentGain.gain.value = 0;
      src.connect(recProc);
      recProc.connect(silentGain);
      silentGain.connect(recCtx.destination);

      hfHeardSpeech = false;
      hfLastLoudAt = Date.now();
      recProc.onaudioprocess = (ev) => {
        if (recStopping) return;
        const buf = ev.inputBuffer.getChannelData(0);
        let sum = 0;
        for (let i = 0; i < buf.length; i += 16) sum += buf[i] * buf[i];
        const rms = Math.sqrt(sum / Math.max(1, buf.length / 16));
        if (rms > 0.02) { hfHeardSpeech = true; hfLastLoudAt = Date.now(); }
        recPcmChunks.push(downsampleTo16kInt16(buf, recCtx.sampleRate));
      };

      recStart = Date.now();
      $('recTimer').hidden = false;
      $('recTimer').textContent = '● 0:00';
      if (activeMicTarget === 'details') {
        $('detailsRecTimer').hidden = false;
        $('detailsRecTimer').textContent = '● 0:00';
      }
      recInt = setInterval(() => {
        const s = Math.floor((Date.now() - recStart) / 1000);
        const txt = oneShotArmed
          ? `● ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} / 1:00`
          : `● ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
        $('recTimer').textContent = txt;
        $('detailsRecTimer').textContent = txt;
        // One-shot notes get 60 s and a longer silence pause (people pause
        // between details); guided answers keep the snappy 25 s / 1.8 s.
        const silenceMs = oneShotArmed ? 3500 : 1800;
        const capMs = oneShotArmed ? 60000 : 25000;
        if (handsFree && activeMicTarget === 'voice' &&
            ((hfHeardSpeech && Date.now() - hfLastLoudAt > silenceMs) ||
             Date.now() - recStart > capMs)) {
          stopRec(null);
        } else if (oneShotArmed && Date.now() - recStart > 60000) {
          stopRec(null);
        }
      }, 250);

      setVoiceState('LISTENING');
      $('voiceConnDot').className = 'inline-block w-2 h-2 rounded-full bg-emerald';
      $('voiceConnText').textContent = 'Listening...';
    } catch (_) {
      recStarting = false;
      cleanupMic();
      setVoiceState('ERROR', 'Microphone is blocked or unavailable. Allow mic access, or type below.');
    }
  }

  async function stopRec(e) {
    if (e) e.preventDefault();
    if (recStarting && !recStream) {
      recCancelledBeforeReady = true;
      setVoiceState('IDLE', 'Too short — hold the button, speak, then release.');
      return;
    }
    if (!recStream || recStopping || recReleasePending) return;
    recReleasePending = true;
    setVoiceState('PROCESSING', 'Finishing audio capture...');
    // Keep WebAudio capture open ~300ms post-release so final syllables are not clipped.
    await new Promise((resolve) => setTimeout(resolve, 300));
    recReleasePending = false;
    if (!recStream || recStopping) return;
    recStopping = true;
    const chunksCopy = recPcmChunks.slice();
    cleanupMic();

    try {
      let totalSamples = 0;
      let maxAbs = 0;
      for (const c of chunksCopy) {
        totalSamples += c.length;
        for (let i = 0; i < c.length; i += 8) {
          const a = c[i] < 0 ? -c[i] : c[i];
          if (a > maxAbs) maxAbs = a;
        }
      }
      if (totalSamples < 3200 || maxAbs < 25) {
        setVoiceState('ERROR', "I couldn't hear that clearly, please hold the mic and speak again.");
        return;
      }

      stopAllAudio({ keepVoiceState: true });
      const myTurnId = ++turnSeq;
      setBusy(true, 'Transcribing...');
      try {
        const res = await uploadWav(chunksCopy);
        if (myTurnId !== turnSeq) return;
        setBusy(false);
        render(res);
      } catch (_) {
        if (myTurnId === turnSeq) {
          setBusy(false);
          setVoiceState('ERROR', "Sorry, I couldn't process that. Please try again or type below.");
        }
      }
    } finally {
      recStopping = false;
    }
  }

  function bindPushToTalk(btnId, targetName) {
    const btn = $(btnId);
    if (!btn) return;
    btn.addEventListener('pointerdown', (e) => {
      if (handsFree && targetName === 'voice') {
        e.preventDefault();
        if (recStream || recStarting) stopRec(null);
        else startRec(null, targetName);
        return;
      }
      startRec(e, targetName);
    });
    btn.addEventListener('pointerup', (e) => {
      if (handsFree && targetName === 'voice') return;
      stopRec(e);
    });
    btn.addEventListener('pointercancel', (e) => {
      if (handsFree && targetName === 'voice') return;
      stopRec(e);
    });
  }

  // --- Shared Helpers --------------------------------------------------------
  async function resetForNewClaim() {
    turnSeq += 1;
    stopAllAudio();
    clearLocalState();
    sid = null;
    lastClaim = null;
    lastResponse = null;
    activeTargetField = null;
    prevReadyToSubmit = false;
    $('conversationLog').innerHTML = '';
    $('resumeCard').hidden = true;
    $('readbackInputDrawer').hidden = true;
    $('detailsValidationHint').hidden = true;
    $('liveTranscriptText').textContent = '';
    $('liveTranscriptCard').hidden = true;
    $('transcriptLangBadge').textContent = '';
    await ensureSession();
  }

  function buildReceiptText(claim) {
    if (!claim || !claim.fields) return '';
    const f = claim.fields;
    const lines = [
      'DHWANI — Speak · Claim · Drive Safe | Motor Insurance Claim Summary',
      `Reference: ${claim.reference || 'Pending'}`,
      `Status: ${claim.completed ? 'Submitted' : 'In Progress'}`,
      `Recorded: ${formatTimestamp()}`,
      '',
    ];
    FIELD_ORDER.forEach((k) => {
      lines.push(`${FIELD_LABELS[k]}: ${formatFieldValue(k, f[k], claim) || '—'}`);
    });
    lines.push('');
    lines.push('Note: Approval, amount, and fault are decided by the insurer after inspection.');
    return lines.join('\n');
  }

  function populateCorrectionChips() {
    const container = $('readbackFieldChips');
    if (!container) return;
    const editableFields = FIELD_ORDER.filter((k) => k !== 'anyone_hurt');
    if (lastClaim && lastClaim.third_party_involved) {
      editableFields.push('third_party_vehicle_registration');
    }
    container.innerHTML = editableFields
      .map(
        (k) =>
          `<button type="button" data-corr-field="${k}" class="h-8 px-3 rounded-full bg-white border border-hairline-strong text-charcoal text-[12px] font-semibold hover:bg-sage-soft">${esc(FIELD_LABELS[k])}</button>`
      )
      .join('');
  }

  function openCorrectionDrawer() {
    stopAllAudio();
    activeTargetField = null;
    populateCorrectionChips();
    $('readbackCorrectionPrompt').textContent = 'Select a field or speak/type your correction (e.g. "nahi, MX nahi, MK")';
    $('readbackInputDrawer').hidden = false;
    $('readbackInputDrawer').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function handleRevisitField(fk) {
    if (!fk) return;
    stopAllAudio({ keepVoiceState: true });
    activeTargetField = fk;
    const prompt = `Revisit ${FIELD_LABELS[fk]}: ${MISSING_HINTS[fk]}.`;
    $('detailsFollowUpText').textContent = prompt;
    $('detailsTypedInput').placeholder = MISSING_HINTS[fk];
    if (currentScreen !== 'details') showScreen('details');
    $('detailsTypedInput').focus();
    $('summaryBody').querySelectorAll('[data-detail-row]').forEach((row) => {
      row.classList.toggle('bg-warn-bg/55', row.getAttribute('data-detail-row') === fk);
    });
    speak(prompt, true);
  }

  // --- Wire UI Event Listeners -----------------------------------------------
  // Single delegated listeners for dynamically rendered controls & correction chips
  document.addEventListener('click', (e) => {
    const target = e.target;
    if (!target || typeof target.closest !== 'function') return;
    const quickBtn = target.closest('[data-quick-confirm]');
    if (quickBtn) {
      sendText('yes, correct', { targetField: null });
      return;
    }
    const revisitBtn = target.closest('[data-revisit-field]');
    if (revisitBtn) {
      handleRevisitField(revisitBtn.getAttribute('data-revisit-field'));
    }
  });

  $('readbackFieldChips').addEventListener('click', (e) => {
    const btn = e.target && e.target.closest && e.target.closest('[data-corr-field]');
    if (!btn) return;
    const fk = btn.getAttribute('data-corr-field');
    activeTargetField = fk || null;
    $('readbackFieldChips').querySelectorAll('[data-corr-field]').forEach((b) => {
      const active = b === btn;
      b.classList.toggle('bg-forest', active);
      b.classList.toggle('text-white', active);
      b.classList.toggle('border-forest', active);
      b.classList.toggle('bg-white', !active);
      b.classList.toggle('text-charcoal', !active);
    });
    const label = FIELD_LABELS[fk] || fk;
    $('readbackCorrectionPrompt').textContent = `Speak or type the corrected ${label.toLowerCase()}`;
    $('readbackTypedInput').placeholder = MISSING_HINTS[fk] || `Enter corrected ${label.toLowerCase()}...`;
    $('readbackTypedInput').focus();
  });

  // One-shot voice-note intake: narrate everything, card fills itself.
  const ONE_SHOT_PROMPT =
    'Tell me everything in one voice note — what happened, when and where, ' +
    'your policy and vehicle numbers, what is damaged, whether another ' +
    'vehicle was involved, and whether anyone is hurt. Take up to a minute.';
  function armOneShot() {
    oneShotArmed = true;
    $('agentQuestionText').textContent = ONE_SHOT_PROMPT;
    $('detailsFollowUpText').textContent = ONE_SHOT_PROMPT;
    $('voiceStepLabel').textContent = 'One voice note — whole claim';
    $('voiceTypedInput').placeholder = 'Or type the whole story here...';
    const osBox = $('oneShotSummary');
    if (osBox) osBox.hidden = true;
  }
  if ($('oneShotArmBtn')) {
    $('oneShotArmBtn').addEventListener('click', () => {
      stopAllAudio();
      armOneShot();
      $('micPrimaryBtn').focus();
    });
  }
  if ($('oneShotBtn')) {
    $('oneShotBtn').addEventListener('click', async () => {
      if (navBusy) return;
      navBusy = true;
      stopAllAudio();
      try {
        const hasProgress =
          lastClaim &&
          (lastClaim.completed || lastClaim.cancelled ||
            lastClaim.paused_for_injury ||
            (Array.isArray(lastClaim.transcript_log) && lastClaim.transcript_log.length > 0));
        if (hasProgress || !sid) await resetForNewClaim();
        else await ensureSession();
        showScreen('voice');
        armOneShot();
        speak(ONE_SHOT_PROMPT);
      } finally {
        navBusy = false;
      }
    });
  }

  // Screen 1: Welcome
  $('startClaimBtn').addEventListener('click', async () => {
    if (navBusy) return;
    navBusy = true;
    stopAllAudio();
    try {
      const hasProgress =
        lastClaim &&
        (lastClaim.completed ||
          lastClaim.cancelled ||
          lastClaim.paused_for_injury ||
          (Array.isArray(lastClaim.transcript_log) && lastClaim.transcript_log.length > 0));
      if (hasProgress || !sid) {
        await resetForNewClaim();
      } else {
        await ensureSession();
      }
      showScreen('language');
    } finally {
      navBusy = false;
    }
  });
  $('welcomeLangBtn').addEventListener('click', () => openLanguagePicker('welcome'));
  $('howItWorksBtn').addEventListener('click', () => {
    $('howItWorksPanel').hidden = !$('howItWorksPanel').hidden;
  });
  $('closeHowItWorks').addEventListener('click', () => {
    $('howItWorksPanel').hidden = true;
  });
  $('resumeExistingBtn').addEventListener('click', () => {
    stopAllAudio();
    if (lastClaim && lastClaim.completed) showScreen('submitted');
    else if (lastClaim && lastClaim.paused_for_injury) showScreen('emergency');
    else showScreen('voice');
  });
  $('discardExistingBtn').addEventListener('click', async () => {
    if (navBusy) return;
    navBusy = true;
    stopAllAudio();
    try {
      await resetForNewClaim();
      showScreen('language');
    } finally {
      navBusy = false;
    }
  });

  // Screen 2: Language Selection
  document.querySelectorAll('.lang-card').forEach((card) => {
    card.addEventListener('click', () => {
      selectedLang = card.getAttribute('data-lang-code') || 'indic-auto';
      updateLanguageUI();
      saveLocalState();
    });
  });
  $('langBackBtn').addEventListener('click', () => {
    stopAllAudio();
    showScreen(langReturnScreen || 'welcome');
  });
  $('langContinueBtn').addEventListener('click', async () => {
    if (navBusy) return;
    navBusy = true;
    stopAllAudio();
    try {
      await ensureSession();
      if (langReturnScreen === 'voice' || langReturnScreen === 'details') {
        showScreen(langReturnScreen);
      } else {
        $('safetyCheckView').hidden = false;
        $('emergencyView').hidden = true;
        showScreen('emergency');
      }
    } finally {
      navBusy = false;
    }
  });

  // Screen 3: Emergency & Safety Check
  $('emergencyBackBtn').addEventListener('click', () => {
    stopAllAudio();
    if (lastClaim && lastClaim.paused_for_injury) {
      $('safetyCheckView').hidden = true;
      $('emergencyView').hidden = false;
      return;
    }
    showScreen('language');
  });
  $('injuredBtn').addEventListener('click', async () => {
    if (navBusy || busy) return;
    navBusy = true;
    stopAllAudio();
    try {
      await ensureSession();
      $('safetyCheckView').hidden = true;
      $('emergencyView').hidden = false;
      if (!lastClaim || !lastClaim.paused_for_injury) {
        await sendText('Yes, someone is hurt');
      }
    } finally {
      navBusy = false;
    }
  });
  $('backToSafetyBtn').addEventListener('click', async () => {
    if (navBusy || busy) return;
    navBusy = true;
    stopAllAudio();
    try {
      if (lastClaim && lastClaim.paused_for_injury) {
        await sendText('continue', { skipSpeak: true });
      }
      $('emergencyView').hidden = true;
      $('safetyCheckView').hidden = false;
    } finally {
      navBusy = false;
    }
  });
  $('resumeAfterInjuryBtn').addEventListener('click', async () => {
    if (navBusy || busy) return;
    navBusy = true;
    stopAllAudio();
    try {
      const hadPause = Boolean(lastClaim && lastClaim.paused_for_injury);
      if (hadPause) {
        await sendText('continue', { skipSpeak: true });
      }
      $('emergencyView').hidden = true;
      $('safetyCheckView').hidden = false;
      showScreen('voice');
      if (hadPause && lastResponse && lastResponse.agent_text) {
        speak(lastResponse.agent_text);
      }
    } finally {
      navBusy = false;
    }
  });
  $('safeContinueBtn').addEventListener('click', async () => {
    if (navBusy || busy) return;
    navBusy = true;
    stopAllAudio();
    try {
      await ensureSession();
      if (lastClaim && lastClaim.fields && lastClaim.fields.anyone_hurt === null) {
        await sendText('No one is hurt', { skipSpeak: true });
      }
      if (!lastClaim || !lastClaim.paused_for_injury) {
        showScreen('voice');
        if (lastResponse && lastResponse.agent_text) speak(lastResponse.agent_text);
      } else if (lastResponse && lastResponse.agent_text) {
        speak(lastResponse.agent_text);
      }
    } finally {
      navBusy = false;
    }
  });

  // Screen 4: Voice Claim
  $('voiceHomeBtn').addEventListener('click', () => showScreen('welcome'));
  $('voiceLangBtn').addEventListener('click', () => openLanguagePicker('voice'));
  $('toggleDetailsBtn').addEventListener('click', () => {
    const expanded = $('toggleDetailsBtn').getAttribute('aria-expanded') === 'true';
    $('toggleDetailsBtn').setAttribute('aria-expanded', String(!expanded));
    $('claimDetailsPanel').hidden = expanded;
    $('detailsChevron').textContent = expanded ? 'expand_more' : 'expand_less';
  });
  $('viewAllFieldsBtn').addEventListener('click', () => showScreen('details'));
  $('correctByVoiceBtn').addEventListener('click', () => {
    openCorrectionDrawer();
    showScreen('readback');
  });
  $('repeatSpeechBtn').addEventListener('click', () => {
    if (!demoMode && lastResponse && lastResponse.agent_text) {
      speak(lastResponse.agent_text, true);
    } else {
      sendText('repeat');
    }
  });
  $('replayPromptBtn').addEventListener('click', () => {
    if (!demoMode && lastResponse && lastResponse.agent_text) {
      speak(lastResponse.agent_text, true);
    } else {
      sendText('repeat');
    }
  });
  $('retryMicBtn').addEventListener('click', () => setVoiceState('IDLE'));
  $('voiceTypedSend').addEventListener('click', () => {
    const v = $('voiceTypedInput').value;
    $('voiceTypedInput').value = '';
    sendText(v);
  });
  $('voiceTypedInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('voiceTypedSend').click();
  });

  // Screen 5: Claim Details & Follow-up
  $('detailsBackBtn').addEventListener('click', () => showScreen('voice'));
  $('detailsLangBtn').addEventListener('click', () => openLanguagePicker('details'));
  $('toggleSummaryBtn').addEventListener('click', () => {
    const expanded = $('toggleSummaryBtn').getAttribute('aria-expanded') === 'true';
    $('toggleSummaryBtn').setAttribute('aria-expanded', String(!expanded));
    $('summaryBody').hidden = expanded;
    $('summaryChevron').textContent = expanded ? 'expand_more' : 'expand_less';
  });
  $('detailsTypedSend').addEventListener('click', () => {
    const v = $('detailsTypedInput').value;
    $('detailsTypedInput').value = '';
    sendText(v);
  });
  $('detailsTypedInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('detailsTypedSend').click();
  });
  $('toReviewBtn').addEventListener('click', () => showScreen('readback'));

  // Screen 6: Read-back & Correction
  $('readbackBackBtn').addEventListener('click', () => {
    if (lastClaim && lastClaim.completed) showScreen('submitted');
    else showScreen('details');
  });
  $('playSummaryBtn').addEventListener('click', () => {
    const text = buildReadBackText(lastClaim) || (lastResponse && lastResponse.agent_text) || '';
    $('playbackStatus').textContent = demoMode ? 'Demo mode — text summary shown below' : 'Reading claim summary aloud...';
    speak(text, true);
  });
  $('repeatSummaryBtn').addEventListener('click', () => {
    const text = buildReadBackText(lastClaim) || (lastResponse && lastResponse.agent_text) || '';
    $('playbackStatus').textContent = demoMode ? 'Demo mode — text summary shown below' : 'Replaying summary from the beginning...';
    speak(text, true);
  });
  $('speakCorrectionBtn').addEventListener('click', openCorrectionDrawer);
  $('makeCorrectionFooterBtn').addEventListener('click', openCorrectionDrawer);
  $('speakCorrectionCalloutBtn').addEventListener('click', openCorrectionDrawer);
  $('confirmCorrectionBtn').addEventListener('click', () => {
    activeTargetField = null;
    sendText('yes, correct', { targetField: null });
  });
  $('readbackTypedSend').addEventListener('click', () => {
    const v = $('readbackTypedInput').value;
    $('readbackTypedInput').value = '';
    sendText(v);
  });
  $('readbackTypedInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') $('readbackTypedSend').click();
  });
  $('confirmClaimBtn').addEventListener('click', () => {
    if (!lastClaim) return;
    if (lastClaim.cancelled) {
      activeTargetField = null;
      sendText('start over', { targetField: null });
    } else if (lastResponse && lastResponse.ready_to_submit) {
      activeTargetField = null;
      sendText('submit', { targetField: null });
    } else if (lastClaim.missing && lastClaim.missing.length > 0) {
      showScreen('details');
    } else if (lastClaim.unconfirmed_ids && lastClaim.unconfirmed_ids.length > 0) {
      $('correctionCallout').hidden = false;
      $('correctionCallout').scrollIntoView({ behavior: 'smooth', block: 'center' });
    } else {
      openCorrectionDrawer();
    }
  });
  $('backToReceiptBtn').addEventListener('click', () => showScreen('submitted'));

  // Screen 7: Claim Submitted
  $('viewSummaryBtn').addEventListener('click', () => {
    render(lastResponse || { demo_mode: demoMode, claim: lastClaim, agent_text: '' }, {
      skipLog: true,
      skipSpeak: true,
      stayOnReadback: true,
    });
    showScreen('readback');
  });
  $('copySummaryBtn').addEventListener('click', async () => {
    const text = buildReceiptText(lastClaim);
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand('copy');
      } catch (_) {}
      document.body.removeChild(ta);
    }
    $('copySummaryLabel').textContent = 'Copied!';
    setTimeout(() => {
      $('copySummaryLabel').textContent = 'Copy report';
    }, 2000);
  });
  $('downloadSummaryBtn').addEventListener('click', async () => {
    try {
      const f = (lastClaim && lastClaim.fields) || {};
      const payload = { ...f, synthetic: true,
        third_party_vehicle_registration:
          lastClaim && lastClaim.third_party_vehicle_registration,
        narrative: ((lastClaim && lastClaim.transcript_log) || []).join(' ') };
      const res = await fetch('/api/claim/pdf', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload) });
      if (!res.ok) throw new Error('pdf failed');
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${(lastClaim && lastClaim.reference) || 'DHWANI-Claim'}.pdf`;
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
      return;
    } catch (_) { /* fall through to text receipt */ }
    const text = buildReceiptText(lastClaim);
    const ref = (lastClaim && lastClaim.reference) || 'DHWANI-Claim';
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${ref}.txt`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  });
  $('backHomeBtn').addEventListener('click', async () => {
    if (navBusy) return;
    navBusy = true;
    stopAllAudio();
    try {
      await resetForNewClaim();
      showScreen('welcome');
    } finally {
      navBusy = false;
    }
  });

  // Settings Modal
  function openSettings() {
    $('autoTtsToggle').checked = voiceOn;
    $('highContrastToggle').checked = highContrast;
    $('settingsModal').hidden = false;
  }
  $('settingsBtn').addEventListener('click', openSettings);
  $('voiceSettingsBtn').addEventListener('click', openSettings);
  $('closeSettingsBtn').addEventListener('click', () => {
    $('settingsModal').hidden = true;
  });
  $('saveSettingsBtn').addEventListener('click', () => {
    voiceOn = $('autoTtsToggle').checked;
    highContrast = $('highContrastToggle').checked;
    document.body.classList.toggle('high-contrast', highContrast);
    if (!voiceOn) {
      stopAllAudio();
    }
    $('settingsModal').hidden = true;
    saveLocalState();
  });

  window.addEventListener('pagehide', () => stopAllAudio());

  // Bind Push-to-Talk buttons across Screens 4, 5, 6
  function syncHandsFreeUI() {
    const t = $('handsFreeToggle');
    if (t) {
      t.setAttribute('aria-checked', String(handsFree));
      t.classList.toggle('is-on', handsFree);
    }
    const hint = $('handsFreeHint');
    if (hint) hint.textContent = handsFree
      ? 'Auto-listen after each reply — just speak after the question. Tap the mic to stop.'
      : 'Off — tap and hold the mic for each reply.';
    $('micStatusTitle').textContent = handsFree
      ? 'Hands-free listening' : 'Tap and hold to speak';
    $('micStatusSub').textContent = handsFree
      ? 'Speak after each question — tap mic to stop'
      : 'Release when finished speaking';
  }
  const hfToggle = $('handsFreeToggle');
  if (hfToggle) {
    hfToggle.addEventListener('click', () => {
      handsFree = !handsFree;
      syncHandsFreeUI();
      saveLocalState();
      if (handsFree) maybeHandsFreeListen();
    });
  }
  syncHandsFreeUI();
  bindPushToTalk('micPrimaryBtn', 'voice');
  bindPushToTalk('detailsMicBtn', 'details');
  bindPushToTalk('readbackMicBtn', 'readback');

  // --- Initialization --------------------------------------------------------
  (async function init() {
    updateLanguageUI();
    try {
      const h = await fetch('/api/health').then((res) => res.json());
      demoMode = Boolean(h.demo_mode);
      $('demoBannerWelcome').hidden = !demoMode;
      $('demoBannerVoice').hidden = !demoMode;

      let saved = null;
      try {
        saved = JSON.parse(sessionStorage.getItem(STORE_KEY) ||
                           localStorage.getItem(STORE_KEY) || 'null');
      } catch (_) {}

      if (saved && saved.sid && saved.claim) {
        sid = saved.sid;
        selectedLang = saved.selectedLang || 'indic-auto';
        voiceOn = saved.voiceOn !== undefined ? Boolean(saved.voiceOn) : true;
        highContrast = Boolean(saved.highContrast);
        handsFree = saved.handsFree !== undefined ? Boolean(saved.handsFree) : true;
        syncHandsFreeUI();
        document.body.classList.toggle('high-contrast', highContrast);
        updateLanguageUI();

        const c = saved.claim;
        const ready =
          !c.missing?.length &&
          !c.unconfirmed_ids?.length &&
          !c.paused_for_injury &&
          !c.completed;
        prevReadyToSubmit = ready;

        const restoredResp = {
          demo_mode: demoMode,
          agent_text:
            (saved.lastResponse && saved.lastResponse.agent_text) ||
            'Welcome back — continuing your claim.',
          ready_to_submit: ready,
          claim: c,
        };
        render(restoredResp, { skipLog: true, skipSpeak: true });
        if (Array.isArray(c.transcript_log)) {
          c.transcript_log.forEach((t) => appendLog('you', t));
        }

        const filledCount = FIELD_ORDER.filter((k) => formatFieldValue(k, c.fields[k]) !== null).length;
        if (filledCount > 0 && !c.completed) {
          $('resumeCard').hidden = false;
          $('resumeSummaryText').textContent =
            `Welcome back — ${filledCount} of ${FIELD_ORDER.length} claim details captured so far. Resume where you left off.`;
        }

        if (c.completed && c.reference) {
          showScreen('submitted');
        } else if (c.paused_for_injury) {
          showScreen('emergency');
        } else if (saved.currentScreen && SCREEN_IDS.includes(saved.currentScreen) && saved.currentScreen !== 'welcome') {
          showScreen(saved.currentScreen);
        } else {
          showScreen('welcome');
        }
        return;
      }

      const r = await postJSON('/api/session', {});
      sid = r.session_id;
      render(r, { skipSpeak: true });
      showScreen('welcome');
    } catch (_) {
      $('agentQuestionText').textContent = 'Could not reach the server. Please refresh.';
      $('voiceConnDot').className = 'inline-block w-2 h-2 rounded-full bg-err-red';
      $('voiceConnText').textContent = 'Offline';
    }
  })();
})();
