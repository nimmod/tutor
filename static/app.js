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
let profileLoaded = false;

const statusBadge = document.getElementById("statusBadge");
const domainNameEl = document.getElementById("domainName");
const activeModeEl = document.getElementById("activeMode");
const tutorActionEl = document.getElementById("tutorAction");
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
const userNameInput = document.getElementById("userNameInput");
const userApiKeyInput = document.getElementById("userApiKeyInput");
const createUserBtn = document.getElementById("createUserBtn");
const useApiKeyBtn = document.getElementById("useApiKeyBtn");
const subjectSelect = document.getElementById("subjectSelect");
const addSubjectBtn = document.getElementById("addSubjectBtn");
const deleteSubjectBtn = document.getElementById("deleteSubjectBtn");
const switchUserBtn = document.getElementById("switchUserBtn");
const subjectDefinitionInput = document.getElementById("subjectDefinitionInput");
const scopeKindInput = document.getElementById("scopeKindInput");
const sourceNotesInput = document.getElementById("sourceNotesInput");
const contextNotesInput = document.getElementById("contextNotesInput");
const saveContextBtn = document.getElementById("saveContextBtn");
const ageBandSelect = document.getElementById("ageBandSelect");
const abilityLevelSelect = document.getElementById("abilityLevelSelect");
const writingFluencySelect = document.getElementById("writingFluencySelect");
const cognitiveStyleInput = document.getElementById("cognitiveStyleSelect");
const saveProfileBtn = document.getElementById("saveProfileBtn");
const targetLevelEl = document.getElementById("targetLevel");
const targetShapeEl = document.getElementById("targetShape");
const targetStructureEl = document.getElementById("targetStructure");
const targetElementsEl = document.getElementById("targetElements");
const targetRationaleEl = document.getElementById("targetRationale");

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
  if (userDisplayName) {
    userNameInput.value = userDisplayName;
  }
  userApiKeyInput.value = apiKey || "";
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

