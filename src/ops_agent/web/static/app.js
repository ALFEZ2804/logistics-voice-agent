const $ = (id) => document.getElementById(id);
const MAX_UPLOADS = 2;
const TOPIC = "documents.citations.v1";
const SAMPLE_KEYS = ["entregas", "incidencias", "devoluciones"]
  .flatMap(name => [name + ".pdf", name + "-v2.pdf"]);
const API_MESSAGES = {
  library_unavailable: "This environment has no private storage connected. You can return to the start screen and choose the logistics demo.",
  storage_quota: "Storage is full. Free up space or check your plan.",
  storage_too_large: "The file exceeds the storage limit. Reduce the PDF size.",
  unauthorized: "This workspace has expired or was deleted. Start a new workspace.",
  uploads_disabled: "Document uploads are unavailable in this workspace.",
  calls_disabled: "Voice conversations are unavailable in this workspace.",
  call_unavailable: "The voice service is unavailable. Please try again later.",
  sample_scope_unavailable: "The demo voice service is unavailable. Please try again later.",
  sample_unavailable: "The logistics documents are not ready yet. Please try again later.",
  sample_store_unavailable: "The logistics documents are unavailable. Please try again later.",
  document_not_found: "This document is no longer available. Refresh the library and try again.",
  library_full: "The library is full. Delete a document before adding another.",
  upload_missing: "The uploaded file is not available yet. Choose the PDF again to retry.",
  size_mismatch: "The uploaded file does not match its reservation. Choose the PDF again.",
  retry_unavailable: "This document cannot be retried. Choose the PDF again.",
  documents_not_ready: "One or more selected documents are not ready. Wait for processing or update your selection.",
  rate_limited: "The usage limit has been reached.",
  invalid_request: "The request contains invalid information. Review the fields and try again.",
  too_large: "The request is too large. Reduce the file size and try again.",
  unsupported_media_type: "This file type is not supported. Choose a text-based PDF.",
  invalid_pdf: "The PDF is damaged or invalid. Export a fresh copy and upload it again.",
  no_text: "The PDF has no selectable text. Apply OCR or upload a text-based version.",
  encrypted_pdf: "The PDF is password-protected. Remove its password before uploading it.",
  document_too_large: "The PDF exceeds the processing limits. Split it into smaller files.",
  page_limit: "The PDF exceeds the page limit. Split it into smaller files.",
  text_limit: "The extracted text exceeds the limit. Split the PDF into smaller files.",
  chunk_limit: "The PDF creates too many text sections. Split it into smaller files.",
  processing_timeout: "Processing took too long. Retry from the library; simplify the PDF if it happens again.",
  provider_unavailable: "The processing service is temporarily unavailable. Try again later.",
  ingestion_unavailable: "PDF processing failed temporarily. Retry from the library.",
};
const RETRYABLE_CODES = new Set(["rate_limited", "processing_timeout", "provider_unavailable", "ingestion_unavailable"]);

function userError(error) {
  if (error?.code && API_MESSAGES[error.code]) {
    return { message: API_MESSAGES[error.code], retryable: RETRYABLE_CODES.has(error.code) };
  }
  if (error?.name === "TimeoutError" || error?.name === "AbortError") {
    return { message: "The request timed out. Check your connection and try again.", retryable: true };
  }
  if (error instanceof TypeError) {
    return { message: "Could not reach the service. Check your connection and try again.", retryable: true };
  }
  if (error?.httpStatus >= 500) {
    return { message: "The service is temporarily unavailable. Check your connection and try again.", retryable: true };
  }
  return { message: "The request could not be completed. Review the file or settings and try again.", retryable: false };
}

const state = {
  source: null,
  language: "en",
  documents: [],
  selected: new Set(),
  known: new Set(),
  supabase: null,
  configuration: null,
  sampleAvailable: false,
  sampleErrorCode: "sample_store_unavailable",
  library: null,
  uploadOpen: false,
  signingOut: false,
  refresh: null,
  poll: null,
  pollUntil: 0,
  call: null,
  uploads: new Map(),
  reservations: new Map(),
  activeUploads: 0,
};

function status(id, message, error = false, ok = false) {
  const element = $(id);
  if (!element) return;
  element.textContent = message;
  element.classList.toggle("is-error", Boolean(error));
  element.classList.toggle("is-ok", Boolean(ok) && !error);
}

async function request(path, { method = "GET", json, body, signal, library, headers: extraHeaders } = {}) {
  const headers = { ...extraHeaders };
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  }
  const deadline = AbortSignal.timeout(body instanceof Blob ? 45_000 : 15_000);
  signal = AbortSignal.any([deadline, signal, library?.abort.signal].filter(Boolean));
  signal.throwIfAborted();
  if (library && state.supabase) {
    const { data: { session } } = await state.supabase.auth.getSession();
    signal.throwIfAborted();
    if (session?.user.id !== library.owner) throw new Error("Please sign in again.");
    headers.Authorization = `Bearer ${session.access_token}`;
  }
  const response = await fetch(path, { method, headers, body, signal });
  let data = {};
  try { data = await response.json(); } catch { data = {}; }
  signal.throwIfAborted();
  if (!response.ok) {
    const wait = response.headers.get("Retry-After");
    const code = data.error?.code;
    const message = (code && API_MESSAGES[code]) || (response.status >= 500
      ? "The service is temporarily unavailable. Check your connection and try again."
      : "The request could not be completed. Review the file or settings and try again.");
    throw Object.assign(new Error(wait ? `${message} Try again in ${wait} seconds.` : message), {
      httpStatus: response.status,
      code,
      retryable: code ? RETRYABLE_CODES.has(code) : response.status >= 500,
    });
  }
  return data;
}

async function busy(button, action) {
  if (button) button.disabled = true;
  try { await action(); }
  finally { if (button) button.disabled = false; }
}

function markSourceTab(source) {
  for (const [id, value] of [["sampleBtn", "sample"], ["libraryBtn", "library"]]) {
    const active = value === source;
    $(id).classList.toggle("is-active", active);
    $(id).setAttribute("aria-pressed", String(active));
  }
}

function setSource(source) {
  $("workspaceIssue").hidden = true;
  $("linkedNote").hidden = !state.configuration?.linked_preview;
  $("callSummary").hidden = true;
  status("callError", "");
  if (source !== "library") {
    clearTimeout(state.poll);
    state.refresh?.abort();
  }
  state.source = source;
  $("agentSelection").hidden = true;
  $("workspace").hidden = false;
  $("workspaceTitle").textContent = source === "sample" ? "Logistics Demo" : "Your Document Agent";
  $("workspaceEyebrow").textContent = source === "sample" ? "READY-TO-USE AGENT" : "PRIVATE AGENT WORKSPACE";
  $("layout").dataset.source = source;
  markSourceTab(source);
  $("sample").hidden = source !== "sample";
  $("library").hidden = source !== "library";
  $("auth").hidden = true;
  $("options").hidden = false;
  $("logout").hidden = source !== "library" || !state.supabase;
  $("optionsIntro").textContent = source === "sample"
    ? state.sampleAvailable
      ? "Three logistics PDFs are ready. Choose a language to try the voice agent."
      : "Choose a language for a future conversation."
    : "Choose the documents your agent can use, then configure the next conversation.";
  status("status", "");
  status("agentSelectionStatus", "");
  updateCallButton();
}

$("backToAgents").onclick = () => {
  if (state.call) {
    status("callError", "End the active conversation before changing agents.", true);
    return;
  }
  clearTimeout(state.poll);
  state.refresh?.abort();
  state.source = null;
  state.libraryRequest = null;
  state.sampleRequest?.abort();
  $("workspace").hidden = true;
  $("agentSelection").hidden = false;
  $("sample").hidden = true;
  $("library").hidden = true;
  $("auth").hidden = true;
  $("options").hidden = true;
  $("mobileCallBar").hidden = true;
  markSourceTab(null);
  document.body.classList.remove("has-call-target");
  status("status", "");
};

