const STORAGE_API_KEY = "agentic_tutor_api_key";
const STORAGE_USER_ID = "agentic_tutor_user_id";
const STORAGE_DISPLAY_NAME = "agentic_tutor_display_name";
const STORAGE_SUBJECT = "agentic_tutor_subject";
const STORAGE_LAST_MESSAGE = "agentic_tutor_last_message";

let sessionId = null;
let currentStatus = "READY";
let eventSource = null;
let apiKey = localStorage.getItem(STORAGE_API_KEY);
let userId = localStorage.getItem(STORAGE_USER_ID);
let userDisplayName = localStorage.getItem(STORAGE_DISPLAY_NAME);
let selectedSubject = localStorage.getItem(STORAGE_SUBJECT);
let lastUserMessage = localStorage.getItem(STORAGE_LAST_MESSAGE) || "";
let subjectCatalog = [];
let bootstrapTutorMessage = null;

const statusBadge = document.getElementById("statusBadge");
const domainNameEl = document.getElementById("domainName");
const activeModeEl = document.getElementById("activeMode");
const objectiveNameEl = document.getElementById("objectiveName");
const outputEl = document.getElementById("tutorOutput");
const messageInput = document.getElementById("messageInput");
const submitBtn = document.getElementById("submitBtn");
const stuckBtn = document.getElementById("stuckBtn");
const objectiveMasteryEl = document.getElementById("objectiveMastery");
const prereqMasteryEl = document.getElementById("prereqMastery");
const retrievalIndicatorEl = document.getElementById("retrievalIndicator");
const updateHint = document.getElementById("updateHint");
const lastUserMessageEl = document.getElementById("lastUserMessage");
const userDisplayNameEl = document.getElementById("userDisplayName");
const userApiKeyMaskEl = document.getElementById("userApiKeyMask");
const subjectSelect = document.getElementById("subjectSelect");
const addSubjectBtn = document.getElementById("addSubjectBtn");
const deleteSubjectBtn = document.getElementById("deleteSubjectBtn");
const switchUserBtn = document.getElementById("switchUserBtn");
const subjectDefinitionInput = document.getElementById("subjectDefinitionInput");
const scopeKindInput = document.getElementById("scopeKindInput");
const sourceNotesInput = document.getElementById("sourceNotesInput");
const contextNotesInput = document.getElementById("contextNotesInput");
const saveContextBtn = document.getElementById("saveContextBtn");

function authHeaders(extra = {}) {
  const headers = { ...extra };
  if (apiKey) {
    headers["x-api-key"] = apiKey;
  }
  return headers;
}

function setHint(message, isError = false) {
  updateHint.textContent = message;
  updateHint.classList.toggle("error", Boolean(isError));
}

function persistSelectedSubject(subject) {
  selectedSubject = subject;
  localStorage.setItem(STORAGE_SUBJECT, subject);
}

function renderLastUserMessage() {
  lastUserMessageEl.textContent = lastUserMessage || "-";
}

function persistLastUserMessage(message) {
  lastUserMessage = message;
  if (message) {
    localStorage.setItem(STORAGE_LAST_MESSAGE, message);
  } else {
    localStorage.removeItem(STORAGE_LAST_MESSAGE);
  }
  renderLastUserMessage();
}

function maskApiKey(key) {
  if (!key) return "-";
  if (key.length <= 12) return key;
  return `${key.slice(0, 8)}...${key.slice(-4)}`;
}

function renderIdentity() {
  userDisplayNameEl.textContent = userDisplayName || "Not signed in";
  userApiKeyMaskEl.textContent = maskApiKey(apiKey);
}

function clearIdentity() {
  apiKey = null;
  userId = null;
  userDisplayName = null;
  localStorage.removeItem(STORAGE_API_KEY);
  localStorage.removeItem(STORAGE_USER_ID);
  localStorage.removeItem(STORAGE_DISPLAY_NAME);
  renderIdentity();
}

function persistIdentity(payload) {
  apiKey = payload.api_key;
  userId = payload.user_id;
  userDisplayName = payload.display_name;
  localStorage.setItem(STORAGE_API_KEY, apiKey);
  localStorage.setItem(STORAGE_USER_ID, userId);
  localStorage.setItem(STORAGE_DISPLAY_NAME, userDisplayName);
  renderIdentity();
}

