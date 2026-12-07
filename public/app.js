// Nimbus Gear support intake: the page. No build step, no dependencies.
// The server is stateless: every response carries a signed token that the next request sends back.
"use strict";

const MAX_RECORD_MS = 30_000; // the API refuses longer recordings
const MAX_AUDIO_BYTES = 2 * 1024 * 1024;
const MIN_RECORD_MS = 300; // a shorter press is a tap: keep recording until the next tap
// Hands-free (TASK-032): after each reply the microphone opens by itself and a level detector on
// an AnalyserNode stops the recording once the customer has been quiet for SILENCE_MS.
const SILENCE_MS = 800;
const NO_SPEECH_MS = 8000; // nothing said for this long: the microphone closes (tap to talk)
const SPEECH_START_MS = 150; // this much sound above the noise floor counts as speech
const VAD_TICK_MS = 50;
const MIN_SPEECH_RMS = 0.01; // about -40 dBFS: anything quieter is never speech
const NOISE_RATIO = 3; // speech is this many times louder than the room's noise floor
const SPEECH_WAIT_MS = 60_000; // waiting for the spoken reply to end before listening, at most
const NO_SPEECH_HEARD =
  "I didn't hear anything, so the microphone is off. Tap it to talk, or type your answer.";
const MIC_UNAVAILABLE =
  "The microphone isn't available here (no permission, or this browser can't record). You can type your answers instead.";
const NETWORK_PROBLEM = "I couldn't reach the server. Please check your connection and try again.";
const DEMO_UNAVAILABLE = "The demo is temporarily unavailable. Please try again later.";

const el = (id) => document.getElementById(id);
const ui = {
  transcript: el("transcript"),
  composer: el("composer"),
  message: el("message"),
  send: el("send"),
  mic: el("mic"),
  hint: el("hint"),
  newConversation: el("new-conversation"),
  resume: el("resume-ticket"),
  resumeFile: el("resume-file"),
  endConversation: el("end-conversation"),
  speak: el("speak-replies"),
  handsFree: el("hands-free"),
  banner: el("banner"),
  modelName: el("model-name"),
  memoryNote: el("memory-note"),
  eventNote: el("event-note"),
  status: el("status"),
  phase: el("phase"),
  fields: el("fields"),
  outcome: el("outcome"),
  ticketId: el("ticket-id"),
  summary: el("summary"),
  keyPoints: el("key-points"),
  recordJson: el("record-json"),
  download: el("download"),
  botCheck: el("bot-check"),
};

const state = {
  token: null, // the conversation, signed by the server; null = none open
  closed: true,
  busy: false,
  record: null,
  available: true,
};

// ---- API ------------------------------------------------------------------------------------

class ApiError extends Error {
  constructor(status, error, line) {
    super(line);
    this.status = status;
    this.error = error;
    this.line = line;
  }
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError(0, "network", NETWORK_PROBLEM);
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    let line = body && body.line ? body.line : DEMO_UNAVAILABLE;
    const wait = response.headers.get("Retry-After");
    if (body && body.error === "daily_start_limit" && wait && /^\d+$/.test(wait)) {
      const now = Date.parse(response.headers.get("Date")) || Date.now();
      // The daily window ends at UTC midnight. The HTTP date and wait have second precision.
      const dayMs = 24 * 60 * 60 * 1000;
      const reset = new Date(Math.round((now + Number(wait) * 1000) / dayMs) * dayMs);
      line += " Your local reset time is " +
        reset.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) + ".";
    }
    throw new ApiError(response.status, body && body.error ? body.error : "http", line);
  }
  if (body === null) throw new ApiError(response.status, "bad_response", DEMO_UNAVAILABLE); // e.g. a proxy's page
  return body;
}

const postJson = (path, payload) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  });

// ---- bot check (optional Cloudflare Turnstile, TASK-033) -------------------------------------
// Only when /api/health hands out a site key. A token works once, so the widget is reset after
// every start and the next "New conversation" waits for a fresh one. If the widget can't load,
// the start goes without a token and the server's line says what to do.

const TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const botCheck = { siteKey: null, widget: null, settled: false, token: null, broken: false, waiting: [] };

function settleBotCheck(token) {
  botCheck.settled = true;
  botCheck.token = token;
  botCheck.waiting.splice(0).forEach((resolve) => resolve(token));
}