function showIssue(source, permanent) {
  setSource(source);
  const sample = source === "sample";
  $("workspaceIssue").hidden = false;
  const guides = $("issueGuides");
  guides.hidden = !sample || $("sampleFoot").hidden;
  guides.replaceChildren(...(guides.hidden ? [] :
    Array.from($("sampleFoot").children, link => link.cloneNode(true))));
  $("issueLabel").textContent = permanent ? "SERVICE NOT CONNECTED" : "CONNECTION INTERRUPTED";
  $("issueTitle").textContent = permanent
    ? sample ? "Voice is off in this environment" : "Private storage is not connected"
    : sample ? "We couldn’t load the logistics guides" : "We couldn’t open your library";
  $("issueDetail").textContent = permanent
    ? sample ? "Open the live app and choose Logistics Demo to start a conversation."
      : "Open the live app and choose Create your own agent to upload a PDF. Each site has its own anonymous session."
    : "Check your connection and try again. Your microphone is off.";
  $("retryWorkspace").hidden = permanent;
  $("mobileCallBar").hidden = true;
  document.body.classList.remove("has-call-target");
  $("issueTitle").focus();
}

$("retryWorkspace").onclick = () => {
  state.configuration = null;
  if (state.source === "sample") return openSample();
  return busy($("retryWorkspace"), async () => {
    try { await openLibrary(); }
    catch { if (state.source === "library") showIssue("library", false); }
  });
};

/* ---------------- Sample ---------------- */

async function openSample() {
  state.libraryRequest = null;
  state.sampleRequest?.abort();
  const controller = new AbortController();
  state.sampleRequest = controller;
  state.sampleAvailable = false;
  state.sampleErrorCode = null;
  $("sampleFoot").hidden = true;
  $("suggestions").replaceChildren();
  setSource("sample");
  $("optionsIntro").textContent = "Choose a language while we check the three logistics guides.";
  status("sampleStatus", "Checking sources…");
  try {
    const [{
      questions,
      documents,
      sample_available: sampleAvailable,
      sample_error_code: sampleErrorCode,
    }] = await Promise.all([request("/api/sample", {signal: controller.signal}), configuration()]);
    if (controller.signal.aborted || state.source !== "sample") return;
    state.sampleAvailable = Boolean(sampleAvailable);
    if (state.sampleAvailable && state.configuration.sample_calls_enabled) void loadLiveKit().catch(() => {});
    state.sampleErrorCode = sampleErrorCode || null;
    const guides = (documents ?? []).filter(doc => SAMPLE_KEYS.includes(doc.sample_key));
    $("sampleFoot").replaceChildren(...guides.map(doc => {
      const link = document.createElement("a");
      link.href = "/examples/" + doc.sample_key;
      link.textContent = doc.title.replace(/^.*?·\s*/, "") + " ↗";
      link.target = "_blank";
      link.rel = "noopener";
      return link;
    }));
    $("sampleFoot").hidden = !guides.length;
    $("suggestions").replaceChildren(...(questions ?? []).map((question, index) => {
      const item = document.createElement("li");
      item.className = "suggestion";
      const number = document.createElement("span");
      number.className = "suggestion__index mono";
      number.textContent = String(index + 1).padStart(2, "0");
      number.setAttribute("aria-hidden", "true");
      const text = document.createElement("p");
      text.textContent = question;
      item.append(number, text);
      return item;
    }));
    status("sampleStatus", "");
    $("optionsIntro").textContent = "Ask about deliveries, damaged parcels or returns.";
    $("linkedNote").hidden = !state.configuration.linked_preview;
    if (!state.configuration.sample_calls_enabled || !state.sampleAvailable) {
      state.sampleRequest = null;
      showIssue("sample", ["calls_disabled", "library_unavailable"].includes(state.configuration.sample_calls_error_code));
      return;
    }
  } catch (error) {
    if (controller.signal.aborted || state.source !== "sample") return;
    state.sampleRequest = null;
    showIssue("sample", false);
    return;
  }
  state.sampleRequest = null;
  updateCallButton();
}
$("sampleBtn").onclick = openSample;

/* ---------------- Library + auth ---------------- */

async function configuration() {
  if (!state.configuration) state.configuration = await request("/api/config");
  return state.configuration;
}

async function openLibrary() {
  if (state.signingOut) return;
  const pending = Symbol();
  state.libraryRequest = pending;
  const config = await configuration();
  if (state.libraryRequest !== pending) return;
  const limits = config.upload_limits;
  if (limits) {
    const mib = Math.round(limits.max_pdf_bytes / (1024 * 1024));
    $("pdfHelp").textContent = `Or click to choose them. Text-based PDFs only, no password: up to ${mib} MiB, ${limits.max_pdf_pages} pages, ${limits.max_extracted_chars.toLocaleString("en-US")} characters and ${limits.max_document_chunks} chunks. No OCR.`;
    $("pdfLimitLabel").textContent = `PDF · MAX ${mib} MiB`;
  }
  if (!config.library_available) {
    resetLibrary();
    showIssue("library", true);
    return;
  }
  if (config.supabase_url && config.supabase_publishable_key && !state.supabase) {
    const { createClient } = await import("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.120.0/+esm");
    if (state.libraryRequest !== pending) return;
    state.supabase = createClient(config.supabase_url, config.supabase_publishable_key, {
      global: {
        fetch: (url, options = {}) => fetch(url, {
          ...options,
          signal: options.signal
            ? AbortSignal.any([options.signal, AbortSignal.timeout(90_000)])
            : AbortSignal.timeout(90_000),
        }),
      },
    });
    state.supabase.auth.onAuthStateChange((_event, session) => {
      if (state.library && session?.user.id !== state.library.owner) {
        const wasOpen = state.source === "library";
        resetLibrary();
        if (state.call?.library) void endCall("Session ended.");
        if (wasOpen) showLibraryLogin();
      }
    });
  }
  if (state.signingOut) return;
  const previousLibrary = state.library;
  let session = state.supabase ? (await state.supabase.auth.getSession()).data.session : null;
  if (state.libraryRequest !== pending || state.signingOut || (state.library !== previousLibrary && previousLibrary)) return;
  if (state.supabase && !session) {
    const { data, error } = await state.supabase.auth.signInAnonymously();
    if (state.libraryRequest !== pending) return;
    if (error || !data.session) {
      showLibraryLogin();
      status("authStatus", "Could not start an anonymous session. Try again.", true);
      return;
    }
    session = data.session;
  }
  if (!session) throw new Error("Anonymous session unavailable.");
  const owner = session.user.id;
  if (state.library?.owner !== owner) {
    resetLibrary();
    state.library = { owner, abort: new AbortController() };
  }
  setSource("library");
  $("logout").hidden = !state.supabase;
  $("addDocumentBtn").hidden = !config.uploads_enabled;
  $("upload").hidden = !config.uploads_enabled || !state.uploadOpen;
  $("addDocumentBtn").setAttribute("aria-expanded", String(!$("upload").hidden));
  $("uploadsOff").hidden = config.uploads_enabled || !config.library_available;
  $("uploadsOff").textContent = "Document uploads are unavailable in this workspace.";
  await refreshDocuments(true);
}

$("libraryBtn").onclick = () => busy($("libraryBtn"), async () => {
  try { await openLibrary(); }
  catch { if (state.libraryRequest) showIssue("library", false); }
});

$("login").onsubmit = (event) => {
  event.preventDefault();
  const form = event.target;
  return busy(form.querySelector("button"), async () => {
    try {
      if (!state.supabase) throw new Error("Sign-in is not configured in this environment.");
      const { error } = await state.supabase.auth.signInAnonymously();
      if (error) throw new Error("Could not start an anonymous session. Please try again.");
      status("authStatus", "");
      await openLibrary();
    } catch (error) {
      status("authStatus", error.message, true);
    }
  });
};

function resetLibrary() {
  state.library?.abort.abort();
  state.library = null;
  state.uploadOpen = false;
  state.documents = [];
  state.selected.clear();
  state.known.clear();
  state.uploads.clear();
  clearTimeout(state.poll);
  $("upload").reset();
  $("uploadQueue").replaceChildren();
  $("documents").replaceChildren();
  $("filter").value = "";
  status("uploadStatus", "");
  status("libraryStatus", "");
  renderSelectionStatus();
  updateCallButton();
}

function showLibraryLogin() {
  $("workspaceIssue").hidden = true;
  state.source = null;
  $("agentSelection").hidden = true;
  $("workspace").hidden = false;
  $("workspaceTitle").textContent = "Your Document Agent";
  $("workspaceEyebrow").textContent = "PRIVATE AGENT WORKSPACE";
  $("layout").dataset.source = "auth";
  $("sample").hidden = true;
  $("library").hidden = true;
  $("options").hidden = true;
  $("auth").hidden = false;
  markSourceTab("library");
  status("status", "Continue anonymously to open your private library. No account needed.");
  updateCallButton();
}

