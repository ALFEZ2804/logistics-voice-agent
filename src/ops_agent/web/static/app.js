import { Room, RoomEvent, Track } from "https://cdn.jsdelivr.net/npm/livekit-client@2/+esm";
import { extractPdfPages } from "/pdf.js";

const $ = (id) => document.getElementById(id);
const MAX_CALL_MS = 240000;
let state = { attempt: 0, pages: null, documentId: null, room: null, mic: null, timer: null, abort: null };

async function fetchWithTimeout(url, options = {}, ms = 10000) {
  const controller = new AbortController(); const timer = setTimeout(() => controller.abort(), ms);
  try { return await fetch(url, { ...options, signal: controller.signal }); }
  finally { clearTimeout(timer); }
}
function withTimeout(promise, ms, message) {
  let timer;
  const timeout = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(message)), ms); });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}

function setStatus(text, error = false) { $("status").textContent = text; $("status").classList.toggle("error", error); }
function setCallState(text, error = false) { $("callState").textContent = text; $("callState").classList.toggle("error", error); }
function addTranscript(text, who) { const p = document.createElement("p"); p.className = who; p.textContent = `${who === "you" ? "Tú" : "Agente"}: ${text}`; $("transcript").appendChild(p); }
function resetPreparation() { state.attempt += 1; state.pages = null; state.documentId = null; if (state.abort) state.abort.abort(); state.abort = null; $("callBtn").disabled = true; $("fileName").textContent = "Aún no has seleccionado un documento."; setStatus("Vacío · elige un PDF o el ejemplo."); }

async function prepare(pages, label) {
  resetPreparation(); const attempt = state.attempt; state.pages = pages; $("fileName").textContent = label; setStatus("Preparando…");
  const controller = new AbortController(); state.abort = controller; const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch("/api/documents", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pages }), signal: controller.signal });
    const payload = await response.json(); if (attempt !== state.attempt) return;
    if (!response.ok) throw new Error(payload.error?.message || "No se pudo preparar el documento.");
    state.documentId = payload.document_session_id; $("callBtn").disabled = false; setStatus("Listo · pulsa iniciar cuando quieras.");
  } catch (error) { if (attempt !== state.attempt) return; setStatus(error.name === "AbortError" ? "La preparación tardó demasiado. Vuelve a intentarlo." : error.message, true); }
  finally { clearTimeout(timeout); if (state.abort === controller) state.abort = null; }
}

async function choosePdf(event) {
  const file = event.target.files?.[0]; if (!file) return; resetPreparation(); setStatus("Extrayendo…");
  try { await prepare(await extractPdfPages(file), file.name); } catch (error) { setStatus(error.message, true); }
}
async function chooseSample() {
  try { const response = await fetchWithTimeout("/sample-logistics.json"); if (!response.ok) throw new Error("No se pudo cargar el ejemplo."); await prepare(await response.json(), "Ejemplo de logística ficticia"); }
  catch (error) { setStatus(error.message, true); }
}

function wireRoom(room, attempt) {
  room.on(RoomEvent.TrackSubscribed, (track, _publication, participant) => { if (attempt !== state.attempt) return; if (track.kind === Track.Kind.Audio) track.attach($("agentAudio")); if (participant.isAgent) setCallState("En llamada"); });
  room.on(RoomEvent.AudioPlaybackStatusChanged, () => { $("enableAudioBtn").hidden = room.canPlaybackAudio; });
  room.registerTextStreamHandler("lk.transcription", async (reader, participantInfo) => { const text = await reader.readAll(); if (attempt === state.attempt && text.trim()) addTranscript(text, participantInfo.identity === room.localParticipant.identity ? "you" : "agent"); });
}

async function startCall() {
  if (!state.documentId) return; const attempt = state.attempt; $("callBtn").disabled = true; $("hangupBtn").hidden = false; $("callPanel").hidden = false; $("transcript").replaceChildren(); setCallState("Pidiendo micrófono…");
  try {
    state.mic = await navigator.mediaDevices.getUserMedia({ audio: true });
    const response = await fetchWithTimeout("/api/calls", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ document_session_id: state.documentId }) });
    const payload = await response.json(); if (!response.ok) throw new Error(payload.error?.message || "No se pudo iniciar la llamada.");
    if (attempt !== state.attempt) return;
    const room = new Room({ adaptiveStream: true, dynacast: true }); state.room = room; wireRoom(room, attempt); await room.startAudio().catch((error) => console.warn("No se pudo iniciar el audio del navegador", error)); await withTimeout(room.connect(payload.url, payload.token), 10000, "La conexión a LiveKit tardó demasiado."); await room.localParticipant.publishTrack(state.mic.getAudioTracks()[0]); setCallState("Esperando al agente…"); state.timer = setTimeout(() => endCall("La llamada ha terminado por límite de tiempo."), MAX_CALL_MS);
  } catch (error) { if (state.mic) state.mic.getTracks().forEach((track) => track.stop()); if (state.room) await state.room.disconnect().catch((disconnectError) => console.warn("No se pudo cerrar la sala local", disconnectError)); state.room = null; $("hangupBtn").hidden = true; $("callPanel").hidden = true; $("callBtn").disabled = false; setStatus(error.name === "NotAllowedError" ? "El micrófono es necesario para iniciar la llamada." : error.message, true); }
}
async function endCall(note = "Llamada finalizada.") { state.attempt += 1; if (state.timer) clearTimeout(state.timer); state.timer = null; if (state.abort) state.abort.abort(); if (state.room) await state.room.disconnect().catch((error) => console.warn("No se pudo cerrar la sala local", error)); state.room = null; if (state.mic) state.mic.getTracks().forEach((track) => track.stop()); state.mic = null; $("callNote").textContent = note; $("hangupBtn").hidden = true; $("callPanel").hidden = true; $("callBtn").disabled = !state.documentId; }

$("pdfInput").addEventListener("change", choosePdf); $("sampleBtn").addEventListener("click", chooseSample); $("callBtn").addEventListener("click", startCall); $("hangupBtn").addEventListener("click", () => endCall()); $("enableAudioBtn").addEventListener("click", () => state.room?.startAudio());