function setUpBotCheck(siteKey) {
  if (!siteKey || botCheck.siteKey) return;
  botCheck.siteKey = siteKey;
  ui.botCheck.hidden = false;
  const script = document.createElement("script");
  script.src = TURNSTILE_SCRIPT;
  script.async = true;
  script.addEventListener("load", () => {
    botCheck.widget = window.turnstile.render(ui.botCheck, {
      sitekey: siteKey,
      callback: (token) => settleBotCheck(token),
      "error-callback": () => settleBotCheck(null),
      "expired-callback": () => (botCheck.settled = false),
    });
  });
  script.addEventListener("error", () => {
    botCheck.broken = true;
    settleBotCheck(null);
  });
  document.head.appendChild(script);
}

async function startPayload() {
  if (!botCheck.siteKey || botCheck.broken) return {};
  const token = botCheck.settled
    ? botCheck.token
    : await new Promise((resolve) => botCheck.waiting.push(resolve));
  botCheck.settled = false;
  if (botCheck.widget !== null) window.turnstile.reset(botCheck.widget);
  return token ? { turnstile_token: token } : {};
}

// ---- transcript -----------------------------------------------------------------------------

function addMessage(role, text, extra) {
  const item = document.createElement("li");
  item.className = `msg ${role}`;
  item.textContent = text;
  if (extra) {
    const small = document.createElement("span");
    small.className = "heard";
    small.textContent = extra;
    item.appendChild(small);
  }
  ui.transcript.appendChild(item);
  ui.transcript.scrollTop = ui.transcript.scrollHeight;
  return item;
}

const note = (text) => addMessage("note", text);

function agentSays(replies, language, sources) {
  replies.forEach((reply, i) => {
    // The articles a knowledge-base answer came from, under the turn's last reply (PRD 004).
    const last = i === replies.length - 1;
    const cited = last && sources && sources.length ? `Sources: ${sources.join(", ")}` : null;
    addMessage("agent", reply, cited);
    speak(reply, language);
  });
}

// ---- speech synthesis (optional) ------------------------------------------------------------

const canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

function setUpSpeech() {
  if (!canSpeak) {
    ui.speak.checked = false;
    ui.speak.disabled = true;
    ui.speak.parentElement.title = "This browser can't speak replies.";
    return;
  }
  try {
    ui.speak.checked = localStorage.getItem("speak-replies") === "true";
  } catch {
    ui.speak.checked = false;
  }
  ui.speak.addEventListener("change", () => {
    try {
      localStorage.setItem("speak-replies", String(ui.speak.checked));
    } catch {
      /* storage blocked: the toggle still works for this visit */
    }
    if (!ui.speak.checked) window.speechSynthesis.cancel();
  });
}

function speak(text, language = "en") {
  if (!canSpeak || !ui.speak.checked) return;
  try {
    // Ticket ids read better letter by letter: "TKT-7K3Q2M" → "T K T, 7 K 3 Q 2 M".
    const spoken = text.replace(/\b([A-Z]{2,4})-([0-9A-Z]{4,8})\b/g, (_, a, b) =>
      `${a.split("").join(" ")}, ${b.split("").join(" ")}`,
    );
    const utterance = new SpeechSynthesisUtterance(spoken);
    utterance.lang = { es: "es-ES", pt: "pt-BR" }[language] || "en-US"; // the conversation's language
    window.speechSynthesis.speak(utterance);
  } catch {
    /* speech is a nicety: the text is already on screen */
  }
}

// ---- the ticket panel -----------------------------------------------------------------------

function renderView(view) {
  ui.status.textContent = view.status.replace("_", " ");
  ui.status.dataset.status = view.status;
  const reason = view.close_reason ? ` (${view.close_reason.replaceAll("_", " ")})` : "";
  const missing = view.missing.length ? ` · still needed: ${view.missing.join(", ")}` : "";
  ui.phase.textContent = `Phase: ${view.phase}${reason}${view.close_reason ? "" : missing}`;
  ui.fields.replaceChildren();
  for (const field of view.fields) {
    const term = document.createElement("dt");
    term.textContent = field.label;
    const value = document.createElement("dd");
    if (field.value) {
      value.textContent = field.value;
    } else {
      value.textContent = field.required ? "missing" : "optional, not given";
      value.className = field.required ? "missing" : "optional";
    }
    ui.fields.append(term, value);
  }
  if (view.ticket_id) ui.ticketId.textContent = `Ticket ${view.ticket_id}`;
}