function confirmRemoval(title, detail, action) {
  const dialog = $("deleteDialog");
  $("deleteTitle").textContent = title;
  $("deleteDetail").textContent = detail;
  $("deleteConfirm").textContent = action;
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "delete"), {once: true});
    dialog.showModal();
  });
}

$("logout").onclick = () => busy($("logout"), async () => {
  if (!state.supabase || state.signingOut) return;
  const library = state.library;
  if (!library || !await confirmRemoval("Delete this workspace?",
    "All PDFs and their search indexes will be removed. You will lose access immediately. This cannot be undone.",
    "Delete workspace") || state.library !== library) return;
  state.signingOut = true;
  try {
    await request("/api/workspace", { method: "DELETE", library: state.library });
  } catch (error) {
    state.signingOut = false;
    status("libraryStatus", userError(error).message, true);
    return;
  }
  resetLibrary();
  const closingCall = endCall("Session ended.");
  let failure;
  try { ({ error: failure } = await state.supabase.auth.signOut()); }
  catch (error) { failure = error; }
  finally { state.signingOut = false; }
  await closingCall;
  if (failure) {
    try { await openLibrary(); }
    catch (error) { status("libraryStatus", userError(error).message, true); }
    status("status", "Could not sign out. Please try again.", true);
    return;
  }
  $("backToAgents").click();
  status("agentSelectionStatus", "Access revoked. File cleanup is pending.", false, true);
});

/* ---------------- Documents ---------------- */

const pending = (document) => ["queued", "processing"].includes(document.status);
const hasPendingDocuments = () => state.documents.some(pending) ||
  [...state.uploads.values()].some((item) => item.status === "processing");
const ingestionErrors = {
  invalid_pdf: "The PDF is damaged or invalid. Export a fresh copy and upload it again.",
  no_text: "The PDF has no selectable text. Apply OCR or upload a text-based version.",
  encrypted_pdf: "The PDF is protected. Remove its password before uploading it.",
  document_too_large: "The PDF is larger than 10 MiB. Reduce its size before uploading it.",
  page_limit: "The PDF exceeds the page limit. Split it into smaller files.",
  text_limit: "The extracted text exceeds the limit. Split it into smaller files.",
  chunk_limit: "The text creates too many chunks. Split it into smaller files.",
  processing_timeout: "Processing took too long. Retry from the library; simplify the PDF if it repeats.",
  provider_unavailable: "The processing service is unavailable. Retry from the library later.",
  ingestion_unavailable: "Temporary processing failure. Retry from the library.",
};
const retryableIngestion = new Set(["ingestion_unavailable", "processing_timeout", "provider_unavailable"]);
const ready = (document) => document.status === "ready" &&
  (!document.expires_at || Date.parse(document.expires_at) > Date.now());
const activeSelection = () => state.documents.filter((document) => ready(document) &&
  state.selected.has(document.id));

function updateCallButton() {
  const selection = activeSelection();
  const sample = state.source === "sample";
  const callsEnabled = sample
    ? state.sampleAvailable && state.configuration?.sample_calls_enabled
    : state.configuration?.calls_enabled;
  const canCall = !!state.source && Boolean(callsEnabled) && (sample || selection.length > 0);
  $("callBtn").disabled = !!state.call || !canCall;
  $("mobileCall").disabled = !!state.call || !canCall;
  const errorCode = sample
    ? !state.sampleAvailable
      ? state.sampleErrorCode
      : state.configuration?.sample_calls_error_code
    : state.configuration?.calls_error_code;
  const showCallError = !callsEnabled && !(sample && state.sampleRequest) && !(state.source === "library" && errorCode === "library_unavailable");
  status("callConfigStatus", showCallError
    ? API_MESSAGES[errorCode] ?? "Voice conversations are unavailable in this workspace."
    : "", showCallError);
  $("callHint").hidden = showCallError || (state.source === "library" && errorCode === "library_unavailable");
  $("callHint").textContent = !state.source
    ? "CHOOSE AN AGENT TO CONNECT"
    : sample && state.sampleRequest ? "CHECKING SOURCES"
    : sample && !state.sampleAvailable
      ? "SAMPLE SOURCES UNAVAILABLE"
    : !callsEnabled
      ? "VOICE CALLING UNAVAILABLE"
      : sample
        ? "DEMO · THREE SOURCES READY"
        : !selection.length
          ? "SELECT AT LEAST ONE DOCUMENT"
          : `${selection.length} DOCUMENT${selection.length === 1 ? "" : "S"} IN CONVERSATION`;
  $("mobileCallLabel").textContent = state.source === "sample"
    ? state.sampleAvailable ? "DEMO · 3 SOURCES" : "DEMO · SOURCES NOT READY"
    : `${selection.length} DOCUMENT${selection.length === 1 ? "" : "S"} SELECTED`;
  const showMobile = !!state.source && !!callsEnabled && !state.call && $("workspaceIssue").hidden;
  $("mobileCallBar").hidden = !showMobile;
  document.body.classList.toggle("has-call-target", showMobile);
}

function renderSelectionStatus() {
  const total = state.documents.filter(ready).length;
  const selected = state.documents.filter((document) => ready(document) &&
    state.selected.has(document.id)).length;
  $("selectionStatus").textContent = `${selected} of ${total} selected`;
  const toggle = $("selectAll");
  toggle.checked = total > 0 && selected === total;
  toggle.indeterminate = selected > 0 && selected < total;
  toggle.disabled = total === 0;
}

function renderLoading() {
  $("documents").replaceChildren(...Array.from({ length: 3 }, () => {
    const row = document.createElement("div");
    row.className = "skeleton";
    row.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
    return row;
  }));
}

function renderEmpty() {
  const empty = document.createElement("div");
  empty.className = "empty";
  const mark = document.createElement("span");
  mark.className = "empty__mark";
  mark.textContent = "◧";
  const title = document.createElement("h3");
  title.textContent = "Your library is empty";
  const text = document.createElement("p");
  const uploads = !$("addDocumentBtn").hidden;
  text.textContent = uploads
    ? "Add one or more PDFs. You can select them when they are ready."
    : "No documents are loaded. Try the logistics demo to start a conversation.";
  empty.append(mark, title, text);
  const action = document.createElement("button");
  action.type = "button";
  action.className = "btn btn--primary";
  action.textContent = uploads ? "Add documents" : "Try the demo";
  action.onclick = () => {
    if (!uploads) return $("sampleBtn").click();
    if (!state.uploadOpen) $("addDocumentBtn").click();
    $("dropzone").focus();
  };
  empty.append(action);
  $("documents").replaceChildren(empty);
}

function renderError(error) {
  status("libraryStatus", "");
  $("library").querySelector(".toolbar").hidden = true;
  $("library").querySelector(".bulk-select").hidden = true;
  const empty = document.createElement("div");
  empty.className = "empty empty--error";
  empty.setAttribute("role", "alert");
  const mark = document.createElement("span");
  mark.className = "empty__mark";
  mark.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 4h.01"/></svg>';
  const title = document.createElement("h3");
  title.textContent = error.code === "library_unavailable"
    ? "Private uploads are unavailable"
    : "Could not load the library";
  const text = document.createElement("p");
  text.textContent = error.message;
  empty.append(mark, title, text);
  if (error.retryable) {
    const action = document.createElement("button");
    action.type = "button";
    action.className = "btn btn--ghost";
    action.textContent = "Retry";
    action.onclick = () => busy(action, () => refreshDocuments(true));
    empty.append(action);
  }
  $("documents").replaceChildren(empty);
}

function actionButton(label, action, className = "linkbtn") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.onclick = (event) => {
    event.stopPropagation();
    void busy(button, action);
  };
  return button;
}

function setSelected(id, selected) {
  if (selected) state.selected.add(id);
  else state.selected.delete(id);
  const row = document.querySelector(`[data-doc-id="${CSS.escape(id)}"]`);
  if (row) {
    row.classList.toggle("is-selected", selected);
    const check = row.querySelector('input[type="checkbox"]');
    if (check) check.checked = selected;
  }
  renderSelectionStatus();
  updateCallButton();
}