async function readErrorDetail(response, fallback) {
  try {
    const payload = await response.json();
    if (payload && typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
  } catch (_) {
    // Ignore JSON parse errors and use fallback text.
  }
  return fallback;
}

async function describeHttpFailure(response, fallback) {
  if (response.status === 401) {
    return "Authentication failed (401). Reset user to register a fresh learner identity.";
  }
  if (response.status === 404) {
    return "Session not found (404) for this learner. Reset user to create a new session.";
  }
  if (response.status === 409) {
    const detail = await readErrorDetail(response, fallback);
    return `Conflict (409): ${detail}`;
  }
  if (response.status === 400) {
    const detail = await readErrorDetail(response, fallback);
    return `Invalid request (400): ${detail}`;
  }
  const detail = await readErrorDetail(response, fallback);
  return `${detail} (HTTP ${response.status})`;
}

function setStatus(status) {
  currentStatus = status;
  const normalized = String(status || "READY").toUpperCase();
  statusBadge.textContent = normalized;
  statusBadge.className =
    "status " +
    (normalized === "READY"
      ? "ready"
      : normalized === "EVALUATING"
        ? "evaluating"
        : "diagnostic");

  const canInput = normalized === "READY" || normalized === "DIAGNOSTIC";
  messageInput.disabled = !canInput;
  submitBtn.disabled = !canInput;
  stuckBtn.disabled = !canInput;
  if (normalized === "EVALUATING") {
    setHint("Updating progress...");
  }
}

function fmtPct(value) {
  return `${Math.round((Number(value) || 0) * 100)}%`;
}

async function refreshState() {
  if (!sessionId) return;
  try {
    const response = await fetch(`/session/${sessionId}/state`, { headers: authHeaders() });
    if (!response.ok) {
      const message = await describeHttpFailure(response, "Could not load session state.");
      setHint(message, true);
      return;
    }

    const state = await response.json();
    domainNameEl.textContent = state.domain_name;
    activeModeEl.textContent = state.active_mode;
    objectiveNameEl.textContent = state.objective_concept_name || "-";
    objectiveMasteryEl.textContent = fmtPct(state.objective_mastery);
    const prereqs = (state.prerequisite_masteries || []).map(fmtPct);
    prereqMasteryEl.textContent = prereqs.length ? prereqs.join(" / ") : "-";
    retrievalIndicatorEl.textContent = state.retrieval_indicator;
    setStatus(state.status);
    setHint(`Session version: ${state.version}`);
  } catch (_) {
    setHint("Could not reach the server while loading session state.", true);
  }
}

function connectEvents() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(
    `/events?session_id=${sessionId}&api_key=${encodeURIComponent(apiKey || "")}`
  );

  eventSource.addEventListener("status_update", async (event) => {
    setStatus(event.data);
    if (String(event.data).toUpperCase() === "READY") {
      await refreshState();
      messageInput.focus();
    }
  });

  eventSource.onerror = () => {
    setHint("Event stream disconnected. Retrying connection...", true);
  };
}

function resetOutput() {
  outputEl.textContent = "Tutor output will stream here.";
  outputEl.dataset.streaming = "0";
}

function findSubjectByName(name) {
  return subjectCatalog.find((subject) => subject.name === name) || null;
}

function textOrEmpty(value) {
  return typeof value === "string" ? value : "";
}

function renderSubjectContext() {
  const subject = findSubjectByName(subjectSelect.value || selectedSubject);
  subjectDefinitionInput.value = textOrEmpty(subject && subject.definition);
  scopeKindInput.value = textOrEmpty(subject && subject.scope_kind);
  sourceNotesInput.value = textOrEmpty(subject && subject.source_notes);
  contextNotesInput.value = textOrEmpty(subject && subject.context_notes);
}

function contextPayloadFromInputs() {
  return {
    definition: subjectDefinitionInput.value.trim() || null,
    scope_kind: scopeKindInput.value.trim() || null,
    source_notes: sourceNotesInput.value.trim() || null,
    context_notes: contextNotesInput.value.trim() || null
  };
}

