'use strict';
const byId = id => document.getElementById(id);
const video = document.querySelector('video');
const statusText = byId('status');
let reader = null;
let ended = false;
let sharing = false;
let retryAfter = 0;
let stateFailures = 0;

function releaseReader() {
  if (reader) reader.destroy();
  reader = null;
  video.pause();
  video.removeAttribute('src');
  video.load();
  byId('player').hidden = true;
}

function stopped() {
  ended = true;
  sharing = false;
  releaseReader();
  byId('join').replaceChildren();
  byId('join').hidden = true;
  byId('stop').hidden = true;
  byId('offline').hidden = false;
  byId('notice').textContent = '';
  statusText.textContent = 'Receiver stopped';
}

function startReader() {
  statusText.textContent = 'Connecting to the broadcast';
  if (!window.Hls || !Hls.isSupported()) {
    statusText.textContent = 'Open this viewer in Microsoft Edge or Google Chrome.';
    return;
  }
  reader = new Hls({enableWorker: false, lowLatencyMode: true});
  reader.on(Hls.Events.ERROR, (_, event) => {
    if (event.fatal) {
      releaseReader();
      byId('join').hidden = false;
      statusText.textContent = 'Reconnecting to the broadcast';
      retryAfter = Date.now() + 1200;
    }
  });
  reader.loadSource('media/index.m3u8');
  reader.attachMedia(video);
}

video.addEventListener('loadedmetadata', () => {
  if (!sharing || ended) return;
  if (!video.videoWidth) {
    statusText.textContent = 'Waiting for the device picture';
    return;
  }
  byId('player').hidden = false;
  byId('join').hidden = true;
  video.play().catch(() => {
    if (sharing && !ended) statusText.textContent = 'Select Enable sound to play';
  });
});
video.addEventListener('playing', () => {
  if (!sharing || ended || !video.videoWidth) return;
  statusText.textContent = 'Receiving';
});

async function poll() {
  if (ended) return;
  try {
    const response = await fetch('state', {cache: 'no-store', signal: AbortSignal.timeout(4000)});
    if (response.status === 404 || response.status === 410) { stopped(); return; }
    if (!response.ok) throw new Error();
    const state = await response.json();
    if (ended) return;
    if (state.stopped) { stopped(); return; }
    stateFailures = 0;
    byId('offline').hidden = true;
    sharing = state.sharing;
    if (sharing) {
      if (!reader && Date.now() >= retryAfter) startReader();
    } else {
      if (reader) releaseReader();
      byId('join').hidden = false;
      statusText.textContent = 'Waiting for a broadcast';
    }
  } catch {
    if (ended) return;
    sharing = false;
    stateFailures += 1;
    if (reader) releaseReader();
    byId('join').hidden = true;
    byId('offline').hidden = stateFailures < 3;
    byId('notice').textContent = '';
    statusText.textContent = stateFailures < 3 ? 'Reconnecting to the receiver' : 'Receiver offline';
  }
  if (!ended) window.setTimeout(poll, Math.min(4000, 900 * Math.max(1, stateFailures)));
}

byId('stop').addEventListener('click', async () => {
  byId('stop').disabled = true;
  try {
    const response = await fetch('stop', {method: 'POST', headers: {'X-Screen-Relay': 'stop'}});
    if (!response.ok) throw new Error();
    stopped();
  } catch {
    byId('stop').disabled = false;
    byId('notice').textContent = 'If the receiver is still on, stop it in Screen Relay.';
  }
});
for (const button of document.querySelectorAll('[data-copy]')) {
  button.addEventListener('click', async () => {
    const field = byId(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(field.value);
      byId('notice').textContent = field.labels[0].textContent + ' copied.';
    } catch {
      field.focus();
      field.select();
      byId('notice').textContent = 'Press Ctrl+C to copy the selection.';
    }
  });
}
byId('sound').addEventListener('click', () => {
  video.muted = !video.muted;
  byId('sound').textContent = video.muted ? 'Enable sound' : 'Mute';
  byId('sound').setAttribute('aria-pressed', String(!video.muted));
  video.play().catch(() => { byId('notice').textContent = 'Press Enable sound to resume playback.'; });
});
byId('full').addEventListener('click', async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await byId('player').requestFullscreen();
  } catch { byId('notice').textContent = 'Full screen is unavailable in this browser.'; }
});
document.addEventListener('fullscreenchange', () => {
  byId('full').textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
});
poll();