async function openDocument(documentId, page = 1, errorTarget = "citationError") {
  const library = state.library;
  if (!library) return;
  const call = state.call;
  const tab = window.open("about:blank", "_blank");
  if (!tab) {
    status(errorTarget, "Allow pop-ups to open document citations.", true);
    return;
  }
  tab.opener = null;
  try {
    const { url } = await request(`/api/documents/${encodeURIComponent(documentId)}/file`, { library });
    tab.location.replace(`${url}#page=${page}`);
  } catch (error) {
    tab.close();
    if (state.library === library && state.call === call) status(errorTarget, error.message, true);
  }
}

function renderDocuments() {
  $("library").querySelector(".toolbar").hidden = false;
  $("library").querySelector(".bulk-select").hidden = false;
  const filter = $("filter").value.trim().toLocaleLowerCase();
  const shown = state.documents.filter((document) =>
    document.title.toLocaleLowerCase().includes(filter));
  if ($("sort").value === "asc") shown.reverse();
  const labels = {
    ready: "READY",
    awaiting_upload: "UPLOAD PENDING",
    queued: "QUEUED",
    processing: "PROCESSING",
    failed: "INDEXING FAILED",
    deleting: "DELETING",
  };

  if (!state.documents.length) {
    renderEmpty();
    renderSelectionStatus();
    updateCallButton();
    return;
  }
  if (!shown.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    const title = document.createElement("h3");
    title.textContent = "No titles match";
    const text = document.createElement("p");
    text.textContent = "Try another search or clear the filter to see the full library.";
    const action = document.createElement("button");
    action.type = "button";
    action.className = "btn btn--ghost";
      action.textContent = "Clear filter";
    action.onclick = () => { $("filter").value = ""; renderDocuments(); };
    empty.append(title, text, action);
    $("documents").replaceChildren(empty);
    updateCallButton();
    return;
  }

  $("documents").replaceChildren(...shown.map((record) => {
    const card = document.createElement("article");
    card.className = "doc";
    card.dataset.docId = record.id;
    const selectable = ready(record);
    if (selectable) {
      card.classList.add("is-selectable");
      if (state.selected.has(record.id)) card.classList.add("is-selected");
    }

    const check = document.createElement("label");
    check.className = "doc__check";
    if (selectable) {
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = state.selected.has(record.id);
      input.setAttribute("aria-label", `Include ${record.title} in conversation`);
      input.onchange = () => setSelected(record.id, input.checked);
      const box = document.createElement("span");
      box.className = "doc__box";
      check.append(input, box);
    } else {
      const box = document.createElement("span");
      box.className = "doc__box doc__box--off";
      check.append(box);
    }

    const body = document.createElement("div");
    const title = document.createElement("button");
    title.type = "button";
    title.className = "doc__title doc__title--button";
    title.setAttribute("aria-label", `View ${record.title}`);
    title.title = "View document";
    title.textContent = record.title;
    title.onclick = (event) => {
      event.stopPropagation();
      void busy(title, () => openDocument(record.id, 1, "libraryStatus"));
    };
    const meta = document.createElement("p");
    meta.className = "doc__meta mono";
    const created = record.created_at
      ? new Date(record.created_at).toLocaleDateString("en-US", { day: "2-digit", month: "short" })
      : "";
    const expiry = record.expires_at
      ? ` · EXPIRES ${new Date(record.expires_at).toLocaleDateString("en-US", { day: "2-digit", month: "short" })}`
      : "";
    const transferring = ["queued", "uploading"].includes(state.uploads.get(record.id)?.status);
    const label = transferring ? "UPLOADING" : labels[record.status] ?? record.status.toUpperCase();
    meta.textContent = `${label}${created ? ` · ${created}` : ""}${expiry}`;
    body.append(title, meta);
    if (record.error_code) {
      const error = document.createElement("p");
      error.className = "doc__error";
      error.textContent = ingestionErrors[record.error_code] ?? "The PDF could not be processed.";
      body.append(error);
    }

    const actions = document.createElement("div");
    actions.className = "doc__actions";
    const library = state.library;
    if (state.supabase && !transferring && (record.status === "awaiting_upload" ||
        retryableIngestion.has(record.error_code))) {
      const command = record.status === "awaiting_upload" ? "complete" : "retry";
      actions.append(actionButton(command === "complete" ? "Check status" : "Retry", async () => {
        try {
          const result = await request(`/api/documents/${record.id}/${command}`, { method: "POST", library });
          if (state.library !== library) return;
          const item = state.uploads.get(record.id);
          if (item && applyUploadStatus(item, result)) renderUploads();
          await refreshDocuments(true);
        } catch (error) {
          if (state.library === library) status("libraryStatus", error.message, true);
        }
      }));
    }
    if (!transferring) {
      const deleteButton = actionButton("Delete document", async () => {
      if (!await confirmRemoval("Delete this document?",
        `“${record.title}” will be removed from search and scheduled for deletion. To keep it for later, deselect it instead.`,
        "Delete PDF") || state.library !== library) return;
      try {
        await request(`/api/documents/${record.id}`, { method: "DELETE", library });
        if (state.library !== library) return;
        for (const [hash, reservation] of state.reservations) {
          if (reservation.id === record.id) state.reservations.delete(hash);
        }
        if (state.call?.library) await endCall("The document selection changed.");
        state.uploads.delete(record.id);
        state.selected.delete(record.id);
        state.known.delete(record.id);
        renderUploads();
        await refreshDocuments();
      } catch (error) {
        if (state.library === library) status("libraryStatus", error.message, true);
      }
      }, "icon-button icon-button--delete");
      deleteButton.innerHTML = "<svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M4 7h16M9 7V4h6v3m-8 0 1 13h6l1-13M10 11v5m4-5v5\"/></svg>";
      deleteButton.setAttribute("aria-label", `Delete ${record.title}`);
      deleteButton.title = "Delete document";
      actions.append(deleteButton);
    }

    card.append(check, body, actions);
    if (selectable) {
      card.onclick = (event) => {
        if (event.target.closest("button, a, label, input")) return;
        setSelected(record.id, !state.selected.has(record.id));
      };
    }
    return card;
  }));
  renderSelectionStatus();
  updateCallButton();
}

async function refreshDocuments(resetDeadline = false) {
  clearTimeout(state.poll);
  const library = state.library;
  if (!library || state.source !== "library") return;
  state.refresh?.abort();
  const refresh = new AbortController();
  state.refresh = refresh;
  if (resetDeadline) {
    state.pollUntil = Date.now() + 120_000;
    if (!state.documents.length) {
      renderLoading();
      status("libraryStatus", "Loading your library…");
    }
  }
  try {
    const { documents } = await request("/api/documents", { library, signal: refresh.signal });
    if (state.library !== library || refresh.signal.aborted || state.source !== "library") return;
    const changed = !documents.length || JSON.stringify(documents) !== JSON.stringify(state.documents);
    state.documents = documents;
    let updatedUploads = false;
    const readyIds = new Set(documents.filter(ready).map((document) => document.id));
    for (const id of [...state.selected]) if (!readyIds.has(id)) state.selected.delete(id);
    for (const document of documents) {
      const item = state.uploads.get(document.id);
      if (item && !["queued", "uploading"].includes(item.status) && applyUploadStatus(item, document)) {
        updatedUploads = true;
      }
      if (ready(document)) {
        if (!state.known.has(document.id)) state.selected.add(document.id);
        state.known.add(document.id);
      } else {
        state.known.delete(document.id);
        state.selected.delete(document.id);
      }
    }
    if (changed) renderDocuments();
    if (updatedUploads) renderUploads();
    if (hasPendingDocuments()) {
      if (Date.now() < state.pollUntil) {
      status("libraryStatus", "Preparing PDFs. The list will update automatically.");
        state.poll = setTimeout(refreshDocuments, 2000);
      } else {
      status("libraryStatus", "Processing is delayed. Press Refresh to check again.");
      }
    } else {
      status("libraryStatus", "");
    }
  } catch (error) {
    if (state.library !== library || refresh.signal.aborted || state.source !== "library") return;
    const failure = { ...userError(error), code: error.code };
    if (!state.documents.length) renderError(failure);
    else status("libraryStatus", failure.message, true);
    if (hasPendingDocuments() && Date.now() < state.pollUntil) state.poll = setTimeout(refreshDocuments, 3000);
  }
}

