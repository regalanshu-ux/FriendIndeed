(function () {
  const config = window.FRIENDINDEED_CONFIG || {};
  const csrfToken = config.csrfToken || '';
  const urls = config.urls || {};

  let mySession = config.initialSession || null;
  let watchId = null;
  let lastSentAt = 0;
  let batteryLevel = null;

  // Map state
  let map = null;
  let myMarker = null;
  let myAccuracyCircle = null;
  const friendLayers = {};

  const els = {
    statusCard: document.getElementById('my-status-card'),
    statusPill: document.getElementById('my-status-pill'),
    countdown: document.getElementById('my-countdown'),
    gpsStatus: document.getElementById('gps-status'),
    myCoords: document.getElementById('my-coords'),
    startBtn: document.getElementById('btn-start-share'),
    extendBtn: document.getElementById('btn-extend-share'),
    stopBtn: document.getElementById('btn-stop-share'),
    noteForm: document.getElementById('note-form'),
    noteInput: document.getElementById('status-note-input'),
    friendsList: document.getElementById('friends-live-list'),
    friendsCount: document.getElementById('friends-active-count'),
    alertsBanner: document.getElementById('live-alerts-banner'),
    alertsList: document.getElementById('live-alerts-list'),
    ackAlertsBtn: document.getElementById('btn-ack-alerts'),
    manualLat: document.getElementById('manual-lat'),
    manualLng: document.getElementById('manual-lng'),
    manualSendBtn: document.getElementById('btn-manual-send'),
    mapFallback: document.getElementById('map-fallback-note'),
  };

  function formatDuration(totalSeconds) {
    const secs = Math.max(0, Math.floor(totalSeconds));
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = secs % 60;
    return [h, m, s].map((v) => String(v).padStart(2, '0')).join(':');
  }

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function timeAgo(isoString) {
    if (!isoString) return 'never';
    const diff = Math.max(0, Math.floor((Date.now() - Date.parse(isoString)) / 1000));
    if (diff < 10) return 'just now';
    if (diff < 60) return `${diff}s ago`;
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    return `${Math.floor(diff / 3600)}h ago`;
  }

  async function postJson(url, payload) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken,
      },
      body: JSON.stringify(payload || {}),
    });
    return resp.json();
  }

  function initMap() {
    const mapEl = document.getElementById('live-map');
    if (!mapEl) return;
    if (typeof window.L === 'undefined') {
      if (els.mapFallback) els.mapFallback.hidden = false;
      return;
    }
    map = L.map(mapEl).setView([20.5937, 78.9629], 4);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors',
    }).addTo(map);
  }

  function updateMyMarker(lat, lng, accuracy) {
    if (!map || typeof window.L === 'undefined') return;
    const latLng = [lat, lng];
    if (!myMarker) {
      myMarker = L.circleMarker(latLng, {
        radius: 9,
        color: '#ffffff',
        weight: 2,
        fillColor: '#3b82f6',
        fillOpacity: 1,
      })
        .addTo(map)
        .bindPopup('<strong>Your Live Location</strong>');
      map.setView(latLng, 15);
    } else {
      myMarker.setLatLng(latLng);
    }

    if (accuracy && accuracy > 0) {
      if (!myAccuracyCircle) {
        myAccuracyCircle = L.circle(latLng, {
          radius: accuracy,
          color: '#3b82f6',
          weight: 1,
          fillOpacity: 0.12,
        }).addTo(map);
      } else {
        myAccuracyCircle.setLatLng(latLng).setRadius(accuracy);
      }
    }
  }

  function renderMySessionUI() {
    const active = mySession && mySession.is_active && mySession.remaining_seconds > 0;
    if (els.statusCard) {
      els.statusCard.classList.toggle('card-danger', Boolean(active));
    }
    if (els.statusPill) {
      if (active) {
        els.statusPill.className = 'pill pill-live';
        els.statusPill.innerHTML = '<span class="pulse-dot"></span> LIVE FOR 24H';
      } else {
        els.statusPill.className = 'pill pill-safe';
        els.statusPill.textContent = 'STANDBY';
      }
    }
    if (els.countdown) {
      els.countdown.textContent = active
        ? formatDuration(mySession.remaining_seconds)
        : 'Not sharing';
    }
    if (els.startBtn) els.startBtn.hidden = Boolean(active);
    if (els.extendBtn) els.extendBtn.hidden = !active;
    if (els.stopBtn) els.stopBtn.hidden = !active;

    if (els.noteInput && mySession && mySession.status_message && !els.noteInput.matches(':focus')) {
      els.noteInput.value = mySession.status_message;
    }

    if (mySession && mySession.latest_point) {
      const pt = mySession.latest_point;
      if (els.myCoords) {
        const acc = pt.accuracy ? ` (±${Math.round(pt.accuracy)}m)` : '';
        els.myCoords.innerHTML = `Last fix: <strong>${pt.latitude.toFixed(5)}, ${pt.longitude.toFixed(5)}</strong>${acc} · ${timeAgo(pt.recorded_at)}`;
      }
      updateMyMarker(pt.latitude, pt.longitude, pt.accuracy);
    } else if (els.myCoords && !active) {
      els.myCoords.textContent = 'Open the app anytime in need to broadcast your coordinates.';
    }
  }

  function sendCoordinate(lat, lng, extra) {
    const payload = Object.assign(
      {
        latitude: lat,
        longitude: lng,
        auto_create: Boolean(config.autoShareOnOpen),
        battery_level: batteryLevel,
      },
      extra || {}
    );
    return postJson(urls.locationUpdate, payload)
      .then((data) => {
        if (data.ok && data.session) {
          mySession = data.session;
          renderMySessionUI();
          if (els.gpsStatus) {
            els.gpsStatus.textContent = 'GPS live · streaming to connected friends';
          }
        }
      })
      .catch(() => {
        if (els.gpsStatus) {
          els.gpsStatus.textContent = 'Network issue while sending location — retrying...';
        }
      });
  }

  function startGeolocationWatch() {
    if (!navigator.geolocation) {
      if (els.gpsStatus) {
        els.gpsStatus.textContent = 'Browser geolocation unavailable — use manual coordinate update below.';
      }
      return;
    }
    if (watchId !== null) return;
    if (els.gpsStatus) {
      els.gpsStatus.textContent = 'Acquiring high-accuracy GPS signal...';
    }

    watchId = navigator.geolocation.watchPosition(
      (pos) => {
        const now = Date.now();
        const c = pos.coords;
        updateMyMarker(c.latitude, c.longitude, c.accuracy);
        if (now - lastSentAt >= 4500) {
          lastSentAt = now;
          sendCoordinate(c.latitude, c.longitude, {
            accuracy: c.accuracy,
            speed: c.speed,
            heading: c.heading,
          });
        }
      },
      (err) => {
        if (els.gpsStatus) {
          els.gpsStatus.textContent = `Location permission/GPS error (${err.message}). Allow location access or test manually below.`;
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 3000,
        timeout: 15000,
      }
    );
  }

  function stopGeolocationWatch() {
    if (watchId !== null && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchId);
      watchId = null;
    }
    if (els.gpsStatus) {
      els.gpsStatus.textContent = 'Sharing paused.';
    }
  }

  function renderFriends(activeFriends) {
    if (els.friendsCount) {
      els.friendsCount.textContent = String(activeFriends.length);
    }

    if (!els.friendsList) return;
    if (!activeFriends.length) {
      els.friendsList.innerHTML =
        '<p class="muted">No connected friends are currently sharing an active 24-hour emergency location.</p>';
    } else {
      els.friendsList.innerHTML = activeFriends
        .map((f) => {
          const pt = f.latest_point;
          const mapHref = pt
            ? `https://www.google.com/maps?q=${pt.latitude},${pt.longitude}`
            : '#';
          const coordsHtml = pt
            ? `<div><strong>${pt.latitude.toFixed(5)}, ${pt.longitude.toFixed(5)}</strong> · updated ${timeAgo(pt.recorded_at)}${pt.battery_level !== null && pt.battery_level !== undefined ? ` · 🔋 ${pt.battery_level}%` : ''}</div>`
            : '<div class="muted">Waiting for first GPS fix...</div>';
          const noteHtml = f.status_message
            ? `<div style="margin-top:0.35rem;"><strong>Message:</strong> ${escapeHtml(f.status_message)}</div>`
            : '';
          const emergencyHtml = f.emergency_note
            ? `<div class="muted" style="margin-top:0.25rem;"><strong>Medical/Note:</strong> ${escapeHtml(f.emergency_note)}</div>`
            : '';
          const phoneHtml = f.phone_number
            ? `<a class="btn btn-secondary btn-sm" href="tel:${escapeHtml(f.phone_number)}">Call ${escapeHtml(f.phone_number)}</a>`
            : '';
          const mapsBtn = pt
            ? `<a class="btn btn-sm" target="_blank" rel="noopener" href="${mapHref}">Open in Maps</a>`
            : '';
          return `
            <div class="friend-share-item urgent" data-user-id="${f.user_id}">
              <div class="card-header" style="margin-bottom:0.4rem;">
                <div>
                  <strong>${escapeHtml(f.display_name)}</strong>
                  <span class="muted">(@${escapeHtml(f.username)})</span>
                </div>
                <span class="pill pill-live">${formatDuration(f.remaining_seconds)} left</span>
              </div>
              ${coordsHtml}
              ${noteHtml}
              ${emergencyHtml}
              <div class="inline-actions" style="margin-top:0.6rem;">
                ${mapsBtn}
                ${phoneHtml}
              </div>
            </div>
          `;
        })
        .join('');
    }

    // Sync Leaflet markers & breadcrumb trails
    if (map && typeof window.L !== 'undefined') {
      const seenIds = new Set();
      activeFriends.forEach((f) => {
        seenIds.add(f.user_id);
        const pt = f.latest_point;
        if (!pt) return;
        const pos = [pt.latitude, pt.longitude];
        const popupHtml = `
          <strong>${escapeHtml(f.display_name)}</strong><br>
          ${f.status_message ? escapeHtml(f.status_message) + '<br>' : ''}
          Updated ${timeAgo(pt.recorded_at)}<br>
          <a target="_blank" rel="noopener" href="https://www.google.com/maps?q=${pt.latitude},${pt.longitude}">Open in Google Maps</a>
        `;
        if (!friendLayers[f.user_id]) {
          const marker = L.circleMarker(pos, {
            radius: 10,
            color: '#ffffff',
            weight: 2,
            fillColor: '#ef4444',
            fillOpacity: 1,
          })
            .addTo(map)
            .bindPopup(popupHtml);
          const trail = L.polyline(f.trail || [pos], {
            color: '#f97316',
            weight: 3,
            opacity: 0.85,
          }).addTo(map);
          friendLayers[f.user_id] = { marker, trail };
          if (!myMarker) {
            map.setView(pos, 14);
          }
        } else {
          friendLayers[f.user_id].marker.setLatLng(pos).setPopupContent(popupHtml);
          friendLayers[f.user_id].trail.setLatLngs(f.trail || [pos]);
        }
      });

      Object.keys(friendLayers).forEach((uid) => {
        if (!seenIds.has(Number(uid))) {
          map.removeLayer(friendLayers[uid].marker);
          map.removeLayer(friendLayers[uid].trail);
          delete friendLayers[uid];
        }
      });
    }
  }

  function renderAlerts(alerts) {
    if (!els.alertsBanner || !els.alertsList) return;
    if (!alerts || !alerts.length) {
      els.alertsBanner.hidden = true;
      els.alertsList.innerHTML = '';
      return;
    }
    els.alertsBanner.hidden = false;
    els.alertsList.innerHTML = alerts
      .map((a) => `<li><strong>${escapeHtml(a.sender_name)}</strong>: ${escapeHtml(a.message)}</li>`)
      .join('');
  }

  async function pollLiveFeed() {
    if (!urls.friendsLive) return;
    try {
      const resp = await fetch(urls.friendsLive, { headers: { Accept: 'application/json' } });
      if (!resp.ok) return;
      const data = await resp.json();
      if (!data.ok) return;
      mySession = data.my_session;
      renderMySessionUI();
      renderFriends(data.active_friends || []);
      renderAlerts(data.unread_alerts || []);
      if (mySession && mySession.is_active) {
        startGeolocationWatch();
      } else {
        stopGeolocationWatch();
      }
    } catch (_) {
      // Ignore transient polling failures
    }
  }

  // Event bindings
  if (els.startBtn) {
    els.startBtn.addEventListener('click', async () => {
      const data = await postJson(urls.sessionStart, {
        trigger_mode: 'manual_sos',
        status_message: els.noteInput ? els.noteInput.value.trim() : '',
      });
      if (data.ok) {
        mySession = data.session;
        renderMySessionUI();
        lastSentAt = 0;
        startGeolocationWatch();
      }
    });
  }

  if (els.extendBtn) {
    els.extendBtn.addEventListener('click', async () => {
      const data = await postJson(urls.sessionExtend, {});
      if (data.ok) {
        mySession = data.session;
        renderMySessionUI();
      }
    });
  }

  if (els.stopBtn) {
    els.stopBtn.addEventListener('click', async () => {
      const data = await postJson(urls.sessionStop, {});
      if (data.ok) {
        mySession = null;
        stopGeolocationWatch();
        renderMySessionUI();
      }
    });
  }

  if (els.noteForm) {
    els.noteForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!mySession) return;
      const data = await postJson(urls.sessionNote, {
        status_message: els.noteInput ? els.noteInput.value.trim() : '',
      });
      if (data.ok) {
        mySession = data.session;
        renderMySessionUI();
      }
    });
  }

  if (els.ackAlertsBtn) {
    els.ackAlertsBtn.addEventListener('click', async () => {
      await postJson(urls.alertsAck, {});
      renderAlerts([]);
    });
  }

  if (els.manualSendBtn) {
    els.manualSendBtn.addEventListener('click', async () => {
      const lat = parseFloat(els.manualLat && els.manualLat.value);
      const lng = parseFloat(els.manualLng && els.manualLng.value);
      if (Number.isNaN(lat) || Number.isNaN(lng)) return;
      if (!mySession) {
        const started = await postJson(urls.sessionStart, { trigger_mode: 'manual_sos' });
        if (started.ok) mySession = started.session;
      }
      await sendCoordinate(lat, lng, { accuracy: 15 });
    });
  }

  if (navigator.getBattery) {
    navigator.getBattery().then((b) => {
      batteryLevel = Math.round(b.level * 100);
      b.addEventListener('levelchange', () => {
        batteryLevel = Math.round(b.level * 100);
      });
    }).catch(() => {});
  }

  // Local 1-second countdown ticker
  setInterval(() => {
    if (mySession && mySession.is_active && mySession.remaining_seconds > 0) {
      mySession.remaining_seconds -= 1;
      if (els.countdown) {
        els.countdown.textContent = formatDuration(mySession.remaining_seconds);
      }
      if (mySession.remaining_seconds <= 0) {
        pollLiveFeed();
      }
    }
  }, 1000);

  initMap();
  renderMySessionUI();
  if (mySession && mySession.is_active) {
    startGeolocationWatch();
  }
  pollLiveFeed();
  setInterval(pollLiveFeed, 5000);
})();