function setIdentityControlsDisabled(disabled) {
  userNameInput.disabled = disabled;
  userApiKeyInput.disabled = disabled;
  createUserBtn.disabled = disabled;
  useApiKeyBtn.disabled = disabled;
  switchUserBtn.disabled = disabled;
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

function persistIdentityFromAuth(user, key) {
  apiKey = key;
  userId = user.user_id;
  userDisplayName = user.display_name;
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
    return "Authentication failed (401). Use Create User or Load User with a valid API key.";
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

function fmtTutorAction(value) {
  if (!value) return "-";
  const normalized = String(value).trim().toUpperCase();
  const map = {
    ASK_DEFINITION: "Definition",
    ASK_EXAMPLE: "Example",
    ASK_CONTRAST: "Contrast",
    ASK_APPLICATION: "Apply",
    RETRIEVAL_CHECK: "Recall",
    RETEACH: "Reteach"
  };
  return map[normalized] || normalized;
}

function setSelectValueSafe(selectEl, value, fallback) {
  const allValues = Array.from(selectEl.options).map((option) => option.value);
  selectEl.value = allValues.includes(value) ? value : fallback;
}

function setProfileControlsDisabled(disabled) {
  ageBandSelect.disabled = disabled;
  abilityLevelSelect.disabled = disabled;
  writingFluencySelect.disabled = disabled;
  cognitiveStyleInput.disabled = disabled;
  saveProfileBtn.disabled = disabled;
}

function renderWritingTarget(target) {
  if (!target) {
    targetLevelEl.textContent = "-";
    targetShapeEl.textContent = "Waiting for session guidance...";
    targetStructureEl.textContent = "-";
    targetElementsEl.innerHTML = "";
    targetRationaleEl.textContent = "-";
    return;
  }

  targetLevelEl.textContent = target.demand_level || "-";
  const shapeParts = [target.response_type, target.target_length].filter(Boolean);
  targetShapeEl.textContent = shapeParts.length ? shapeParts.join(" | ") : "No target provided.";
  targetStructureEl.textContent = target.structure || "-";

  targetElementsEl.innerHTML = "";
  const requiredElements = Array.isArray(target.required_elements) ? target.required_elements : [];
  for (const item of requiredElements) {
    const li = document.createElement("li");
    li.textContent = item;
    targetElementsEl.append(li);
  }
  if (!requiredElements.length && target.prompt_hint) {
    const li = document.createElement("li");
    li.textContent = target.prompt_hint;
    targetElementsEl.append(li);
  }
  targetRationaleEl.textContent = target.rationale || "Target selected from current mode and progress.";
}

async function loadProfile() {
  if (!sessionId) return;
  const response = await fetch(`/profile?session_id=${sessionId}`, { headers: authHeaders() });
  if (!response.ok) {
    const message = await describeHttpFailure(response, "Could not load learner profile.");
    throw new Error(message);
  }

  const payload = await response.json();
  const profile = payload && payload.profile ? payload.profile : {};
  setSelectValueSafe(ageBandSelect, profile.age_band, "adult");
  setSelectValueSafe(abilityLevelSelect, profile.ability_level, "intermediate");
  setSelectValueSafe(writingFluencySelect, profile.writing_fluency, "developing");
  cognitiveStyleInput.value =
    typeof profile.cognitive_style === "string" && profile.cognitive_style.trim()
      ? profile.cognitive_style.trim()
      : "mixed";
  profileLoaded = true;
}

async function saveProfile() {
  if (!sessionId) {
    setHint("Session is not initialized yet.", true);
    return;
  }
  const payload = {
    age_band: ageBandSelect.value,
    ability_level: abilityLevelSelect.value,
    writing_fluency: writingFluencySelect.value,
    cognitive_style: cognitiveStyleInput.value.trim() || "mixed"
  };

  setProfileControlsDisabled(true);
  try {
    const response = await fetch(`/profile?session_id=${sessionId}`, {
      method: "PATCH",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    if (!response.ok) {
      const message = await describeHttpFailure(response, "Could not save learner profile.");
      throw new Error(message);
    }
    await refreshState();
    setHint("Learner profile saved.");
  } catch (error) {
    setHint(error.message || "Could not save learner profile.", true);
  } finally {
    setProfileControlsDisabled(false);
  }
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
    if (tutorActionEl) tutorActionEl.textContent = fmtTutorAction(state.tutor_action);
    objectiveNameEl.textContent = state.objective_concept_name || "-";
    objectiveMasteryEl.textContent = fmtPct(state.objective_mastery);
    const prereqs = (state.prerequisite_masteries || []).map(fmtPct);
    prereqMasteryEl.textContent = prereqs.length ? prereqs.join(" / ") : "-";
    retrievalIndicatorEl.textContent = state.retrieval_indicator;
    renderWritingTarget(state.writing_target || null);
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
      // Preserve payload whitespace across chunk boundaries.
      // SSE framing uses `data: `, so remove only the framing separator space.
      let piece = line.slice(5);
      if (piece.startsWith(" ")) {
        piece = piece.slice(1);
      }
      if (data) {
        data += "\n";
      }
      data += piece;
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

async function fetchCurrentUser() {
  const response = await fetch("/auth/me", { headers: authHeaders() });
  if (!response.ok) {
    const message = await describeHttpFailure(response, "Could not load learner identity.");
    throw new Error(message);
  }
  return response.json();
}

async function ensureIdentity() {
  renderIdentity();
  if (apiKey) {
    try {
      const user = await fetchCurrentUser();
      persistIdentityFromAuth(user, apiKey);
      return;
    } catch (_) {
      clearIdentity();
      setHint("Stored API key was invalid. Create a new user or load an existing API key.", true);
    }
  }
  const suggestedName = userNameInput.value.trim() || "Browser Learner";
  await registerIdentity(suggestedName);
  setHint(`Registered learner: ${userDisplayName}.`);
}

async function loadSubjects() {
  const response = await fetch("/subjects", { headers: authHeaders() });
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
  profileLoaded = false;
  connectEvents();
  await refreshState();
  await loadProfile();
  setProfileControlsDisabled(false);
  messageInput.focus();
}

async function initializeForCurrentIdentity() {
  await loadSubjects();
  await activateSubject(selectedSubject || subjectSelect.value);
}

async function createUserFromInput() {
  const displayName = userNameInput.value.trim() || "Browser Learner";
  setIdentityControlsDisabled(true);
  subjectSelect.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
  try {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    sessionId = null;
    resetOutput();
    clearIdentity();
    persistLastUserMessage("");
    await registerIdentity(displayName);
    await initializeForCurrentIdentity();
    setHint(`Created and loaded learner: ${userDisplayName}.`);
  } catch (error) {
    setHint(error.message || "Could not create learner.", true);
  } finally {
    setIdentityControlsDisabled(false);
    subjectSelect.disabled = false;
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
  }
}

async function loadUserFromApiKey() {
  const nextApiKey = userApiKeyInput.value.trim();
  if (!nextApiKey) {
    setHint("Paste an API key to load an existing learner.", true);
    return;
  }

  const previous = { apiKey, userId, userDisplayName };
  setIdentityControlsDisabled(true);
  subjectSelect.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
  try {
    apiKey = nextApiKey;
    localStorage.setItem(STORAGE_API_KEY, nextApiKey);
    const user = await fetchCurrentUser();
    persistIdentityFromAuth(user, nextApiKey);
    await initializeForCurrentIdentity();
    setHint(`Loaded learner: ${userDisplayName}.`);
  } catch (error) {
    apiKey = previous.apiKey;
    userId = previous.userId;
    userDisplayName = previous.userDisplayName;
    if (apiKey) {
      localStorage.setItem(STORAGE_API_KEY, apiKey);
    } else {
      localStorage.removeItem(STORAGE_API_KEY);
    }
    if (userId) {
      localStorage.setItem(STORAGE_USER_ID, userId);
    } else {
      localStorage.removeItem(STORAGE_USER_ID);
    }
    if (userDisplayName) {
      localStorage.setItem(STORAGE_DISPLAY_NAME, userDisplayName);
    } else {
      localStorage.removeItem(STORAGE_DISPLAY_NAME);
    }
    renderIdentity();
    setHint(error.message || "Could not load learner with that API key.", true);
  } finally {
    setIdentityControlsDisabled(false);
    subjectSelect.disabled = false;
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
  }
}

async function resetUser() {
  setIdentityControlsDisabled(true);
  subjectSelect.disabled = true;
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
  try {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    sessionId = null;
    resetOutput();

    clearIdentity();
    persistLastUserMessage("");
    const nextDisplayName = userNameInput.value.trim() || "Browser Learner";
    await registerIdentity(nextDisplayName);
    await initializeForCurrentIdentity();
    setHint(`Reset complete. Active learner: ${userDisplayName}.`);
  } catch (error) {
    setHint(error.message || "Could not reset learner identity.", true);
  } finally {
    setIdentityControlsDisabled(false);
    subjectSelect.disabled = false;
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
  }
}

async function switchSubject() {
  const subject = subjectSelect.value;
  if (!subject || subject === selectedSubject) {
    return;
  }

  subjectSelect.disabled = true;
  setIdentityControlsDisabled(true);
  addSubjectBtn.disabled = true;
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
  try {
    await activateSubject(subject);
    setHint(`Subject changed to ${subject}.`);
  } catch (error) {
    subjectSelect.value = selectedSubject || "";
    setHint(error.message || "Could not switch subject.", true);
  } finally {
    subjectSelect.disabled = false;
    setIdentityControlsDisabled(false);
    addSubjectBtn.disabled = false;
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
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
  setIdentityControlsDisabled(true);
  deleteSubjectBtn.disabled = true;
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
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
    setIdentityControlsDisabled(false);
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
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
  setIdentityControlsDisabled(true);
  saveContextBtn.disabled = true;
  setProfileControlsDisabled(true);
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
    setIdentityControlsDisabled(false);
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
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
  setIdentityControlsDisabled(true);
  setProfileControlsDisabled(true);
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
    setIdentityControlsDisabled(false);
    updateSubjectActionButtons();
    setProfileControlsDisabled(false);
  }
}

submitBtn.addEventListener("click", () => submit(null));
stuckBtn.addEventListener("click", () => submit("FATIGUE"));
createUserBtn.addEventListener("click", () => {
  void createUserFromInput();
});
useApiKeyBtn.addEventListener("click", () => {
  void loadUserFromApiKey();
});
switchUserBtn.addEventListener("click", resetUser);
userNameInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    void createUserFromInput();
  }
});
userApiKeyInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    void loadUserFromApiKey();
  }
});
addSubjectBtn.addEventListener("click", () => {
  void addSubject();
});
deleteSubjectBtn.addEventListener("click", () => {
  void deleteSubject();
});
saveContextBtn.addEventListener("click", () => {
  void saveSubjectContext();
});
saveProfileBtn.addEventListener("click", () => {
  void saveProfile();
});
for (const profileSelect of [
  ageBandSelect,
  abilityLevelSelect,
  writingFluencySelect,
  cognitiveStyleInput
]) {
  profileSelect.addEventListener("input", () => {
    if (profileLoaded) {
      setHint("Profile changed. Click Save Profile to apply.");
    }
  });
}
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
    setIdentityControlsDisabled(true);
    setProfileControlsDisabled(true);
    renderLastUserMessage();
    renderWritingTarget(null);
    await ensureIdentity();
    await loadSubjects();
    await activateSubject(selectedSubject || subjectSelect.value);
  } catch (error) {
    setHint(error.message || "Initialization failed.", true);
  } finally {
    setIdentityControlsDisabled(false);
  }
})();