$("refresh").onclick = () => busy($("refresh"), () => refreshDocuments(true));
$("addDocumentBtn").onclick = () => {
  state.uploadOpen = !state.uploadOpen;
  $("upload").hidden = !state.uploadOpen;
  $("addDocumentBtn").setAttribute("aria-expanded", String(state.uploadOpen));
  if (state.uploadOpen) $("dropzone").focus();
};
$("filter").oninput = renderDocuments;
$("sort").onchange = renderDocuments;
$("selectAll").onchange = (event) => {
  for (const document of state.documents) {
    if (!ready(document)) continue;
    if (event.target.checked) state.selected.add(document.id);
    else state.selected.delete(document.id);
  }
  renderDocuments();
};

/* ---------------- Uploads ---------------- */

function renderUploads(duplicateNames = []) {
  const items = [...state.uploads.entries()].filter(([, item]) => !item.hidden);
  const labels = { queued: "QUEUED", uploading: "UPLOADING", processing: "PROCESSING", ready: "READY", error: "ERROR" };
  $("uploadQueue").replaceChildren(...items.map(([id, item]) => {
    const row = document.createElement("li");
    row.className = `queue__item is-${item.status}`;
    const name = document.createElement("span");
    name.className = "queue__name";
    name.textContent = item.status === "error" && item.message
      ? `${item.name} — ${item.message}`
      : item.name;
    const label = document.createElement("span");
    label.className = "queue__status mono";
    label.textContent = labels[item.status];
    const actions = document.createElement("span");
    actions.className = "queue__actions";
    if (item.status === "error" && item.retryable && item.file) {
      actions.append(actionButton("Retry", () => {
        item.status = "queued";
        renderUploads();
        $("dropzone").focus();
        drainUploads();
      }));
    }
    if (["ready", "error"].includes(item.status)) {
      const dismiss = actionButton("×", () => {
        if (item.id) {
          item.hidden = true;
          item.file = null;
        } else state.uploads.delete(id);
        renderUploads();
        $("dropzone").focus();
      }, "queue__dismiss");
      dismiss.setAttribute("aria-label", `Dismiss notice for ${item.name}`);
      actions.append(dismiss);
    }
    row.append(name, label, actions);
    return row;
  }));

  if (duplicateNames.length === 1) status("uploadStatus", `“${duplicateNames[0]}” was already added.`);
  else if (duplicateNames.length > 1) status("uploadStatus", `${duplicateNames.length} duplicate files were skipped.`);
  else status("uploadStatus", "");
}

function applyUploadStatus(item, result) {
  const next = pending(result) ? "processing" : { ready: "ready", failed: "error" }[result.status];
  if (!next) return false;
  const message = next === "error"
    ? ingestionErrors[result.error_code] ?? "The PDF could not be processed. Choose it again to retry."
    : "";
  const changed = item.status !== next || item.message !== message;
  Object.assign(item, { status: next, message, retryable: false, file: null });
  return changed;
}

function drainUploads() {
  const library = state.library;
  if (!library) return;
  for (const item of state.uploads.values()) {
    if (state.activeUploads >= MAX_UPLOADS) break;
    if (item.status !== "queued") continue;
    state.activeUploads += 1;
    item.status = "uploading";
    renderUploads();
    if (state.documents.some((document) => document.id === item.id)) renderDocuments();
    void uploadFile(item, library).finally(() => {
      state.activeUploads -= 1;
      drainUploads();
    });
  }
}

async function uploadFile(item, library) {
  const { id, title, file } = item;
  try {
    let result = await request("/api/documents", {
      method: "POST",
      library,
      json: { id, title, size_bytes: file.size },
    });
    if (state.library !== library) return;
    const { upload } = result;
    if (upload && state.supabase) {
      const { error } = await state.supabase.storage.from("voice-documents")
        .uploadToSignedUrl(upload.path, upload.token, file, { contentType: "application/pdf" });
      if (state.library !== library) return;
      if (error && ![String(error.statusCode), error.code, error.error]
        .some((code) => ["409", "Duplicate", "ResourceAlreadyExists"].includes(code))) {
        const code = error.code ?? error.error;
        if (code === "EntityTooLarge" || String(error.statusCode) === "413") {
          throw Object.assign(new Error("The file exceeds the storage limit. Reduce the PDF size."), {
            code: "storage_too_large", httpStatus: 413,
          });
        }
        if (String(code).includes("storage_size_quota") || String(error.statusCode) === "402") {
          throw Object.assign(new Error("Storage is full. Free up space or check your plan."), {
            code: "storage_quota",
          });
        }
        throw new Error("The PDF could not be uploaded. Check your connection and try again later.");
      }
      try {
        result = await request(`/api/documents/${id}/complete`, { method: "POST", library });
      } catch (error) {
        if (!userError(error).retryable) throw error;
        result = await request(`/api/documents/${id}`, { library });
        if (result.status === "awaiting_upload") throw error;
      }
    } else if (upload) {
      result = await request(upload.path, {
        method: "POST",
        body: file,
        library,
        headers: { "Content-Type": "application/pdf" },
      });
    }
    if (state.library !== library) return;
    if (!applyUploadStatus(item, result)) throw new Error("The upload was not confirmed. Choose the PDF again to retry.");
  } catch (error) {
    if (state.library !== library) return;
    item.status = "error";
    item.message = error.httpStatus === 413
      ? "The PDF exceeds the upload limit. Reduce its size before uploading."
      : error.code === "library_full"
        ? API_MESSAGES.library_full
        : error.code === "storage_quota"
          ? error.message
        : error.name === "TimeoutError" ? "The upload timed out. Check your connection and try again." : error.message;
    item.retryable = ![413, 422].includes(error.httpStatus) &&
      !["library_full", "storage_quota"].includes(error.code);
    if (!item.retryable) item.file = null;
  }
  renderUploads();
  if (state.documents.some((document) => document.id === item.id)) renderDocuments();
  void refreshDocuments(true);
}

function enqueueFiles(files) {
  const library = state.library;
  if (!library || $("upload").hidden) return;
  library.hashing = (library.hashing ?? Promise.resolve()).then(() => uploadFiles(files, library));
}

async function uploadFiles(files, library) {
  const duplicates = [];
  const maxPdf = state.configuration.upload_limits.max_pdf_bytes;
  for (const file of files) {
    if (state.library !== library) return;
    if (!/\.pdf$/i.test(file.name) || !file.size || file.size > maxPdf) {
      state.uploads.set(Symbol(), {
        name: file.name || "File",
        status: "error",
        message: !file.size
          ? "The file is empty."
          : file.size > maxPdf
            ? `The file exceeds ${Math.round(maxPdf / (1024 * 1024))} MiB. Reduce the PDF before uploading.`
            : "This is not a PDF file.",
      });
      renderUploads();
      continue;
    }
    let digest;
    try { digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer()); }
    catch {
      if (state.library !== library) return;
      state.uploads.set(Symbol(), { name: file.name, status: "error", message: "The file could not be read." });
      renderUploads();
      continue;
    }
    if (state.library !== library) return;
    const hex = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
    const key = `${library.owner}:${hex}`;
    let reservation = state.reservations.get(key);
    if (!reservation) {
      const title = (file.name.replace(/\.pdf$/i, "").trim() || "Document").slice(0, 120);
      reservation = { id: crypto.randomUUID(), title };
      state.reservations.set(key, reservation);
    }
    const previous = state.uploads.get(reservation.id);
    if (previous && !(previous.status === "error" && previous.retryable)) {
      previous.hidden = false;
      duplicates.push(file.name);
      continue;
    }
    const item = { ...reservation, file, name: previous?.name ?? file.name, status: "queued" };
    const saved = state.documents.find((document) => document.id === item.id);
    if (saved && applyUploadStatus(item, saved)) duplicates.push(file.name);
    state.uploads.set(item.id, item);
    drainUploads();
  }
  if (state.library === library) renderUploads(duplicates);
}

$("pdfInput").onchange = () => {
  const files = [...$("pdfInput").files];
  $("pdfInput").value = "";
  if (files.length) enqueueFiles(files);
};