function updateSubjectActionButtons() {
  const subject = findSubjectByName(subjectSelect.value || selectedSubject);
  deleteSubjectBtn.disabled = !(subject && subject.is_user_defined);
  saveContextBtn.disabled = !subject;
  subjectDefinitionInput.disabled = !subject;
  scopeKindInput.disabled = !subject;
  sourceNotesInput.disabled = !subject;
  contextNotesInput.disabled = !subject;
}

function appendTutorChunk(text) {
  if (!outputEl.dataset.streaming || outputEl.dataset.streaming === "0") {
    outputEl.textContent = "";
    outputEl.dataset.streaming = "1";
  }
  outputEl.textContent += text;
  outputEl.scrollTop = outputEl.scrollHeight;
}

function endTutorStream() {
  outputEl.dataset.streaming = "0";
  outputEl.textContent += "\n";
}

function parseSseBlock(block) {
  const lines = block.split("\n");
  let eventType = "message";
  let data = "";

  for (const line of lines) {
    if (line.startsWith("event:")) {
      eventType = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      data += line.slice(5).trim();
    }
  }

  if (eventType === "tutor_chunk") {
    appendTutorChunk(data);
  } else if (eventType === "tutor_complete") {
    endTutorStream();
  } else if (eventType === "status_update") {
    setStatus(data);
  } else if (eventType === "error") {
    setHint(`Error: ${data}`, true);
  }
}

async function submit(signal = null) {
  if (!sessionId) {
    setHint("Session is not initialized yet.", true);
    return;
  }
  if (currentStatus !== "READY" && currentStatus !== "DIAGNOSTIC") {
    return;
  }

  const message = signal === "FATIGUE" ? "" : messageInput.value;
  const trimmedMessage = message.trim();
  if (signal !== "FATIGUE" && trimmedMessage) {
    persistLastUserMessage(trimmedMessage);
  }
  setStatus("EVALUATING");
  setHint("Streaming tutor response...");

  try {
    const response = await fetch("/submit", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ session_id: sessionId, message, signal })
    });

    if (!response.ok || !response.body) {
      setStatus("READY");
      const messageText = await describeHttpFailure(response, "Submit failed.");
      setHint(messageText, true);
      return;
    }

    if (signal !== "FATIGUE") {
      messageInput.value = "";
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";
      for (const block of blocks) {
        if (block.trim().startsWith(":")) continue;
        parseSseBlock(block);
      }
    }
  } catch (_) {
    setStatus("READY");
    setHint("Could not reach the server while submitting.", true);
  }
}

async function registerIdentity(displayName) {
  const response = await fetch("/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ display_name: displayName })
  });

  if (!response.ok) {
    const message = await describeHttpFailure(response, "Could not register learner.");
    throw new Error(message);
  }

  const payload = await response.json();
  persistIdentity(payload);
}

async function ensureIdentity() {
  renderIdentity();
  if (apiKey) {
    return;
  }
  await registerIdentity("Browser Learner");
  setHint(`Registered learner: ${userDisplayName}.`);
}

async function loadSubjects() {
  const response = await fetch("/subjects", { headers: authHeaders() });
  if (response.status === 401) {
    clearIdentity();
    setHint("Stored API key was invalid. Registering a new learner...", true);
    await registerIdentity("Browser Learner");
    return loadSubjects();
  }
  if (!response.ok) {
    const message = await describeHttpFailure(response, "Could not load subjects.");
    throw new Error(message);
  }

  const payload = await response.json();
  const subjects = Array.isArray(payload.subjects) ? payload.subjects : [];
  if (!subjects.length) {
    throw new Error("No subjects are configured.");
  }
  subjectCatalog = subjects;

  subjectSelect.innerHTML = "";
  for (const subject of subjectCatalog) {
    const unlocked = Boolean(subject.is_unlocked);
    const completed = Boolean(subject.is_completed);
    const option = document.createElement("option");
    option.value = subject.name;
    option.disabled = !unlocked;
    option.textContent = completed
      ? `${subject.name} (completed)`
      : unlocked
        ? subject.name
        : `${subject.name} (locked)`;
    subjectSelect.append(option);
  }

  const unlockedSubjects = subjectCatalog.filter((subject) => Boolean(subject.is_unlocked));
  const selectedRecord = findSubjectByName(selectedSubject);
  const effectiveSubject = selectedRecord && selectedRecord.is_unlocked
    ? selectedRecord.name
    : (unlockedSubjects[0] ? unlockedSubjects[0].name : subjectCatalog[0].name);
  persistSelectedSubject(effectiveSubject);
  subjectSelect.value = effectiveSubject;
  subjectSelect.disabled = unlockedSubjects.length === 0;
  renderSubjectContext();
  updateSubjectActionButtons();
}

