'use strict';
const byId = id => document.getElementById(id);
const video = byId('video'), statusText = byId('status');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let peer, stopped = false, interrupted = false, recoveryFrame;

function cancelRecoveryFrame() {
  if (recoveryFrame !== undefined) video.cancelVideoFrameCallback(recoveryFrame);
  recoveryFrame = undefined;
}

function closePeer(message) {
  if (peer) { peer.onconnectionstatechange = null; peer.close(); peer = null; }
  cancelRecoveryFrame();
  interrupted = false;
  video.srcObject = null;
  for (const id of ['pair', 'full', 'video']) byId(id).hidden = true;
  byId('retry').hidden = stopped;
  statusText.textContent = message;
}

async function pair() {
  closePeer('Preparing the laptop QR…');
  byId('retry').hidden = true;
  const current = peer = new RTCPeerConnection({iceServers: []});
  try {
    current.addTransceiver('video', {direction: 'recvonly'});
    current.ontrack = e => {
      if (peer !== current) return;
      video.srcObject = new MediaStream([e.track]);
      video.play().catch(() => {
        if (peer === current) closePeer('Video playback could not start. Pair again.');
      });
    };
    current.onconnectionstatechange = () => {
      if (current.connectionState === 'failed') closePeer('Connection failed. Check the private Wi-Fi and pair again.');
      if (current.connectionState === 'disconnected') {
        cancelRecoveryFrame();
        interrupted = true;
        statusText.textContent = 'Connection interrupted. Waiting for picture.';
      } else if (current.connectionState === 'connected' && interrupted) {
        cancelRecoveryFrame();
        recoveryFrame = video.requestVideoFrameCallback(() => {
          recoveryFrame = undefined;
          if (peer === current && current.connectionState === 'connected') {
            interrupted = false;
            showPicture();
          }
        });
      }
    };
    await current.setLocalDescription(await current.createOffer());
    for (let i = 0; i < 80 && current.iceGatheringState !== 'complete'; i++) await delay(100);
    if (current !== peer) return;
    const response = await fetch('offer', {method: 'POST', body: current.localDescription.sdp});
    if (!response.ok) throw Error();
    const {token, link} = await response.json();
    if (current !== peer) return;
    byId('qr').src = 'qr/' + token;
    byId('link').value = link;
    byId('pair').hidden = false;
    statusText.textContent = 'Waiting for your iPhone or iPad.';
    let paired = false;
    while (current === peer) {
      const operation = !paired ? 'answer' : (video.hidden || interrupted) ? 'live' : 'playing';
      const reply = await fetch(operation + '/' + token, {signal: AbortSignal.timeout(4500)});
      if (current !== peer) return;
      if (reply.status === 200 && !paired) {
        await current.setRemoteDescription({type: 'answer', sdp: await reply.text()});
        paired = true;
        statusText.textContent = 'Connecting to your device…';
        setTimeout(() => {
          if (peer === current && !interrupted && !video.videoWidth) closePeer('No picture arrived. Check that the devices can communicate on this Wi-Fi, then pair again.');
        }, 20000);
      } else if (reply.status !== 204) throw Error();
      await delay(paired ? 1800 : 700);
    }
  } catch {
    if (current === peer) closePeer('The receiver or invitation is unavailable. Pair again or reopen the viewer.');
  }
}
function showPicture() {
  if (!peer || !video.videoWidth) return;
  video.hidden = byId('full').hidden = false;
  byId('pair').hidden = true;
  statusText.textContent = 'Receiving live picture';
}
video.onplaying = () => { if (!interrupted) showPicture(); };
byId('retry').onclick = pair;
byId('full').onclick = () => video.requestFullscreen().catch(() => {statusText.textContent = 'Full screen is unavailable.'});
byId('copy').onclick = async () => {
  const field = byId('link');
  try { await navigator.clipboard.writeText(field.value); statusText.textContent = 'Phone setup link copied.'; }
  catch { field.select(); statusText.textContent = 'Press Ctrl+C to copy the selected link.'; }
};
byId('stop').onclick = async () => {
  try {
    const reply = await fetch('../stop', {method: 'POST', headers: {'X-Screen-Relay': 'stop'}});
    if (!reply.ok) throw Error();
    stopped = true; closePeer('Receiver stopped.'); byId('stop').disabled = true;
  } catch { statusText.textContent = 'Stop the receiver in the Screen Relay window.'; }
};
addEventListener('pagehide', () => { stopped = true; closePeer('Viewer closed.'); });
pair();