const dropzone = $("dropzone");
for (const event of ["dragenter", "dragover"]) {
  dropzone.addEventListener(event, (dragEvent) => {
    dragEvent.preventDefault();
    dropzone.classList.add("is-dragover");
  });
}
for (const event of ["dragleave", "drop"]) {
  dropzone.addEventListener(event, (dragEvent) => {
    dragEvent.preventDefault();
    if (event === "dragleave" && dropzone.contains(dragEvent.relatedTarget)) return;
    dropzone.classList.remove("is-dragover");
  });
}
dropzone.addEventListener("drop", (dropEvent) => {
  const files = [...(dropEvent.dataTransfer?.files ?? [])];
  if (files.length) enqueueFiles(files);
});
dropzone.addEventListener("keydown", (keyEvent) => {
  if (keyEvent.target === dropzone && (keyEvent.key === "Enter" || keyEvent.key === " ")) {
    keyEvent.preventDefault();
    $("pdfInput").click();
  }
});

/* ---------------- Language ---------------- */

function setLanguage(language) {
  state.language = language;
  for (const [id, value] of [["langEs", "es"], ["langEn", "en"]]) {
    const active = value === language;
    $(id).classList.toggle("is-active", active);
    $(id).setAttribute("aria-pressed", String(active));
  }
}

$("langEs").onclick = () => setLanguage("es");
$("langEn").onclick = () => setLanguage("en");

/* ---------------- Citations ---------------- */

function renderConversation(call, result) {
  if (typeof result.turn_id !== "string" || !Number.isInteger(result.sequence) ||
      !["assistant", "user"].includes(result.role) || typeof result.text !== "string") return;
  if (call.turns.has(result.turn_id)) return;
  const row = document.createElement("li");
  row.className = "transcript-turn";
  const speaker = document.createElement("strong");
  speaker.className = "mono";
  speaker.textContent = result.role === "user" ? "YOU" : "AGENT";
  if (result.interrupted) speaker.textContent += " · INTERRUPTED";
  const speech = document.createElement("p");
  speech.textContent = result.text;
  row.append(speaker, speech);
  const links = document.createElement("ol");
  links.className = "sources-list";
  renderCitations(result.citations, links);
  if (links.childElementCount) row.append(links);
  call.turns.set(result.turn_id, { sequence: result.sequence, row });
  const ordered = [...call.turns.values()].sort((a, b) => a.sequence - b.sequence);
  const transcript = $("citations");
  const atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 40;
  const next = ordered[ordered.findIndex(item => item.row === row) + 1];
  transcript.insertBefore(row, next?.row ?? null);
  if (atBottom) transcript.scrollTop = transcript.scrollHeight;
  $("citationCount").textContent = String(ordered.length);
  $("citationsEmpty").hidden = true;
}