async function bootstrapSession(subject = selectedSubject) {
  const requestPayload = { subject: subject || null };
  const response = await fetch("/session/bootstrap", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(requestPayload)
  });

  if (response.status === 401) {
    clearIdentity();
    setHint("Stored API key was invalid. Registering a new learner...", true);
    await registerIdentity("Browser Learner");
    return bootstrapSession(subject);
  }

  if (!response.ok) {
    const message = await describeHttpFailure(response, "Bootstrap failed.");
    throw new Error(message);
  }

  const responsePayload = await response.json();
  sessionId = responsePayload.session_id;
  bootstrapTutorMessage =
    responsePayload && typeof responsePayload.tutor_message === "string"
      ? responsePayload.tutor_message
      : null;
}

async function activateSubject(subject) {
  await bootstrapSession(subject);
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  resetOutput();
  if (bootstrapTutorMessage) {
    outputEl.textContent = bootstrapTutorMessage;
  }
  persistLastUserMessage("");
  persistSelectedSubject(subject);
  subjectSelect.value = subject;
  renderSubjectContext();
  updateSubjectActionButtons();
  bootstrapTutorMessage = null;
  connectEvents();
  await refreshState();
  messageInput.focus();
}

async function resetUser() {
  const suggested = userDisplayName || "Browser Learner";
  const nextDisplayName = window.prompt("New learner name", suggested);
  if (nextDisplayName === null) {
    return;
  }

  switchUserBtn.disabled = true;
  subjectSelect.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  try {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    sessionId = null;
    resetOutput();

    clearIdentity();
    persistLastUserMessage("");
    await registerIdentity(nextDisplayName.trim() || "Browser Learner");
    await activateSubject(selectedSubject || subjectSelect.value);
    setHint(`Reset complete. Active learner: ${userDisplayName}.`);
  } catch (error) {
    setHint(error.message || "Could not reset learner identity.", true);
  } finally {
    switchUserBtn.disabled = false;
    subjectSelect.disabled = false;
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
  }
}

async function switchSubject() {
  const subject = subjectSelect.value;
  if (!subject || subject === selectedSubject) {
    return;
  }

  subjectSelect.disabled = true;
  switchUserBtn.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  try {
    await activateSubject(subject);
    setHint(`Subject changed to ${subject}.`);
  } catch (error) {
    subjectSelect.value = selectedSubject || "";
    setHint(error.message || "Could not switch subject.", true);
  } finally {
    subjectSelect.disabled = false;
    switchUserBtn.disabled = false;
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
  }
}

async function addSubject() {
  const rawName = window.prompt("New subject name", "");
  if (rawName === null) {
    return;
  }
  const name = rawName.trim();
  if (!name) {
    setHint("Subject name cannot be empty.", true);
    return;
  }

  const currentSubject = findSubjectByName(selectedSubject);
  let parentSubjectName = null;
  if (currentSubject) {
    const useCurrentAsParent = window.confirm(
      `Build "${name}" on "${currentSubject.name}"?\n\nOK = child subject\nCancel = choose standalone or abort.`
    );
    if (useCurrentAsParent) {
      parentSubjectName = currentSubject.name;
    } else {
      const createStandalone = window.confirm(
        `Create "${name}" as a standalone subject?\n\nOK = standalone subject\nCancel = abort creation.`
      );
      if (!createStandalone) {
        setHint("Subject creation cancelled.");
        return;
      }
    }
  }

  addSubjectBtn.disabled = true;
  subjectSelect.disabled = true;
  switchUserBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  try {
    const response = await fetch("/subjects", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ name, parent_subject_name: parentSubjectName })
    });
    if (!response.ok) {
      const message = await describeHttpFailure(response, "Could not create subject.");
      throw new Error(message);
    }
    const payload = await response.json();
    const createdName = payload && payload.subject ? payload.subject.name : name;
    const createdParentName = payload && payload.subject ? payload.subject.parent_name : parentSubjectName;

    await loadSubjects();
    const createdSubject = findSubjectByName(createdName);
    if (createdSubject && createdSubject.is_unlocked) {
      await activateSubject(createdSubject.name);
      setHint(`Created subject: ${createdSubject.name}.`);
    } else {
      setHint(
        `Created subject: ${createdName}. Complete ${createdParentName || "its parent"} to unlock it.`
      );
    }
  } catch (error) {
    setHint(error.message || "Could not create subject.", true);
  } finally {
    addSubjectBtn.disabled = false;
    subjectSelect.disabled = false;
    switchUserBtn.disabled = false;
    updateSubjectActionButtons();
  }
}