function renderEmptyPanel() {
  ui.status.textContent = "not started";
  ui.status.dataset.status = "none";
  ui.phase.textContent = "";
  ui.fields.replaceChildren();
  ui.outcome.hidden = true;
  ui.ticketId.textContent = "";
}

function renderOutcome(record) {
  state.record = record;
  ui.outcome.hidden = false;
  if (!record.ticket) ui.ticketId.textContent = `No ticket filed (${record.status})`;
  const summary = record.summary;
  ui.summary.textContent = summary ? summary.summary : "";
  ui.keyPoints.replaceChildren();
  for (const point of summary ? summary.key_points : []) {
    const item = document.createElement("li");
    item.textContent = point;
    ui.keyPoints.appendChild(item);
  }
  ui.recordJson.textContent = JSON.stringify(record, null, 2);
}

function downloadRecord() {
  if (!state.record) return;
  const blob = new Blob([JSON.stringify(state.record, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `conversation-${state.record.conversation_id}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- conversation flow ----------------------------------------------------------------------

function setBusy(busy) {
  state.busy = busy;
  updateControls();
}

function updateControls() {
  const open = state.available && !state.closed && state.token !== null;
  ui.message.disabled = !open || state.busy;
  ui.send.disabled = !open || state.busy;
  ui.mic.disabled = !open || state.busy || !recorder.supported;
  ui.endConversation.disabled = !open || state.busy;
  ui.resume.disabled = !state.available || state.busy;
  ui.newConversation.disabled = !state.available || state.busy;
}

function applyStep(body) {
  state.token = body.token;
  agentSays(body.replies, body.view && body.view.language, body.view && body.view.sources);
  renderView(body.view);
  if (body.record) {
    state.closed = true;
    renderOutcome(body.record);
    note("The conversation has ended. Start a new one any time.");
  }
}

function handleError(error) {
  if (!(error instanceof ApiError)) throw error;
  note(error.line);
  if (error.error === "invalid_session" || error.error === "conversation_closed") {
    state.closed = true;
    state.token = null;
  }
  if (error.error === "unavailable") setUnavailable();
}

async function startConversation(resume = {}) {
  if (canSpeak) window.speechSynthesis.cancel();
  cancelRecording();
  setBusy(true);
  const pending = addMessage("agent pending", "Connecting…");
  let replied = false;
  try {
    const body = await postJson("/api/start", { ...await startPayload(), ...resume });
    ui.transcript.replaceChildren();
    renderEmptyPanel();
    state.record = null;
    state.closed = false;
    applyStep(body);
    replied = true;
  } catch (error) {
    pending.remove();
    handleError(error);
  } finally {
    setBusy(false);
    if (!state.closed) ui.message.focus(); // enabled again only now
    if (replied) listenHandsFree();
  }
}

async function sendTurn(text, stt) {
  if (!state.token || state.closed) return;
  const sent = addMessage("customer", text, stt ? "(spoken)" : null);
  setBusy(true);
  const pending = addMessage("agent pending", "…");
  let replied = false;
  try {
    const body = await postJson("/api/turn", { token: state.token, text, stt: stt || null });
    pending.remove();
    applyStep(body);
    replied = true;
  } catch (error) {
    pending.remove();
    handleError(error);
    if (state.available && !state.closed) keepUnsent(sent, text);
  } finally {
    setBusy(false);
    if (!state.closed) ui.message.focus();
    if (replied) listenHandsFree(); // only after a reply: an error leaves the microphone off
  }
}

// A turn the server never answered (connection lost, server error, rate limit): the conversation
// is unchanged, so the message goes back in the box and Send tries it again.
function keepUnsent(item, text) {
  const mark = document.createElement("span");
  mark.className = "heard";
  mark.textContent = "(not sent)";
  item.appendChild(mark);
  if (!ui.message.value) {
    ui.message.value = text;
    autoGrow();
  }
}

async function endConversation() {
  if (!state.token || state.closed) return;
  cancelRecording();
  setBusy(true);
  try {
    applyStep(await postJson("/api/end", { token: state.token }));
  } catch (error) {
    handleError(error);
  } finally {
    setBusy(false);
  }
}

function submitTyped(event) {
  event.preventDefault();
  const text = ui.message.value.trim();
  if (!text || state.busy) return;
  if (text.length > 1000) {
    note("That message is too long. Please keep it under 1000 characters.");
    return;
  }
  ui.message.value = "";
  autoGrow();
  sendTurn(text, null);
}

function autoGrow() {
  ui.message.style.height = "auto";
  ui.message.style.height = `${Math.min(ui.message.scrollHeight, 140)}px`;
}

// ---- push-to-talk ---------------------------------------------------------------------------

const recorder = {
  supported:
    typeof window.MediaRecorder !== "undefined" &&
    !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia),
  media: null,
  stream: null,
  chunks: [],
  startedAt: 0,
  timer: null,
  latched: false, // tapped (or hands-free): records until the next tap, not until release
  generation: 0,
  starting: false,
  auto: false, // opened by hands-free after a reply; the level detector stops it
  discard: null, // why the recording is dropped instead of sent: "no_speech" | "cancelled"
  vad: null, // the level detector's timer
  vadSource: null,
  audioContext: null,
};

function pickMimeType() {
  const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  for (const type of candidates) {
    if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(type)) return type;
  }
  return "";
}

function extensionFor(type) {
  if (type.includes("mp4")) return "mp4";
  if (type.includes("ogg")) return "ogg";
  if (type.includes("wav")) return "wav";
  return "webm";
}

async function startRecording({ auto = false } = {}) {
  if (recorder.media || recorder.starting || ui.mic.disabled) return;
  recorder.starting = true;
  const generation = recorder.generation;
  try {
    recorder.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch {
    recorder.starting = false;
    micUnavailable();
    return;
  }
  const track = recorder.stream.getAudioTracks()[0];
  const duplex = auto && track?.getSettings().echoCancellation === true && audioContext();
  if (auto && !duplex) await spokenReplyFinished();
  if (generation !== recorder.generation || ui.mic.disabled || (auto && !handsFreeOn())) {
    recorder.starting = false;
    releaseMic();
    return;
  }
  const mimeType = pickMimeType();
  try {
    recorder.media = new MediaRecorder(recorder.stream, mimeType ? { mimeType } : undefined);
  } catch {
    recorder.starting = false;
    releaseMic();
    micUnavailable();
    return;
  }
  recorder.chunks = [];
  recorder.media.addEventListener("dataavailable", (event) => {
    if (event.data && event.data.size) recorder.chunks.push(event.data);
  });
  recorder.media.addEventListener("stop", onRecordingStopped);
  recorder.media.start();
  recorder.startedAt = performance.now();
  recorder.starting = false;
  recorder.timer = setTimeout(stopRecording, MAX_RECORD_MS);
  if (canSpeak && !auto) window.speechSynthesis.cancel();
  ui.mic.classList.add("recording");
  ui.mic.setAttribute("aria-pressed", "true");
  ui.hint.textContent = "Listening… release (or tap again) to send.";
  if (auto) {
    recorder.auto = true;
    recorder.latched = true;
    startVad(recorder.stream);
    ui.hint.textContent = "Listening… just talk; it sends when you stop (tap the mic to send now).";
  }
}

// ---- hands-free -----------------------------------------------------------------------------

const handsFreeOn = () => ui.handsFree.checked && !ui.handsFree.disabled;

function setUpHandsFree() {
  // Off on every visit: the browser lets the page analyse the microphone only after a click.
  ui.handsFree.checked = false;
  if (!recorder.supported) {
    ui.handsFree.disabled = true;
    return;
  }
  ui.handsFree.addEventListener("change", () => {
    if (ui.handsFree.checked) {
      audioContext(); // created during the click, so the browser lets it run
      listenHandsFree();
    } else if (recorder.auto || recorder.starting) {
      cancelRecording();
    }
  });
}

// Open the microphone after a reply, once the spoken reply (if any) has finished.
async function listenHandsFree() {
  if (!handsFreeOn()) return;
  if (!handsFreeOn() || state.closed || ui.mic.disabled || recorder.media) return;
  startRecording({ auto: true });
}

function spokenReplyFinished() {
  const until = performance.now() + SPEECH_WAIT_MS;
  return new Promise((resolve) => {
    const check = () => {
      const speaking = canSpeak && (window.speechSynthesis.speaking || window.speechSynthesis.pending);
      if (speaking && performance.now() < until) setTimeout(check, 150);
      else resolve();
    };
    check();
  });
}

function audioContext() {
  const Context = window.AudioContext || window.webkitAudioContext;
  if (!Context) return null;
  if (!recorder.audioContext) {
    try {
      recorder.audioContext = new Context();
    } catch {
      return null;
    }
  }
  if (recorder.audioContext.state === "suspended") recorder.audioContext.resume().catch(() => {});
  return recorder.audioContext;
}

// The level detector: RMS of the microphone every 50 ms against a noise floor that falls at once
// to a quieter moment and rises slowly. Speech, then SILENCE_MS of quiet: send; nothing said
// within NO_SPEECH_MS: close the microphone without sending.
function startVad(stream) {
  const context = audioContext();
  if (!context) return; // no Web Audio here: hands-free records until the tap or the 30 s limit
  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  source.connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  let began = performance.now();
  let noise = null;
  let voicedMs = 0;
  let started = false;
  let lastVoice = began;
  recorder.vadSource = source;
  recorder.vad = setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const sample of samples) sum += sample * sample;
    const rms = Math.sqrt(sum / samples.length);
    if (noise === null) noise = Math.min(rms, MIN_SPEECH_RMS * 2);
    const now = performance.now();
    if (rms > Math.max(MIN_SPEECH_RMS, noise * NOISE_RATIO)) {
      voicedMs += VAD_TICK_MS;
      lastVoice = now;
    } else {
      noise = rms < noise ? rms : noise + (rms - noise) * 0.01;
      if (!started) voicedMs = Math.max(0, voicedMs - VAD_TICK_MS);
    }
    if (!started && canSpeak && window.speechSynthesis.speaking) began = now;
    if (!started && voicedMs >= SPEECH_START_MS) {
      started = true;
      if (canSpeak && window.speechSynthesis.speaking) window.speechSynthesis.cancel();
    }
    if (started && now - lastVoice >= SILENCE_MS) {
      stopRecording();
    } else if (!started && now - began >= NO_SPEECH_MS) {
      recorder.discard = "no_speech";
      stopRecording();
    }
  }, VAD_TICK_MS);
}

function stopVad() {
  clearInterval(recorder.vad);
  recorder.vad = null;
  if (recorder.vadSource) recorder.vadSource.disconnect();
  recorder.vadSource = null;
}

// Drop a recording in progress without sending it (hands-free switched off, new conversation).
function cancelRecording() {
  recorder.generation++;
  if (!recorder.media) return;
  recorder.discard = "cancelled";
  stopRecording();
}

function stopRecording() {
  clearTimeout(recorder.timer);
  if (recorder.media && recorder.media.state !== "inactive") recorder.media.stop();
}

function releaseMic() {
  if (recorder.stream) recorder.stream.getTracks().forEach((track) => track.stop());
  recorder.stream = null;
}

async function onRecordingStopped() {
  const media = recorder.media;
  const discard = recorder.discard;
  recorder.media = null;
  recorder.latched = false;
  recorder.auto = false;
  recorder.discard = null;
  stopVad();
  releaseMic();
  ui.mic.classList.remove("recording");
  ui.mic.setAttribute("aria-pressed", "false");
  ui.hint.textContent = "Hold the microphone to talk, or type.";
  if (discard === "no_speech") note(NO_SPEECH_HEARD);
  if (discard) return;
  const type = (media && media.mimeType) || pickMimeType() || "audio/webm";
  const blob = new Blob(recorder.chunks, { type });
  if (!blob.size) {
    note("Sorry, I didn't catch that. Please try again, or type your answer.");
    return;
  }
  if (blob.size > MAX_AUDIO_BYTES) {
    note("That recording is too long. Please keep it under 30 seconds, or type your answer.");
    return;
  }
  await transcribe(blob, type);
}

async function transcribe(blob, type) {
  const form = new FormData();
  form.append("audio", blob, `turn.${extensionFor(type)}`);
  if (state.token) form.append("token", state.token);
  setBusy(true);
  const pending = addMessage("customer pending", "Transcribing…");
  let heard;
  try {
    heard = await api("/api/transcribe", { method: "POST", body: form });
  } catch (error) {
    pending.remove();
    setBusy(false);
    handleError(error);
    return;
  }
  pending.remove();
  setBusy(false);
  if (heard.token) state.token = heard.token;
  if (heard.text && !heard.line) {
    await sendTurn(heard.text, heard.stt);
    return;
  }
  if (heard.text) {
    ui.message.value = heard.text; // not sure it was heard right: the customer checks it
    autoGrow();
    ui.message.focus();
  }
  if (heard.line) note(heard.line);
}

function micUnavailable() {
  recorder.supported = false;
  ui.handsFree.checked = false;
  ui.handsFree.disabled = true;
  updateControls();
  note(MIC_UNAVAILABLE);
  ui.hint.textContent = "Type your answers below.";
}

function setUpMic() {
  if (!recorder.supported) {
    ui.mic.title = MIC_UNAVAILABLE;
    ui.hint.textContent = "This browser can't record audio here: type your answers.";
  }
  let pressedAt = 0;
  ui.mic.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    if (recorder.media) {
      // second tap of a tapped recording, or "send now" while hands-free listens
      stopRecording();
      return;
    }
    pressedAt = performance.now();
    startRecording();
  });
  const release = () => {
    if (!pressedAt) return;
    const held = performance.now() - pressedAt;
    pressedAt = 0;
    if (held < MIN_RECORD_MS) {
      recorder.latched = true; // a tap: keep recording until the next tap
      return;
    }
    if (!recorder.latched) stopRecording();
  };
  ui.mic.addEventListener("pointerup", release);
  ui.mic.addEventListener("pointerleave", release);
  ui.mic.addEventListener("pointercancel", release);
  ui.mic.addEventListener("contextmenu", (event) => event.preventDefault());
  ui.mic.addEventListener("keydown", (event) => {
    if ((event.key === " " || event.key === "Enter") && !event.repeat) {
      event.preventDefault();
      if (recorder.media) stopRecording();
      else {
        recorder.latched = true;
        startRecording();
      }
    }
  });
}

// ---- health ---------------------------------------------------------------------------------

function setUnavailable() {
  state.available = false;
  ui.banner.textContent = DEMO_UNAVAILABLE;
  ui.banner.hidden = false;
  updateControls();
}

async function checkHealth() {
  try {
    const health = await api("/api/health");
    // e.g. "qwen/qwen3.8-27b, falls back to openai/gpt-oss-20b" (TASK-022)
    ui.modelName.textContent = health.chat_fallback_model
      ? `${health.chat_model}, falls back to ${health.chat_fallback_model}`
      : health.chat_model;
    ui.eventNote.hidden = !health.event_archive_days;
    ui.memoryNote.hidden = !health.memory || health.memory === "off";
    setUpBotCheck(health.turnstile_site_key);
    return true;
  } catch (error) {
    ui.modelName.textContent = "(unknown)";
    setUnavailable();
    return false;
  }
}

// ---- start ----------------------------------------------------------------------------------

ui.composer.addEventListener("submit", submitTyped);
ui.message.addEventListener("input", autoGrow);
ui.message.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) submitTyped(event);
});
ui.newConversation.addEventListener("click", () => startConversation());
ui.resume.addEventListener("click", () => ui.resumeFile.click());
ui.resumeFile.addEventListener("change", async () => {
  const file = ui.resumeFile.files[0];
  ui.resumeFile.value = "";
  if (!file || state.busy) return;
  try {
    if (file.size > 1024 * 1024) throw new Error();
    const record = JSON.parse(await file.text());
    if (!["incomplete", "abandoned", "failed", "in_progress"].includes(record.status)
        || record.ticket || !record.draft || !Object.values(record.draft).some(Boolean)) {
      throw new Error();
    }
    const language = ["en", "es", "pt"].includes(record.language) ? record.language : "en";
    await startConversation({ resume_fields: record.draft, language });
  } catch {
    note("Choose a downloaded JSON record for an unfinished ticket with saved fields.");
  }
});
ui.endConversation.addEventListener("click", endConversation);
ui.download.addEventListener("click", downloadRecord);
setUpSpeech();
setUpMic();
setUpHandsFree();
updateControls();
checkHealth().then((ok) => {
  if (ok) startConversation();
});