function renderCitations(items, links) {
  const safe = items.filter((item) =>
    typeof item.title === "string" && Number.isInteger(item.page) && item.page >= 1 &&
    typeof item.document_id === "string");
  links.replaceChildren(...safe.map((item, index) => {
    const row = document.createElement("li");
    row.className = "source";
    const number = document.createElement("span");
    number.className = "source__index mono";
    number.textContent = String(index + 1).padStart(2, "0");
    const body = document.createElement("div");
    const title = document.createElement("span");
    title.className = "source__title";
    title.textContent = item.title;
    const page = document.createElement("span");
    page.className = "source__page mono";
    page.textContent = `PAGE ${item.page}`;
    body.append(title, page);
    row.append(number, body);
    if (item.sample_key && SAMPLE_KEYS.includes(item.sample_key)) {
      const link = document.createElement("a");
      link.className = "source__open";
      link.textContent = "Open ↗";
      link.href = `/examples/${item.sample_key}#page=${item.page}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      row.append(link);
    } else {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "source__open";
      button.textContent = "Open ↗";
      button.onclick = () => busy(button, () => openDocument(item.document_id, item.page));
      row.append(button);
    }
    return row;
  }));

}

/* ---------------- Call ---------------- */

let sdk;
const loadLiveKit = () => sdk ??= import("https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/+esm")
  .catch((error) => { sdk = undefined; throw error; });

$("callBtn").onpointerenter = () => loadLiveKit().catch(() => {});
$("callBtn").onfocus = () => loadLiveKit().catch(() => {});
$("mobileCall").onpointerenter = () => loadLiveKit().catch(() => {});

const AGENT_STATE = "lk.agent.state";
const COLD_START_DELAY_MS = 4_000;
const CALL_STATES = {
  permission: ["MICROPHONE PERMISSION", "", "Allow access in the browser prompt."],
  connecting: ["CONNECTING…", "", "Opening the voice room."],
  reconnecting: ["RECONNECTING…", "", "Trying to recover the connection."],
  waiting: ["WAITING FOR AGENT…", "", "The agent is joining the room."],
  waking: [
    "WAKING UP AGENT…",
    "is-waking",
    "This portfolio demo scales to zero when idle to save hosting costs. First cold start can take 10–20 seconds.",
  ],
  connected: ["AGENT CONNECTED", "is-live", "Preparing the conversation."],
  listening: ["AGENT LISTENING", "is-listening", "Ask your question."],
  thinking: ["AGENT THINKING", "is-thinking", "Preparing the answer."],
  speaking: ["AGENT SPEAKING", "is-speaking", "You can interrupt when needed."],
};

const callBackground = document.querySelectorAll("[data-call-background]");

const AUDIO_BLOCKED_ERROR = "Your browser blocked audio. Select Enable audio to try again.";

const canPlayAudio = (call) => Boolean(call.room?.canPlaybackAudio)
  && (!call.audioContext || call.audioContext.state === "running");

function renderCallState(call) {
  const agentState = call.agent?.attributes[AGENT_STATE];
  const phase = call.connection !== "connected" ? call.connection
    : ["listening", "thinking", "speaking"].includes(agentState) ? agentState
      : call.agent ? "connected"
        : call.coldStart ? "waking" : "waiting";
  const [label, modifier, hint] = CALL_STATES[phase];
  const element = $("callState");
  if (element.textContent !== label) element.textContent = label;
  element.className = `call__state mono ${modifier}`.trim();
  element.dataset.state = phase;
  $("liveDot").hidden = call.connection !== "connected" || !call.agent;
  if (canPlayAudio(call) && call.mediaError === AUDIO_BLOCKED_ERROR) call.mediaError = "";
  const playbackBlocked = call.connection === "connected" && !!call.remoteTrack && !canPlayAudio(call);
  if (!playbackBlocked && document.activeElement === $("enableAudio")) $("hangupTop").focus();
  $("enableAudio").hidden = !playbackBlocked;
  $("callNote").textContent = call.mediaError || (playbackBlocked
    ? "Press Enable audio to hear the agent."
    : call.micPublication?.isMuted ? "Your microphone is muted." : hint);
}

function formatDuration(milliseconds) {
  const total = Math.max(0, Math.floor(milliseconds / 1000));
  const minutes = String(Math.floor(total / 60)).padStart(2, "0");
  const seconds = String(total % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function openCall(call) {
  $("callPanel").hidden = false;
  call.turns = new Map();
  $("citations").replaceChildren();
  $("citationCount").textContent = "0";
  $("citationsEmpty").hidden = false;
  status("citationError", "");
  $("muteBtn").disabled = true;
  $("muteBtn").textContent = "Mute microphone";
  $("muteBtn").setAttribute("aria-pressed", "false");
  $("muteBtn").removeAttribute("aria-busy");
  $("muteBtn").classList.remove("is-muted");
  $("callTimer").textContent = "00:00";
  document.body.classList.add("is-calling");
  $("hangupTop").focus({ preventScroll: true });
  for (const element of callBackground) element.inert = true;
  renderCallState(call);
}

function startViz(call) {
  const canvas = $("viz");
  const context = canvas.getContext("2d");
  const viz = { smooth: { user: 0, agent: 0 }, frame: 0 };
  call.viz = viz;

  const sides = [
    { side: "user", legend: $("userVoice"), colors: ["#258c77", "#b4f7de"] },
    { side: "agent", legend: $("agentVoice"), colors: ["#ff6b1a", "#ffe0c7"] },
  ];
  const bars = 21;
  let lastDraw = -Infinity;
  const draw = (now = performance.now()) => {
    viz.frame = requestAnimationFrame(draw);
    if (now - lastDraw < 32) return;
    lastDraw = now;
    const { width, height } = canvas.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const pixelWidth = Math.round(width * ratio);
    const pixelHeight = Math.round(height * ratio);
    if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
    if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
    context?.setTransform(ratio, 0, 0, ratio, 0, 0);
    context?.clearRect(0, 0, width, height);
    const gap = Math.max(1, width * 0.004);
    const half = width / 2;
    const barWidth = Math.max(0, (half - gap * (bars + 1)) / bars);

    for (const { side, legend, colors } of sides) {
      const local = side === "user";
      const muted = !!call.micPublication?.isMuted;
      const available = call.connection === "connected" && (local
        ? !!call.micPublication && !muted && call.mic.enabled
        : !!call.remoteTrack && !call.remoteTrack.isMuted && canPlayAudio(call));
      const participant = local ? call.room?.localParticipant : call.agent;
      const audioLevel = available ? participant?.audioLevel ?? 0 : 0;
      const active = audioLevel > 0.015;
      if (local && active) {
        call.lastVoiceAt = performance.now();
        call.audioStarted = false;
      } else if (!local && active && !call.audioStarted && call.lastVoiceAt) {
        call.audioStarted = true;
        // Estimación local de actividad de audio. No registra texto ni audio.
        performance.measure("voice-response", { start: call.lastVoiceAt, end: performance.now() });
      }
      const name = local
        ? muted ? "Microphone muted" : active ? "You are speaking" : "Your microphone"
        : active ? "Agent audio active" : "Agent audio";
      if (legend.textContent !== name) legend.textContent = name;
      if (legend.dataset.active !== String(active)) legend.dataset.active = String(active);
      if (!context || !barWidth || !height) continue;
      const gradient = context.createLinearGradient(0, height, 0, 0);
      gradient.addColorStop(0, colors[0]);
      gradient.addColorStop(1, colors[1]);
      context.fillStyle = gradient;
      const target = available ? Math.min(1, Math.pow(audioLevel, 0.75) * 1.35) : 0;
      const prev = viz.smooth[side] ?? 0;
      const smooth = prev + (target - prev) * (target > prev ? 0.38 : 0.16);
      viz.smooth[side] = smooth < 0.004 ? 0 : smooth;
      for (let index = 0; index < bars; index += 1) {
        const envelope = 0.25 + 0.75 * Math.sin(Math.PI * (index + 0.5) / bars);
        const level = viz.smooth[side] * envelope;
        const barHeight = Math.max(2, Math.pow(level, 1.2) * height * 0.9);
        const x = (local ? 0 : half) + gap + index * (barWidth + gap);
        context.beginPath();
        if (context.roundRect) context.roundRect(x, height - barHeight, barWidth, barHeight, barWidth / 2);
        else context.rect(x, height - barHeight, barWidth, barHeight);
        context.fill();
      }
    }
  };
  draw();
}

function setRemoteTrack(call, track) {
  if (call.remoteTrack === track) return;
  const audio = $("agentAudio");
  call.remoteTrack?.detach(audio);
  call.remoteTrack = track;
  if (track) {
    if (!call.audioContext) {
      audio.muted = false;
      audio.volume = 1;
    }
    track.attach(audio);
  } else {
    audio.pause();
    audio.srcObject = null;
    audio.muted = false;
    audio.volume = 1;
  }
}

function wireCall(call, { RoomEvent, Track }) {
  const room = call.room;
  const syncAgent = () => {
    if (state.call !== call) return;
    call.agent = [...room.remoteParticipants.values()].find((participant) => participant.isAgent);
    if (call.agent) call.agentSeen = true;
    const audio = call.agent && [...call.agent.audioTrackPublications.values()]
      .map((publication) => publication.track).find((track) => track?.kind === Track.Kind.Audio);
    setRemoteTrack(call, audio ?? null);
    const ready = ["listening", "thinking", "speaking"].includes(call.agent?.attributes[AGENT_STATE]);
    if (call.agent || ready || audio) {
      clearTimeout(call.coldStartTimer);
      call.coldStartTimer = null;
      call.coldStart = false;
    } else if (call.connection === "connected" && !call.agentSeen && !call.coldStart && !call.coldStartTimer) {
      call.coldStartTimer = setTimeout(() => {
        call.coldStartTimer = null;
        if (state.call === call && call.connection === "connected" && !call.agent) {
          call.coldStart = true;
          renderCallState(call);
        }
      }, COLD_START_DELAY_MS);
    }
    if (ready || audio) {
      clearTimeout(call.agentTimer);
      call.agentTimer = null;
    } else if (call.connection === "connected" && !call.agentTimer) {
      call.agentTimer = setTimeout(() => {
        if (state.call === call) void endCall("The agent did not become available. Start a new conversation to try again.", true);
      }, 60_000);
    }
    renderCallState(call);
  };
  const connected = () => {
    if (state.call !== call) return;
    call.connection = "connected";
    if (!call.startedAt) call.startedAt = Date.now();
    clearTimeout(call.reconnectTimer);
    syncAgent();
  };
  const reconnecting = () => {
    if (state.call !== call || call.connection === "reconnecting") return;
    call.connection = "reconnecting";
    clearTimeout(call.coldStartTimer);
    call.coldStartTimer = null;
    call.coldStart = false;
    clearTimeout(call.agentTimer);
    call.agentTimer = null;
    call.reconnectTimer = setTimeout(() => {
      if (state.call === call) void endCall("The connection could not be restored. Start a new conversation.", true);
    }, 30_000);
    renderCallState(call);
  };
  room.on(RoomEvent.Connected, connected);
  room.on(RoomEvent.SignalReconnecting, reconnecting);
  room.on(RoomEvent.Reconnecting, reconnecting);
  room.on(RoomEvent.Reconnected, connected);
  room.on(RoomEvent.Disconnected, () => {
    if (state.call === call && call.startedAt) void endCall("The voice connection was closed.", true);
  });
  room.on(RoomEvent.ParticipantConnected, syncAgent);
  room.on(RoomEvent.ParticipantDisconnected, syncAgent);
  room.on(RoomEvent.ParticipantAttributesChanged, (_changed, participant) => {
    if (participant.isAgent) syncAgent();
  });
  room.on(RoomEvent.TrackSubscribed, (track, _publication, participant) => {
    if (state.call === call && participant.isAgent && track.kind === Track.Kind.Audio) {
      syncAgent();
    }
  });
  room.on(RoomEvent.TrackUnsubscribed, (track) => {
    if (state.call === call && track === call.remoteTrack) {
      setRemoteTrack(call, null);
      renderCallState(call);
    }
  });
  room.on(RoomEvent.AudioPlaybackStatusChanged, () => {
    if (state.call === call) renderCallState(call);
  });
  room.registerTextStreamHandler(TOPIC, async (reader, participantInfo) => {
    if (!room.remoteParticipants.get(participantInfo.identity)?.isAgent) return;
    try {
      const result = JSON.parse(await reader.readAll());
      if (state.call === call && result.v === 1 && Array.isArray(result.citations)) renderConversation(call, result);
    } catch {
      if (state.call === call) status("citationError", "Document citations could not be read.", true);
    }
  });
  room.registerTextStreamHandler("documents.errors.v1", async (reader, participantInfo) => {
    if (!room.remoteParticipants.get(participantInfo.identity)?.isAgent) return;
    try {
      const result = JSON.parse(await reader.readAll());
      if (state.call === call && result.v === 1 && result.error === "audio_unavailable") {
        await endCall("Agent audio failed. Start a new conversation to try again.", true);
      }
    } catch {
      if (state.call === call) await endCall("Agent audio was lost. Start a new conversation.", true);
    }
  });
}

const AUDIO_CAPTURE_OPTIONS = {
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
  voiceIsolation: false,
};

function createPlaybackAudioContext() {
  const ua = navigator.userAgent || "";
  const platform = navigator.userAgentData?.platform || "";
  const isMobileOrAndroid = Boolean(navigator.userAgentData?.mobile)
    || /Android/i.test(platform)
    || /Android|iPhone|iPad|iPod|Mobile/i.test(ua);
  const isChromium = /\b(?:Chrome|Chromium|Edg)\//.test(ua);
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!isChromium || isMobileOrAndroid || typeof AudioCtx?.prototype?.setSinkId !== "function") {
    return null;
  }
  try {
    // Evita el chisporroteo en Chrome/Edge de escritorio (Windows Realtek/DTS APOs) al sustituir
    // el AudioContext interactive (10 ms) interno de livekit-client y WebRtcAudioRenderer por un
    // único AudioContext con buffer playback (20 ms) compatible con Chrome-wide AEC.
    const context = new AudioCtx({ latencyHint: "playback" });
    void context.resume().catch(() => {});
    return context;
  } catch {
    return null;
  }
}

async function startCall(event) {
  if (state.call || state.signingOut || !state.source) return;
  const source = state.source;
  const library = source === "library" ? state.library : null;
  const ids = source === "library" ? activeSelection().map((document) => document.id) : null;
  if (source === "library" && (!library || !ids.length)) {
    updateCallButton();
    status("callError", "Select at least one ready document before starting.", true);
    return;
  }
  const call = {
    abort: new AbortController(),
    library,
    opener: event.currentTarget,
    connection: "permission",
    remoteTrack: null,
  };
  state.call = call;
  $("callSummary").hidden = true;
  status("callError", "");
  openCall(call);
  updateCallButton();

  call.tick = setInterval(() => {
    if (call.startedAt) $("callTimer").textContent = formatDuration(Date.now() - call.startedAt);
  }, 1000);
  call.setupTimer = setTimeout(() => {
    if (state.call === call) void endCall("The connection or microphone permission timed out.", true);
  }, 60_000);

  try {
    if (!navigator.mediaDevices?.getUserMedia) {
      await endCall("Open this page over HTTPS or from localhost to use your microphone.", true);
      return;
    }
    call.audioContext = createPlaybackAudioContext();
    call.audioContext?.addEventListener("statechange", () => {
      if (state.call === call) renderCallState(call);
    }, { signal: call.abort.signal });
    startViz(call);
    const livekit = await loadLiveKit();
    if (state.call !== call) return;
    const localTrack = await livekit.createLocalAudioTrack(AUDIO_CAPTURE_OPTIONS);
    if (state.call !== call) {
      localTrack.stop();
      return;
    }
    call.localTrack = localTrack;
    call.mic = localTrack.mediaStreamTrack;
    if (!call.mic || call.mic.readyState === "ended") throw new Error("No microphone is available.");
    call.mic.addEventListener("ended", () => {
      if (state.call === call) void endCall("Microphone access was lost.", true);
    }, { once: true });
    call.connection = "connecting";
    renderCallState(call);

    const payload = await request("/api/calls", {
      method: "POST",
      library,
      signal: call.abort.signal,
      json: { source, document_ids: ids, mode: "ask", language: state.language },
    });
    if (state.call !== call) return;
    const room = new livekit.Room({
      adaptiveStream: true,
      dynacast: true,
      audioCaptureDefaults: AUDIO_CAPTURE_OPTIONS,
      ...(call.audioContext ? { webAudioMix: { audioContext: call.audioContext } } : {}),
    });
    call.room = room;
    wireCall(call, livekit);
    await room.startAudio().catch((error) => console.warn("No se pudo iniciar el audio del navegador.", error));
    if (state.call !== call) return;
    await room.connect(payload.url, payload.token, {
      websocketTimeout: 10_000,
      peerConnectionTimeout: 10_000,
    });
    if (state.call !== call) {
      await room.disconnect();
      return;
    }
    call.micPublication = await room.localParticipant.publishTrack(localTrack, {
      source: livekit.Track.Source.Microphone,
    });
    if (state.call !== call) return;
    clearTimeout(call.setupTimer);
    $("muteBtn").disabled = false;
    renderCallState(call);
    const seconds = Math.min(Number(payload.max_call_seconds) || 240, 240);
    const remaining = seconds * 1000 - (Date.now() - call.startedAt);
    call.timer = setTimeout(() => {
      if (state.call === call) void endCall("The conversation ended because it reached the time limit.");
    }, Math.max(0, remaining));
  } catch (error) {
    if (state.call !== call) return;
    const micErrors = {
      NotAllowedError: "Allow microphone access in your browser, then try again.",
      NotFoundError: "Connect a microphone, then try again.",
      NotReadableError: "The microphone is unavailable. Check whether another app is using it.",
      SecurityError: "Your browser blocked microphone access for this page.",
    };
    const message = (call.connection === "permission" && micErrors[error.name])
      || (call.room && "Could not connect to the voice room. Check your network and browser permissions, then try again.")
      || userError(error).message;
    await endCall(message, true);
  }
}

async function endCall(note = "Conversation ended.", error = false) {
  const call = state.call;
  if (!call) return;
  state.call = null;
  call.turns.clear();
  performance.clearMeasures("voice-response");
  $("citations").replaceChildren();
  call.abort.abort();
  clearTimeout(call.timer);
  clearTimeout(call.setupTimer);
  clearTimeout(call.coldStartTimer);
  clearTimeout(call.agentTimer);
  clearTimeout(call.reconnectTimer);
  clearInterval(call.tick);
  setRemoteTrack(call, null);
  if (call.viz) {
    cancelAnimationFrame(call.viz.frame);
  }
  call.localTrack?.stop();
  call.stream?.getTracks().forEach((track) => track.stop());
  $("callPanel").hidden = true;
  for (const element of callBackground) element.inert = false;
  document.body.classList.remove("is-calling");
  const completed = !error && call.startedAt && note === "Conversation ended.";
  $("callSummary").hidden = !completed;
  $("callDuration").textContent = completed ? formatDuration(Date.now() - call.startedAt) : "";
  status("callError", completed ? "" : note, error, !error);
  updateCallButton();
  if (call.opener.getClientRects().length && !call.opener.disabled) call.opener.focus({ preventScroll: true });
  else $(state.source === "sample" ? "sampleBtn" : "libraryBtn").focus({ preventScroll: true });
  if (completed || error) {
    const feedback = $(completed ? "callSummary" : "callError");
    feedback.scrollIntoView({ block: "nearest" });
  }
  try { await call.room?.disconnect(); }
  catch (disconnectError) { console.warn("No se pudo confirmar el cierre remoto.", disconnectError); }
  finally {
    if (call.audioContext && call.audioContext.state !== "closed") {
      try { await call.audioContext.close(); }
      catch (audioError) { console.warn("No se pudo cerrar el contexto de audio.", audioError); }
    }
  }
}

$("callBtn").onclick = startCall;
$("mobileCall").onclick = startCall;
$("hangupBtn").onclick = () => endCall();
$("hangupTop").onclick = () => endCall();
$("muteBtn").onclick = async () => {
  const call = state.call;
  const mic = call?.micPublication;
  if (!mic || call.mutePending) return;
  const button = $("muteBtn");
  call.mutePending = true;
  button.setAttribute("aria-busy", "true");
  try {
    if (mic.isMuted) await mic.unmute();
    else await mic.mute();
    call.mediaError = "";
  } catch {
    call.mediaError = "The microphone state could not be changed. Try again.";
  }
  if (state.call !== call) return;
  button.textContent = mic.isMuted ? "Unmute microphone" : "Mute microphone";
  button.classList.toggle("is-muted", mic.isMuted);
  button.setAttribute("aria-pressed", String(mic.isMuted));
  button.removeAttribute("aria-busy");
  call.mutePending = false;
  renderCallState(call);
};
$("enableAudio").onclick = async () => {
  const call = state.call;
  if (!call?.room) return;
  try {
    if (call.audioContext && call.audioContext.state !== "running") {
      let timer;
      try {
        await Promise.race([
          call.audioContext.resume(),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error("AudioContext resume timed out.")), 1500);
          }),
        ]);
      } finally {
        clearTimeout(timer);
      }
      if (state.call !== call) return;
    }
    await call.room.startAudio();
    if (state.call !== call) return;
    call.mediaError = canPlayAudio(call) ? "" : AUDIO_BLOCKED_ERROR;
  } catch {
    if (state.call !== call) return;
    call.mediaError = AUDIO_BLOCKED_ERROR;
  }
  renderCallState(call);
};
$("callPanel").addEventListener("keydown", (event) => {
  if (!state.call) return;
  if (event.key === "Escape") {
    event.preventDefault();
    void endCall();
  } else if (event.key === "Tab") {
    const controls = [...$("callDialog").querySelectorAll("button:not(:disabled), a[href]")]
      .filter((element) => element.getClientRects().length);
    const current = controls.indexOf(document.activeElement);
    const direction = event.shiftKey ? -1 : 1;
    const next = current === -1 && event.shiftKey ? controls.length - 1 : current + direction;
    if (current === -1 || next < 0 || next >= controls.length) {
      event.preventDefault();
      controls[(next + controls.length) % controls.length]?.focus();
    }
  }
});
window.addEventListener("pagehide", () => { void endCall(); });

setLanguage("en");
updateCallButton();