async function deleteSubject() {
  const subject = findSubjectByName(subjectSelect.value || selectedSubject);
  if (!subject) {
    setHint("No subject selected.", true);
    return;
  }
  if (!subject.is_user_defined) {
    setHint("Only user-defined subjects can be deleted.", true);
    return;
  }

  const confirmed = window.confirm(
    `Delete "${subject.name}" and all of its child subjects?\n\nThis cannot be undone.`
  );
  if (!confirmed) {
    return;
  }

  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  subjectSelect.disabled = true;
  switchUserBtn.disabled = true;
  saveContextBtn.disabled = true;
  try {
    const response = await fetch(`/subjects/${encodeURIComponent(subject.subject_id)}`, {
      method: "DELETE",
      headers: authHeaders()
    });
    if (!response.ok) {
      const message = await describeHttpFailure(response, "Could not delete subject.");
      throw new Error(message);
    }

    const payload = await response.json();
    const deletedIds = Array.isArray(payload.deleted_subject_ids) ? payload.deleted_subject_ids : [];
    const childCount = Math.max(0, deletedIds.length - 1);

    await loadSubjects();
    await activateSubject(selectedSubject || subjectSelect.value);
    setHint(
      childCount > 0
        ? `Deleted subject: ${subject.name} (+${childCount} child subjects).`
        : `Deleted subject: ${subject.name}.`
    );
  } catch (error) {
    setHint(error.message || "Could not delete subject.", true);
  } finally {
    addSubjectBtn.disabled = false;
    subjectSelect.disabled = false;
    switchUserBtn.disabled = false;
    updateSubjectActionButtons();
  }
}

async function saveSubjectContext() {
  const subject = findSubjectByName(subjectSelect.value || selectedSubject);
  if (!subject) {
    setHint("No subject selected.", true);
    return;
  }

  const payload = contextPayloadFromInputs();
  saveContextBtn.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  subjectSelect.disabled = true;
  switchUserBtn.disabled = true;
  try {
    const response = await fetch(`/subjects/${encodeURIComponent(subject.subject_id)}/context`, {
      method: "PATCH",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    if (!response.ok) {
      const message = await describeHttpFailure(response, "Could not save subject context.");
      throw new Error(message);
    }

    await loadSubjects();
    renderSubjectContext();
    setHint(`Saved context for ${subject.name}.`);
  } catch (error) {
    setHint(error.message || "Could not save subject context.", true);
  } finally {
    addSubjectBtn.disabled = false;
    subjectSelect.disabled = false;
    switchUserBtn.disabled = false;
    updateSubjectActionButtons();
  }
}

submitBtn.addEventListener("click", () => submit(null));
stuckBtn.addEventListener("click", () => submit("FATIGUE"));
switchUserBtn.addEventListener("click", resetUser);
addSubjectBtn.addEventListener("click", () => {
  void addSubject();
});
deleteSubjectBtn.addEventListener("click", () => {
  void deleteSubject();
});
saveContextBtn.addEventListener("click", () => {
  void saveSubjectContext();
});
subjectSelect.addEventListener("change", () => {
  renderSubjectContext();
  updateSubjectActionButtons();
  void switchSubject();
});
messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    submit(null);
  }
});

(async function init() {
  try {
    renderLastUserMessage();
    await ensureIdentity();
    await loadSubjects();
    await activateSubject(selectedSubject || subjectSelect.value);
  } catch (error) {
    setHint(error.message || "Initialization failed.", true);
  }
})();
