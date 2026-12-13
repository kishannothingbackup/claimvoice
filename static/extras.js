/* DHWANI judge demo & insurer page (/demo).
   CSP-safe: no inline script/style, no innerHTML — every server or user
   string reaches the page through textContent. */
(function () {
  'use strict';

  var FIELD_ORDER = [
    'policy_number', 'vehicle_number', 'incident_datetime', 'location',
    'damaged_parts', 'third_party', 'third_party_vehicle_registration',
    'anyone_hurt'
  ];
  var FIELD_LABELS = {
    policy_number: 'Policy number',
    vehicle_number: 'Vehicle number',
    incident_datetime: 'Date and time of accident',
    location: 'Location',
    damaged_parts: 'Damaged parts',
    third_party: 'Third party involved',
    third_party_vehicle_registration: 'Other vehicle registration',
    anyone_hurt: 'Anyone hurt'
  };
  var STATUSES = [
    'Submitted', 'Under Review', 'Surveyor Assigned',
    'Approved', 'Rejected', 'Settled'
  ];
  var LANGUAGE_NAMES = {
    'en-IN': 'English', 'hi-IN': 'Hindi', 'ml-IN': 'Malayalam',
    'ta-IN': 'Tamil', 'te-IN': 'Telugu', 'kn-IN': 'Kannada',
    'bn-IN': 'Bengali', 'pa-IN': 'Punjabi', 'gu-IN': 'Gujarati',
    'or-IN': 'Odia'
  };
  var SESSION_KEY = 'claimvoice_session_v3';
  var PHOTO_KEY = 'claimvoice_demo_photo_v1';
  var REFERENCE_RE = /^CV-\d{4}-[A-Z0-9]{4}$/;

  function $(id) { return document.getElementById(id); }

  function make(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (className) node.className = className;
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function setStatus(id, message, isError) {
    var node = $(id);
    node.textContent = message || '';
    node.classList.toggle('error', Boolean(isError));
  }

  function formatValue(value) {
    if (value === null || value === undefined || value === '' ||
        (Array.isArray(value) && value.length === 0)) return '—';
    if (typeof value === 'boolean') return value ? 'Yes' : 'No';
    if (Array.isArray(value)) return value.join(', ');
    return String(value);
  }

  function isFilled(value) {
    return !(value === null || value === undefined || value === '' ||
             (Array.isArray(value) && value.length === 0));
  }

  function fetchJSON(url, options) {
    return fetch(url, options).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) {
          var detail = data && data.detail ? String(data.detail) : ('HTTP ' + res.status);
          throw new Error(detail);
        }
        return data;
      });
    });
  }

  function postJSON(url, body, method) {
    return fetchJSON(url, {
      method: method || 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
  }

  /* ------------------------------------------------------------------ */
  /* 1. Traffic noise (WebAudio loop + gain) and noisy simulation        */
  /* ------------------------------------------------------------------ */

  var audioCtx = null;
  var noiseBuffer = null;
  var noiseSource = null;
  var noiseGainNode = null;
  var noisePlaying = false;

  function gainValue() {
    return Number($('noiseGain').value) / 100;
  }

  function stopNoise(message) {
    if (noiseSource) {
      try { noiseSource.stop(); } catch (e) { /* already stopped */ }
      try { noiseSource.disconnect(); } catch (e) { /* noop */ }
      noiseSource = null;
    }
    noisePlaying = false;
    var btn = $('noisePlayBtn');
    btn.textContent = 'Play traffic noise';
    btn.setAttribute('aria-pressed', 'false');
    if (message) setStatus('noiseStatus', message);
  }

  function startNoise() {
    var AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) {
      setStatus('noiseStatus',
        'This browser does not support WebAudio, so the noise loop cannot play here. ' +
        'The simulation below still works.', true);
      return;
    }
    if (!audioCtx) audioCtx = new AudioCtor();
    var btn = $('noisePlayBtn');
    btn.disabled = true;
    setStatus('noiseStatus', 'Loading traffic noise…');

    var ready = noiseBuffer
      ? Promise.resolve(noiseBuffer)
      : fetch('/api/demo/noise.wav')
          .then(function (res) {
            if (!res.ok) throw new Error('HTTP ' + res.status);
            return res.arrayBuffer();
          })
          .then(function (bytes) { return audioCtx.decodeAudioData(bytes); })
          .then(function (buffer) { noiseBuffer = buffer; return buffer; });

    ready.then(function (buffer) {
      return audioCtx.resume().then(function () { return buffer; });
    }).then(function (buffer) {
      noiseSource = audioCtx.createBufferSource();
      noiseSource.buffer = buffer;
      noiseSource.loop = true;
      noiseGainNode = audioCtx.createGain();
      noiseGainNode.gain.value = gainValue();
      noiseSource.connect(noiseGainNode);
      noiseGainNode.connect(audioCtx.destination);
      noiseSource.start();
      noisePlaying = true;
      btn.disabled = false;
      btn.textContent = 'Stop traffic noise';
      btn.setAttribute('aria-pressed', 'true');
      setStatus('noiseStatus',
        'Playing generated traffic noise on a loop at ' + $('noiseGain').value +
        '% volume. Imagine filing the claim over this — then run the simulation.');
    }).catch(function (err) {
      btn.disabled = false;
      stopNoise(null);
      setStatus('noiseStatus', 'Could not play the noise: ' + err.message, true);
    });
  }

  $('noisePlayBtn').addEventListener('click', function () {
    if (noisePlaying) stopNoise('Noise stopped.');
    else startNoise();
  });

  $('noiseGain').addEventListener('input', function () {
    $('noiseGainOut').textContent = $('noiseGain').value + '%';
    if (noiseGainNode && audioCtx) {
      noiseGainNode.gain.setTargetAtTime(gainValue(), audioCtx.currentTime, 0.03);
    }
  });

  function normalised(value) {
    if (Array.isArray(value)) {
      return value.map(function (v) { return String(v).toLowerCase().trim(); }).sort().join('|');
    }
    if (typeof value === 'string') return value.toLowerCase().trim();
    return String(value);
  }

  function renderNoisy(data) {
    var wrap = $('noisyResults');
    clear(wrap);
    var verdict = $('noisyVerdict');
    clear(verdict);
    verdict.hidden = false;

    var clean = data.extraction || {};
    var variants = Array.isArray(data.variants) ? data.variants : [];

    var heardHeading = make('h3', 'What recognition might hear');
    wrap.appendChild(heardHeading);
    var list = make('ul');
    var originalItem = make('li');
    originalItem.appendChild(make('strong', 'Clean: '));
    originalItem.appendChild(make('span', data.original, 'variant-text'));
    list.appendChild(originalItem);
    variants.forEach(function (variant) {
      var item = make('li');
      item.appendChild(make('strong',
        variant.level.charAt(0).toUpperCase() + variant.level.slice(1) + ' noise: '));
      item.appendChild(make('span', variant.text, 'variant-text'));
      list.appendChild(item);
    });
    wrap.appendChild(list);
    if (data.language) {
      wrap.appendChild(make('p',
        'Detected language of the clean sentence: ' +
        (LANGUAGE_NAMES[data.language] || data.language) + ' (' + data.language + ').',
        'status'));
    }

    /* Union of extracted fields, in claim order first. */
    var keys = FIELD_ORDER.filter(function (key) {
      return isFilled(clean[key]) || variants.some(function (v) {
        return v.extraction && isFilled(v.extraction[key]);
      });
    });
    variants.concat([{ extraction: clean }]).forEach(function (v) {
      Object.keys(v.extraction || {}).forEach(function (key) {
        if (keys.indexOf(key) === -1) keys.push(key);
      });
    });

    var survived = variants.map(function () { return 0; });
    var cleanCount = FIELD_ORDER.filter(function (k) { return isFilled(clean[k]); }).length;

    if (keys.length) {
      var tableWrap = make('div', null, 'table-wrap');
      tableWrap.setAttribute('tabindex', '0');
      tableWrap.setAttribute('role', 'region');
      tableWrap.setAttribute('aria-label', 'Extracted fields comparison, scrollable');
      var table = make('table');
      table.appendChild(make('caption',
        'Extracted fields: clean transcript vs noisy variants'));
      var thead = make('thead');
      var headRow = make('tr');
      headRow.appendChild(make('th', 'Field'));
      headRow.appendChild(make('th', 'Clean'));
      variants.forEach(function (variant) {
        headRow.appendChild(make('th',
          variant.level.charAt(0).toUpperCase() + variant.level.slice(1) + ' noise'));
      });
      Array.prototype.forEach.call(headRow.children, function (th) {
        th.setAttribute('scope', 'col');
      });
      thead.appendChild(headRow);
      table.appendChild(thead);

      var tbody = make('tbody');
      keys.forEach(function (key) {
        var row = make('tr');
        var rowHead = make('th', FIELD_LABELS[key] || key);
        rowHead.setAttribute('scope', 'row');
        row.appendChild(rowHead);
        row.appendChild(make('td', formatValue(clean[key])));
        variants.forEach(function (variant, index) {
          var value = variant.extraction ? variant.extraction[key] : undefined;
          var cell = make('td');
          var state, className;
          if (isFilled(clean[key]) && isFilled(value) &&
              normalised(clean[key]) === normalised(value)) {
            state = 'Survived'; className = 'cell-ok'; survived[index] += 1;
          } else if (isFilled(clean[key]) && !isFilled(value)) {
            state = 'Lost'; className = 'cell-lost';
          } else if (!isFilled(clean[key]) && isFilled(value)) {
            state = 'Appeared only in noise'; className = 'cell-changed';
          } else {
            state = 'Changed'; className = 'cell-changed';
          }
          cell.className = className;
          cell.appendChild(make('span', formatValue(value)));
          cell.appendChild(make('span', state, 'cell-state'));
          row.appendChild(cell);
        });
        tbody.appendChild(row);
      });
      table.appendChild(tbody);
      tableWrap.appendChild(table);
      wrap.appendChild(tableWrap);
    }

    /* Honest verdict — counts first, caveats always. */
    verdict.appendChild(make('h3', 'Honest verdict'));
    var points = make('ul');
    if (data.extraction_available === false) {
      points.appendChild(make('li',
        'The deterministic extractor is unavailable on the server right now, so no ' +
        'extraction comparison can be shown. The corrupted transcripts above are still real.'));
    } else if (cleanCount === 0) {
      points.appendChild(make('li',
        'The extractor found no claim fields even in the clean sentence. That is a real ' +
        'limitation of the deterministic fallback — try the sample format (policy number, ' +
        'vehicle plate, place, damage, injuries) to see it work.'));
    } else {
      variants.forEach(function (variant, index) {
        points.appendChild(make('li',
          variant.level.charAt(0).toUpperCase() + variant.level.slice(1) + ' noise: ' +
          survived[index] + ' of ' + cleanCount +
          ' clean fields survived unchanged.'));
      });
      ['policy_number', 'vehicle_number'].forEach(function (key) {
        if (!isFilled(clean[key])) return;
        var states = variants.map(function (variant) {
          var value = variant.extraction ? variant.extraction[key] : undefined;
          if (!isFilled(value)) return variant.level + ': lost';
          return variant.level + (normalised(value) === normalised(clean[key])
            ? ': intact' : ': altered to ' + formatValue(value));
        });
        points.appendChild(make('li',
          (FIELD_LABELS[key]) + ' (' + formatValue(clean[key]) + ') — ' +
          states.join('; ') + '.'));
      });
    }
    points.appendChild(make('li',
      'This simulates recognition errors on the transcript; it is not live speech ' +
      'recognition on the audio loop.'));
    points.appendChild(make('li',
      'Extraction shown is the deterministic regex fallback. The live flow also uses LLM ' +
      'extraction and reads policy and vehicle numbers back character by character for ' +
      'confirmation, so a noise-mangled ID is caught and corrected — never silently filed.'));
    verdict.appendChild(points);
  }

  $('noisyRunBtn').addEventListener('click', function () {
    var text = $('noisyText').value.trim();
    if (!text) {
      setStatus('noisyStatus', 'Type a claim sentence first.', true);
      $('noisyText').focus();
      return;
    }
    var btn = $('noisyRunBtn');
    btn.disabled = true;
    setStatus('noisyStatus', 'Running the simulation…');
    postJSON('/api/demo/noisy', { text: text })
      .then(function (data) {
        renderNoisy(data);
        setStatus('noisyStatus', 'Simulation complete — comparison and verdict below.');
      })
      .catch(function (err) {
        setStatus('noisyStatus', 'Simulation failed: ' + err.message, true);
      })
      .then(function () { btn.disabled = false; });
  });

  /* ------------------------------------------------------------------ */
  /* 2. Insurer view                                                     */
  /* ------------------------------------------------------------------ */

  function formatSubmitted(value) {
    if (!value) return '—';
    var date = new Date(value);
    if (isNaN(date.getTime())) return String(value);
    return date.toLocaleString('en-IN', {
      day: 'numeric', month: 'short', year: 'numeric',
      hour: 'numeric', minute: '2-digit'
    });
  }

  function renderInsurer(claims) {
    var wrap = $('insurerTableWrap');
    clear(wrap);
    if (!claims.length) {
      wrap.appendChild(make('p', 'No claims in the demo store yet.'));
      return;
    }
    var table = make('table');
    table.appendChild(make('caption',
      'Claims received by the insurer (demo store, resets on server restart)'));
    var thead = make('thead');
    var headRow = make('tr');
    ['Reference', 'Claimant', 'Vehicle', 'Location', 'Submitted', 'Status', 'Update']
      .forEach(function (label) {
        var th = make('th', label);
        th.setAttribute('scope', 'col');
        headRow.appendChild(th);
      });
    thead.appendChild(headRow);
    table.appendChild(thead);

    var tbody = make('tbody');
    claims.forEach(function (claim) {
      var fields = claim.fields || {};
      var row = make('tr');

      var refCell = make('td');
      refCell.appendChild(make('strong', claim.reference || '—'));
      if (claim.synthetic) {
        refCell.appendChild(document.createTextNode(' '));
        refCell.appendChild(make('span', 'Synthetic demo claim', 'badge'));
      }
      if (claim.possible_duplicate) {
        refCell.appendChild(document.createTextNode(' '));
        var dupBadge = make('span', 'Possible duplicate', 'badge badge-duplicate');
        var others = (claim.duplicate_of || []).join(', ');
        dupBadge.title = 'Same vehicle and incident date as ' + others +
          '. Flagged for insurer review.';
        refCell.appendChild(dupBadge);
      }
      if (claim.review_flags && claim.review_flags.length) {
        refCell.appendChild(document.createTextNode(' '));
        refCell.appendChild(make('span',
          'Needs review (' + claim.review_flags.length + ')', 'badge badge-duplicate'));
        var flagList = make('ul', null, 'flag-list');
        claim.review_flags.forEach(function (flag) {
          flagList.appendChild(make('li', flag.reason));
        });
        refCell.appendChild(flagList);
      }
      if (claim.reconstruction && claim.reconstruction.svg) {
        var rec = claim.reconstruction;
        refCell.appendChild(make('div', 'Reconstruction: ' + rec.label +
          ' (' + rec.confidence + ')', 'flag-list'));
        var img = make('img', null, 'recon-img');
        img.src = 'data:image/svg+xml;charset=utf-8,' +
          encodeURIComponent(rec.svg);
        img.alt = rec.label + '. Schematic, not to scale.';
        img.width = 320;
        refCell.appendChild(img);
        var tl = make('ol', null, 'flag-list');
        (rec.timeline || []).forEach(function (step) {
          tl.appendChild(make('li', step.stage + ': ' + step.text));
        });
        refCell.appendChild(tl);
      }
      row.appendChild(refCell);
      row.appendChild(make('td', formatValue(claim.claimant_name)));
      row.appendChild(make('td', formatValue(fields.vehicle_number)));
      row.appendChild(make('td', formatValue(fields.location)));
      row.appendChild(make('td', formatSubmitted(claim.submitted_at)));

      var statusCell = make('td');
      var select = make('select');
      select.setAttribute('aria-label', 'Status for claim ' + claim.reference);
      var options = STATUSES.slice();
      if (claim.status && options.indexOf(claim.status) === -1) options.push(claim.status);
      options.forEach(function (status) {
        var option = make('option', status);
        option.value = status;
        if (status === claim.status) option.selected = true;
        select.appendChild(option);
      });
      select.dataset.current = claim.status || '';
      statusCell.appendChild(select);
      row.appendChild(statusCell);

      var actionCell = make('td');
      var updateBtn = make('button', 'Update');
      updateBtn.type = 'button';
      updateBtn.setAttribute('aria-label', 'Update status for claim ' + claim.reference);
      updateBtn.addEventListener('click', function () {
        var next = select.value;
        if (next === select.dataset.current) {
          setStatus('insurerStatus',
            'Claim ' + claim.reference + ' is already "' + next + '" — nothing to change.');
          return;
        }
        updateBtn.disabled = true;
        select.disabled = true;
        setStatus('insurerStatus', 'Updating claim ' + claim.reference + '…');
        postJSON('/api/insurer/claims/' + encodeURIComponent(claim.reference) + '/status',
                 { status: next }, 'PATCH')
          .then(function (updated) {
            select.dataset.current = updated.status;
            select.value = updated.status;
            setStatus('insurerStatus',
              'Claim ' + claim.reference + ' is now "' + updated.status + '".');
          })
          .catch(function (err) {
            select.value = select.dataset.current;
            setStatus('insurerStatus',
              'Could not update claim ' + claim.reference + ': ' + err.message +
              ' Status left as "' + select.dataset.current + '".', true);
          })
          .then(function () {
            updateBtn.disabled = false;
            select.disabled = false;
          });
      });
      actionCell.appendChild(updateBtn);
      row.appendChild(actionCell);
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
  }

  function loadAnalytics() {
    fetchJSON('/api/insurer/analytics').then(function (a) {
      var strip = $('analyticsStrip');
      if (!strip) return;
      clear(strip);
      var langs = Object.keys(a.languages || {}).map(function (k) {
        return (LANGUAGE_NAMES[k] || k) + ' ' + a.languages[k];
      }).join(' · ');
      [['Total claims', a.total_claims],
       ['Avg completion', a.avg_completion_pct + '%'],
       ['Languages', langs || '—'],
       ['Injury claims', a.injury_claims],
       ['Flagged for review', a.flagged_for_review]
      ].forEach(function (pair) {
        var stat = make('div', null, 'stat');
        stat.appendChild(make('b', pair[1]));
        stat.appendChild(make('span', pair[0]));
        strip.appendChild(stat);
      });
    }).catch(function () { /* analytics is decorative; table still loads */ });
  }

  function loadInsurer() {
    loadAnalytics();
    setStatus('insurerStatus', 'Loading claims…');
    fetchJSON('/api/insurer/claims')
      .then(function (data) {
        var claims = (data && data.claims) || [];
        renderInsurer(claims);
        setStatus('insurerStatus',
          claims.length + (claims.length === 1 ? ' claim' : ' claims') +
          ' in the demo store. Seeded rows are synthetic.');
      })
      .catch(function (err) {
        setStatus('insurerStatus', 'Could not load claims: ' + err.message, true);
      });
  }

  $('insurerRefreshBtn').addEventListener('click', loadInsurer);

  /* User-facing status lookup by receipt reference. */
  function checkClaimStatus() {
    var ref = (function (v) {
      var compact = String(v || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
      var m = compact.match(/^(?:CLM)?(\d{8})$/);
      if (m) return 'CLM-' + m[1];
      m = compact.match(/^CV(\d{4})([A-Z0-9]{4})$/);
      if (m) return 'CV-' + m[1] + '-' + m[2];
      return String(v || '').trim().toUpperCase();
    })($('statusRefInput').value);
    if (!ref) {
      setStatus('statusLookupResult',
        'Type the reference number from your claim receipt first.', true);
      return;
    }
    setStatus('statusLookupResult', 'Checking claim ' + ref + '…');
    fetchJSON('/api/claim/status/' + encodeURIComponent(ref))
      .then(function (data) {
        var msg = 'Claim ' + data.reference + ': ' + data.status + '.';
        if (data.submitted_at) {
          msg += ' Submitted ' + formatSubmitted(data.submitted_at) + '.';
        }
        if (data.possible_duplicate) {
          msg += ' A possible duplicate was flagged for insurer review.';
        }
        msg += ' Approval, amount and fault are decided after inspection.';
        setStatus('statusLookupResult', msg);
        var tl = $('statusTimeline');
        clear(tl);
        (data.timeline || []).forEach(function (step) {
          var li = make('li', step.stage, step.state);
          if (step.state === 'current') li.setAttribute('aria-current', 'step');
          tl.appendChild(li);
        });
        var shareText = 'DHWANI claim ' + data.reference + ': ' + data.status +
          '. Track it at ' + location.origin + '/demo (synthetic demo data).';
        var shareBtn = $('shareStatusBtn');
        shareBtn.disabled = false;
        shareBtn.onclick = function () {
          if (navigator.share) { navigator.share({ text: shareText }).catch(function () {}); }
          else if (navigator.clipboard) {
            navigator.clipboard.writeText(shareText).then(function () {
              setStatus('statusLookupResult', msg + ' Summary copied to share.');
            });
          }
        };
        var wa = $('shareStatusWa');
        wa.href = 'https://wa.me/?text=' + encodeURIComponent(shareText);
        wa.hidden = false;
      })
      .catch(function () {
        var local = null;
        try {
          var receipts = JSON.parse(localStorage.getItem('dhwani_claim_receipts_v1') || '[]');
          local = receipts.find(function (r) {
            return String(r.reference || '').toUpperCase() === ref;
          }) || null;
        } catch (_) {}
        if (local) {
          setStatus('statusLookupResult',
            'Claim ' + ref + ': ' + (local.status || 'Submitted') +
            ' (receipt saved on this device; the demo server store may have reset). ' +
            'Approval, amount and fault are decided after inspection.');
          var tl = $('statusTimeline');
          clear(tl);
          ['Submitted', 'Under Review', 'Surveyor Assigned', 'Settled'].forEach(function (stage, i) {
            var li = make('li', stage, i === 0 ? 'current' : 'upcoming');
            if (i === 0) li.setAttribute('aria-current', 'step');
            tl.appendChild(li);
          });
          return;
        }
        setStatus('statusLookupResult',
          'We could not find a claim with reference "' + ref + '". ' +
          'Please check the reference on your claim receipt and try again.', true);
      });
  }

  $('statusCheckBtn').addEventListener('click', checkClaimStatus);
  $('statusRefInput').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') checkClaimStatus();
  });

  /* ------------------------------------------------------------------ */
  /* 3. Claim PDF (session claim or synthetic sample)                    */
  /* ------------------------------------------------------------------ */

  var SAMPLE_CLAIM = {
    synthetic: true,
    claimant_name: 'Demo Claimant (synthetic sample)',
    language: 'en-IN',
    status: 'Submitted',
    policy_number: 'DEMO123456',
    vehicle_number: 'KL 07 AB 1234',
    incident_datetime: '2026-12-12 18:40 IST',
    location: 'Near Kaloor signal, Kochi (demo)',
    damaged_parts: ['front bumper', 'headlight'],
    third_party: true,
    third_party_vehicle_registration: 'KL 39 CD 5678',
    anyone_hurt: false,
    narrative: 'Signal pe peeche se car ne maara near Kaloor signal, ' +
      'front bumper and headlight damaged, no one hurt (synthetic demo).'
  };

  function sessionClaim() {
    var saved = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(SESSION_KEY) || 'null');
    } catch (e) { return null; }
    if (!saved || !saved.claim || !saved.claim.fields) return null;
    var claim = saved.claim;
    var fields = claim.fields;
    var flat = {};
    FIELD_ORDER.forEach(function (key) {
      if (isFilled(fields[key])) flat[key] = fields[key];
    });
    /* The other vehicle's plate lives on the claim, not in fields. */
    if (!isFilled(flat.third_party_vehicle_registration) &&
        isFilled(claim.third_party_vehicle_registration)) {
      flat.third_party_vehicle_registration = claim.third_party_vehicle_registration;
    }
    var filled = Object.keys(flat).length;
    if (!filled) return null;
    var language = claim.preferred_language || saved.selectedLang;
    if (language && /^[a-z]{2}-IN$/i.test(language)) flat.language = language;
    /* Only insurer-format references may go on the PDF; the in-tab claim
       reference is a different format, so the PDF gets a fresh demo one. */
    if (claim.reference && REFERENCE_RE.test(claim.reference)) {
      flat.reference = claim.reference;
    }
    if (Array.isArray(claim.transcript_log) && claim.transcript_log.length) {
      flat.narrative = claim.transcript_log.join(' ').slice(0, 4000);
    }
    return { payload: flat, filled: filled, completed: Boolean(claim.completed) };
  }

  function renderPdfPreview(payload, heading) {
    var wrap = $('pdfPreview');
    clear(wrap);
    wrap.appendChild(make('h3', heading));
    var dl = make('dl', null, 'summary');
    FIELD_ORDER.forEach(function (key) {
      dl.appendChild(make('dt', FIELD_LABELS[key]));
      dl.appendChild(make('dd', formatValue(payload[key])));
    });
    wrap.appendChild(dl);
  }

  var myClaim = sessionClaim();
  if (myClaim) {
    setStatus('pdfSource',
      'Found a claim in this tab (' + myClaim.filled + ' field' +
      (myClaim.filled === 1 ? '' : 's') + ' filled' +
      (myClaim.completed ? ', submitted' : ', in progress') +
      '). Its PDF uses exactly the fields below; the synthetic sample stays available too.');
    renderPdfPreview(myClaim.payload, 'Your claim in this tab');
    $('pdfSessionBtn').disabled = false;
  } else {
    setStatus('pdfSource',
      'No claim found in this tab yet — start one on the main page, or download the ' +
      'synthetic sample below to see the format.');
    renderPdfPreview(SAMPLE_CLAIM, 'Synthetic sample claim (not a real claim)');
  }

  function downloadPdf(payload, label) {
    var sessionBtn = $('pdfSessionBtn');
    var sampleBtn = $('pdfSampleBtn');
    sessionBtn.disabled = true;
    sampleBtn.disabled = true;
    setStatus('pdfStatus', 'Generating the ' + label + ' PDF…');
    fetch('/api/claim/pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (res) {
      if (!res.ok) {
        return res.json().catch(function () { return null; }).then(function (data) {
          throw new Error(data && data.detail ? String(data.detail) : 'HTTP ' + res.status);
        });
      }
      var disposition = res.headers.get('Content-Disposition') || '';
      var match = disposition.match(/filename="([^"]+)"/);
      var filename = match ? match[1] : 'dhwani-claim.pdf';
      return res.blob().then(function (blob) { return { blob: blob, filename: filename }; });
    }).then(function (result) {
      var url = URL.createObjectURL(result.blob);
      var link = make('a');
      link.href = url;
      link.download = result.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
      setStatus('pdfStatus', 'Downloaded ' + result.filename + ' (' + label + ').');
    }).catch(function (err) {
      setStatus('pdfStatus', 'PDF download failed: ' + err.message, true);
    }).then(function () {
      sampleBtn.disabled = false;
      sessionBtn.disabled = !myClaim;
    });
  }

  $('pdfSessionBtn').addEventListener('click', function () {
    var fresh = sessionClaim();
    if (!fresh) {
      setStatus('pdfStatus',
        'The claim in this tab is no longer available — the synthetic sample still works.', true);
      return;
    }
    myClaim = fresh;
    downloadPdf(fresh.payload, 'your claim');
  });
  $('pdfSampleBtn').addEventListener('click', function () {
    downloadPdf(SAMPLE_CLAIM, 'synthetic sample');
  });

  /* ------------------------------------------------------------------ */
  /* 4a. Optional geolocation — page only, never sent or stored          */
  /* ------------------------------------------------------------------ */

  var sharedLocation = null;

  $('geoBtn').addEventListener('click', function () {
    if (!navigator.geolocation) {
      setStatus('geoStatus', 'This browser does not support geolocation.', true);
      return;
    }
    var btn = $('geoBtn');
    btn.disabled = true;
    setStatus('geoStatus',
      'Asking your browser for location — it will prompt you first. Nothing is sent anywhere.');
    navigator.geolocation.getCurrentPosition(
      function (position) {
        btn.disabled = false;
        sharedLocation = {
          latitude: position.coords.latitude,
          longitude: position.coords.longitude,
          accuracy: position.coords.accuracy,
          at: new Date(position.timestamp)
        };
        var wrap = $('geoResult');
        clear(wrap);
        var dl = make('dl', null, 'summary');
        dl.appendChild(make('dt', 'Latitude'));
        dl.appendChild(make('dd', sharedLocation.latitude.toFixed(6)));
        dl.appendChild(make('dt', 'Longitude'));
        dl.appendChild(make('dd', sharedLocation.longitude.toFixed(6)));
        dl.appendChild(make('dt', 'Accuracy'));
        dl.appendChild(make('dd', 'about ' + Math.round(sharedLocation.accuracy) + ' metres'));
        dl.appendChild(make('dt', 'Measured at'));
        dl.appendChild(make('dd', sharedLocation.at.toLocaleString('en-IN')));
        wrap.appendChild(dl);
        $('geoClearBtn').disabled = false;
        setStatus('geoStatus',
          'Location shown on this page only. It has not been sent to the server or stored — ' +
          'clear it any time.');
      },
      function (error) {
        btn.disabled = false;
        var messages = {
          1: 'Location permission was denied. That is fine — a landmark name is enough for a claim.',
          2: 'Location is unavailable right now. A landmark name is enough for a claim.',
          3: 'Location request timed out. You can try again, or just name a landmark.'
        };
        setStatus('geoStatus',
          messages[error.code] || 'Location could not be read.', true);
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 }
    );
  });

  $('geoClearBtn').addEventListener('click', function () {
    sharedLocation = null;
    clear($('geoResult'));
    $('geoClearBtn').disabled = true;
    setStatus('geoStatus',
      'Location cleared. It was only ever on this page — nothing was sent or stored.');
  });

  /* ------------------------------------------------------------------ */
  /* 4b. Damage photo — session storage only, never uploaded             */
  /* ------------------------------------------------------------------ */

  function showPhoto(name, dataUrl, stored) {
    var figure = $('photoFigure');
    $('photoPreview').src = dataUrl;
    $('photoCaption').textContent =
      name + (stored
        ? ' — kept in this tab’s session storage only, not uploaded.'
        : ' — preview only (too large for session storage), not uploaded.');
    figure.hidden = false;
    $('photoRemoveBtn').disabled = false;
  }

  (function restorePhoto() {
    var saved = null;
    try {
      saved = JSON.parse(sessionStorage.getItem(PHOTO_KEY) || 'null');
    } catch (e) { saved = null; }
    if (saved && typeof saved.dataUrl === 'string' &&
        saved.dataUrl.indexOf('data:image/') === 0) {
      showPhoto(saved.name || 'Attached photo', saved.dataUrl, true);
      setStatus('photoStatus',
        'Restored the photo you attached earlier in this tab. It has not been uploaded.');
    }
  })();

  $('photoInput').addEventListener('change', function () {
    var file = $('photoInput').files && $('photoInput').files[0];
    if (!file) return;
    if (file.type.indexOf('image/') !== 0) {
      setStatus('photoStatus', 'That file is not an image — please choose a photo.', true);
      $('photoInput').value = '';
      return;
    }
    var reader = new FileReader();
    reader.onload = function () {
      var dataUrl = String(reader.result);
      var stored = true;
      try {
        sessionStorage.setItem(PHOTO_KEY,
          JSON.stringify({ name: file.name, dataUrl: dataUrl }));
      } catch (e) {
        stored = false;
      }
      showPhoto(file.name, dataUrl, stored);
      setStatus('photoStatus', stored
        ? 'Photo attached for this tab only (' + Math.max(1, Math.round(file.size / 1024)) +
          ' KB). It is not uploaded anywhere.'
        : 'Photo preview shown, but it is too large to keep in session storage. ' +
          'It is still not uploaded anywhere.', !stored);
    };
    reader.onerror = function () {
      setStatus('photoStatus', 'That photo could not be read.', true);
    };
    reader.readAsDataURL(file);
  });

  $('photoRemoveBtn').addEventListener('click', function () {
    try { sessionStorage.removeItem(PHOTO_KEY); } catch (e) { /* noop */ }
    $('photoInput').value = '';
    $('photoPreview').removeAttribute('src');
    $('photoCaption').textContent = '';
    $('photoFigure').hidden = true;
    $('photoRemoveBtn').disabled = true;
    setStatus('photoStatus', 'Photo removed from this tab. It was never uploaded.');
  });

  /* ------------------------------------------------------------------ */
  /* 5. Language switch, turn by turn                                    */
  /* ------------------------------------------------------------------ */

  var HINDI_EXAMPLE =
    'Mujhe chot nahi lagi, meri gaadi ka bumper damage ho gaya hai. ' +
    'Kya aap bataiye claim kaise karna hai?';
  var MALAYALAM_EXAMPLE =
    'Enikku parikkilla, ente vandi Kaloor signalinu aduthu idichu, ' +
    'bumperum headlightum damage aayi.';
  var METHOD_LABELS = {
    'script': 'Indian script detected',
    'romanised': 'romanised keywords',
    'english-or-default': 'English or default',
    'default': 'default (empty turn)'
  };
  var langTurnCount = 0;
  var lastLanguage = null;
  var langTbody = null;

  function ensureLangTable() {
    if (langTbody) return langTbody;
    var wrap = $('langHistoryWrap');
    var table = make('table');
    table.appendChild(make('caption', 'Language detected on each typed turn'));
    var thead = make('thead');
    var headRow = make('tr');
    ['Turn', 'What was typed', 'Detected language', 'How', 'Scores'].forEach(function (label) {
      var th = make('th', label);
      th.setAttribute('scope', 'col');
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);
    langTbody = make('tbody');
    table.appendChild(langTbody);
    wrap.appendChild(table);
    return langTbody;
  }

  function sendLanguageTurn(text) {
    var trimmed = (text || '').trim();
    if (!trimmed) {
      setStatus('langStatus', 'Type a turn first, or use one of the examples.', true);
      $('langText').focus();
      return;
    }
    var buttons = [$('langSendBtn'), $('langHiBtn'), $('langMlBtn')];
    buttons.forEach(function (b) { b.disabled = true; });
    setStatus('langStatus', 'Detecting language…');
    postJSON('/api/demo/language', { text: trimmed })
      .then(function (data) {
        langTurnCount += 1;
        var code = data.language || 'en-IN';
        var name = LANGUAGE_NAMES[code] || code;
        var scores = data.scores || {};
        var scoreText = Object.keys(scores).length
          ? Object.keys(scores).map(function (key) {
              return key + ' ' + scores[key];
            }).join(' · ')
          : '—';
        var row = make('tr');
        row.appendChild(make('td', String(langTurnCount)));
        row.appendChild(make('td', trimmed));
        var langCell = make('td');
        langCell.appendChild(make('strong', name));
        langCell.appendChild(document.createTextNode(' (' + code + ')'));
        if (lastLanguage && lastLanguage !== code) {
          langCell.appendChild(make('span', 'Switched from ' +
            (LANGUAGE_NAMES[lastLanguage] || lastLanguage), 'cell-state'));
        }
        row.appendChild(langCell);
        row.appendChild(make('td', METHOD_LABELS[data.method] || data.method || '—'));
        row.appendChild(make('td', scoreText));
        ensureLangTable().appendChild(row);

        if (lastLanguage && lastLanguage !== code) {
          setStatus('langStatus',
            'Language switched: ' + (LANGUAGE_NAMES[lastLanguage] || lastLanguage) +
            ' → ' + name + '. In the live flow the next reply follows ' + name + '.');
        } else if (code === 'hi-IN' && langTurnCount === 1) {
          setStatus('langStatus',
            'Turn 1 detected as Hindi. Now press “2 · Then Malayalam example” to switch ' +
            'language mid-conversation.');
        } else {
          setStatus('langStatus', 'Detected ' + name + ' (' + code + ') for this turn.');
        }
        lastLanguage = code;
      })
      .catch(function (err) {
        setStatus('langStatus', 'Language detection failed: ' + err.message, true);
      })
      .then(function () {
        buttons.forEach(function (b) { b.disabled = false; });
      });
  }

  $('langSendBtn').addEventListener('click', function () {
    sendLanguageTurn($('langText').value);
  });
  $('langHiBtn').addEventListener('click', function () {
    $('langText').value = HINDI_EXAMPLE;
    sendLanguageTurn(HINDI_EXAMPLE);
  });
  $('langMlBtn').addEventListener('click', function () {
    $('langText').value = MALAYALAM_EXAMPLE;
    sendLanguageTurn(MALAYALAM_EXAMPLE);
  });

  /* ------------------------------------------------------------------ */
  /* 6. Benchmark                                                        */
  /* ------------------------------------------------------------------ */

  function percent(value) {
    var pct = Number(value) * 100;
    return (Math.round(pct * 10) / 10).toString().replace(/\.0$/, '') + '%';
  }

  function renderBenchmark(data) {
    var wrap = $('benchResults');
    clear(wrap);
    if (data.summary) wrap.appendChild(make('p', data.summary));

    var metrics = [
      ['field_accuracy', 'Field accuracy, full pipeline (clean)', percent],
      ['id_accuracy', 'Policy / vehicle ID accuracy (clean)', percent],
      ['baseline_field_accuracy', 'Field accuracy, regex-only baseline', percent],
      ['noise_combined_accuracy', 'Accuracy across noisy variants', percent],
      ['local_turn_median_ms', 'Local turn processing, median',
        function (v) { return v + ' ms'; }],
      ['live_typed_turn_seconds', 'Live typed turn, end to end',
        function (v) { return v + ' s'; }],
      ['live_tts_seconds', 'Live speech synthesis (TTS)',
        function (v) { return v + ' s'; }]
    ];
    var grid = make('div', null, 'metric-grid');
    metrics.forEach(function (metric) {
      var value = data[metric[0]];
      if (typeof value !== 'number') return;
      var card = make('div', null, 'metric');
      card.appendChild(make('div', metric[2](value), 'metric-value'));
      card.appendChild(make('div', metric[1], 'metric-label'));
      grid.appendChild(card);
    });
    if (grid.children.length) wrap.appendChild(grid);

    var dl = make('dl', null, 'summary');
    function addRow(term, value) {
      if (value === undefined || value === null || value === '') return;
      dl.appendChild(make('dt', term));
      dl.appendChild(make('dd', value));
    }
    addRow('Status', data.status);
    addRow('Updated', data.updated_at);
    if (Array.isArray(data.datasets)) {
      data.datasets.forEach(function (dataset) {
        addRow('Dataset: ' + (dataset.name || 'unnamed'),
          dataset.rows + ' rows · ' + dataset.field_checks + ' field checks · ' +
          dataset.id_checks + ' ID checks');
      });
    }
    if (data.metrics && typeof data.metrics === 'object') {
      Object.keys(data.metrics).forEach(function (key) {
        addRow(key.replace(/_/g, ' '), data.metrics[key]);
      });
    }
    addRow('Note', data.note);
    if (dl.children.length) wrap.appendChild(dl);
  }

  function loadBenchmark() {
    setStatus('benchStatus', 'Loading benchmark…');
    fetchJSON('/api/demo/benchmark')
      .then(function (data) {
        renderBenchmark(data || {});
        setStatus('benchStatus',
          'Benchmark loaded from the server' +
          (data && data.updated_at ? ' (updated ' + data.updated_at + ')' : '') + '.');
      })
      .catch(function (err) {
        setStatus('benchStatus', 'Could not load the benchmark: ' + err.message, true);
      });
  }

  $('benchRefreshBtn').addEventListener('click', loadBenchmark);

  /* Initial loads */
  loadInsurer();
  loadBenchmark();
})();
