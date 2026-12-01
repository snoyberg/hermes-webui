const fs = require('fs');
const assert = require('node:assert/strict');
const root = process.argv[2], scenario = process.argv[3];
const boot = fs.readFileSync(root + '/static/boot.js', 'utf8');
const ui = fs.readFileSync(root + '/static/ui.js', 'utf8');
function between(src, a, b) {
  const start = src.indexOf(a), end = src.indexOf(b, start);
  assert.ok(start >= 0 && end > start, a); return src.slice(start, end);
}
// Baseline has no session helper: still exercise capture and fail on behavior.
const helperStart = ui.indexOf('// Audio session purpose');
const helpers = helperStart < 0 ? '' : between(ui, '// Audio session purpose', '// Every playback claims');
const production = [helpers,
  between(ui, 'function _beginTtsPlayback()', 'function _ownsTtsPlayback'),
  between(boot, '  function _setRecording(on)', '  function _updateMicTooltip'),
  between(boot, '  function _stopTracks(', '  // Gate continuous dictation'),
  between(boot, '  function _stopMic()', '  window._stopMic='),
  between(boot, '  function _ensureSpeechRecognition()', '  if(!_forceMediaRecorder)'),
  between(boot, '  function _startListening()', '  function _speakResponse()'),
  between(boot, '  async function _startMicCapture(', "  btn.addEventListener('pointerdown'"),
].join('\n');
const events = [], modes = [], streams = [], recordings = [], delivered = [];
const window = { _micActive: false, _micPendingSend: false };
const navigator = { mediaDevices: { async getUserMedia() {
  events.push('getUserMedia');
  if (scenario === 'permission-error') throw Error('denied');
  return makeStream();
} } };
if (scenario !== 'unsupported') Object.defineProperty(navigator, 'audioSession', {
  get() {
    if (scenario === 'rejected') throw Error('unsupported getter');
    return { set type(value) {
      if (scenario === 'setter-rejected') throw Error('unsupported setter');
      modes.push(value); events.push(value);
    } };
  },
});
function makeStream() {
  const track = { readyState: 'live', stop() { this.readyState = 'ended'; events.push('track-stop'); } };
  const stream = { getTracks: () => [track] }; streams.push(stream); return stream;
}
const btn = { classList: { toggle() {} } }, status = { style: {} }, statusText = {};
const ta = { value: 'draft' }, _locale = {}, _canRecordAudio = true;
let _rawAudioMode = scenario !== 'transcribe', _activeCaptureMode = null;
let _isRecording = false, _micStartSeq = 0, _micHoldActive = false;
let _finalText = '', _prefix = '', audioChunks = [], mediaStream = null, mediaRecorder = null;
let _speechStopRequested = false, _micRestartCount = 0, _forceMediaRecorder = false;
let _ttsGeneration = 0, _ttsSpeaking = false;
const _micAudioSessionReleases = new WeakMap();
function _abortPendingTtsRequests() {}
function _setButtonTooltipAndKey() {}
function _acquireMicWakeLock() {}
function _releaseMicWakeLock() {}
function _micButtonAvailable() { return true; }
function _micOriginNeedsSecureContext() { return false; }
function _micDictationContinuous() { return false; }
let restartOnce = scenario === 'speech-continuity';
function _micShouldRestartDictation() { const restart = restartOnce; restartOnce = false; return restart; }
let _recognition = null, _voiceModeActive = true, _voiceModeState = 'listening', _silenceTimer = null;
const localStorage = { getItem() { return null; } };
function _clearBrowserTtsRecovery() {}
function _setState(state) { _voiceModeState = state; }
let _voiceModeThinkingSid = null;
const timers = [];
function setTimeout(fn) { timers.push(fn); return timers.length; }
function clearTimeout() {}
function runTimers() { const pending = timers.splice(0); pending.forEach(fn => fn()); }
function _micToastKeyForRecognitionError() { return null; }
function _setMicForceMediaRecorder() {}
function _applyDeferredServerSttFlip() {}
function showToast() {}
function autoResize() {}
function send() {}
function t(k) { return k; }
async function _sendRawAudio(blob) { delivered.push(await blob.text()); }
async function _transcribeBlob(blob) { delivered.push(await blob.text()); }
class MediaRecorder {
  static isTypeSupported() { return true; }
  constructor() { this.state = 'inactive'; this.mimeType = 'audio/webm'; recordings.push(this); }
  start() { if (scenario === 'start-error') throw Error('start failed'); this.state = 'recording'; }
  stop() { this.state = 'inactive'; }
  finish() { this.ondataavailable({ data: new Blob(['audio bytes']) }); return this.onstop(); }
}
class SpeechRecognition {
  start() { if (scenario === 'speech-start-error') throw Error('start denied'); }
  stop() {}
  abort() { this.onerror({ error: 'aborted' }); this.onend(); }
}
window.MediaRecorder = MediaRecorder;
let recognition = null;
eval(production);
function play() { _beginTtsPlayback(); }
function last() { return modes.at(-1); }
function assertPlayback() { assert.equal(last(), 'playback'); }
(async () => {
  if (scenario === 'voice-send' || scenario === 'voice-delayed' || scenario === 'voice-recovery') {
    _startListening(); const sr = _recognition;
    if (scenario !== 'voice-recovery') {
      if (scenario === 'voice-delayed') sr.onerror({ error: 'no-speech' });
      _voiceModeSend();
      assert.equal(_voiceModeState, 'thinking');
      runTimers();
      assert.equal(_voiceModeState, 'thinking', 'abort retry must not reopen mic while thinking');
      play(); assertPlayback();
    } else {
      sr.onerror({ error: 'no-speech' }); sr.onend(); runTimers();
      const recovered = _recognition;
      assert.notEqual(recovered, sr, 'ordinary listening error recovers');
      assert.equal(last(), 'play-and-record');
      _voiceModeActive = false; recovered.onend(); assertPlayback();
    }
    return;
  }
  if (scenario === 'voice-mode') {
    _startListening(); const sr = _recognition;
    assert.equal(last(), 'play-and-record');
    _voiceModeActive = false; sr.stop(); play();
    assert.equal(last(), 'play-and-record');
    sr.onend(); assertPlayback(); return;
  }
  if (scenario.startsWith('speech')) {
    _rawAudioMode = false; recognition = _ensureSpeechRecognition();
    await _startMicCapture();
    if (scenario === 'speech-start-error') { assertPlayback(); return; }
    assert.equal(last(), 'play-and-record');
    if (scenario === 'speech-continuity') {
      recognition.onend(); play(); assert.equal(last(), 'play-and-record');
      _stopMic(); recognition.onend(); assertPlayback(); return;
    }
    _stopMic(); play(); assert.equal(last(), 'play-and-record', 'stop request is not capture release');
    const sr = recognition;
    sr.onerror({ error: 'network' }); play();
    assert.equal(last(), 'play-and-record', 'SR error must await onend');
    sr.onend(); assertPlayback(); return;
  }
  if (scenario === 'cancel' || scenario === 'stale') {
    let grant;
    navigator.mediaDevices.getUserMedia = () => new Promise(resolve => { grant = resolve; });
    const pending = _startMicCapture(); _stopMic(); play();
    assert.equal(last(), 'play-and-record', 'pending permission owns capture purpose');
    const grantOld = grant;
    if (scenario === 'stale') {
      const newer = _startMicCapture(); grant(makeStream()); await newer;
      assert.equal(last(), 'play-and-record');
    }
    grantOld(makeStream()); await pending;
    if (scenario === 'stale') {
      play(); assert.equal(last(), 'play-and-record', 'stale release must preserve new capture');
      _stopMic(); await recordings.at(-1).finish();
    }
    assertPlayback(); assert.ok(streams.every(s => s.getTracks()[0].readyState === 'ended')); return;
  }
  for (let i = 0; i < (scenario === 'cycles' ? 4 : 1); i++) {
    const cycleStart = events.length;
    await _startMicCapture();
    if (scenario === 'unsupported' || scenario === 'rejected' || scenario === 'setter-rejected') {
      _stopMic(); await recordings.at(-1).finish(); play();
      assert.deepEqual(delivered, ['audio bytes']); return;
    }
    if (scenario === 'start-error' || scenario === 'permission-error') {
      assertPlayback(); assert.ok(streams.every(s => s.getTracks()[0].readyState === 'ended')); return;
    }
    assert.equal(last(), 'play-and-record'); play();
    assert.equal(last(), 'play-and-record', 'TTS must not override capture');
    const recorder = recordings.at(-1);
    _stopMic(); play();
    assert.equal(last(), 'play-and-record', 'MediaRecorder stop event still pending');
    if (scenario === 'error') recorder.onerror();
    await recorder.finish(); assertPlayback();
    assert.ok(events.indexOf('track-stop', cycleStart) < events.indexOf('playback', cycleStart));
    play(); assertPlayback(); assert.equal(delivered.length, i + 1);
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
