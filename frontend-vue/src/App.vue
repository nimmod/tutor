<template>
  <main class="app-shell">
    <header class="panel header-panel">
      <div>
        <h1>Agentic Tutor (Vue)</h1>
        <p class="muted">Session: <strong>{{ sessionId || "none" }}</strong></p>
        <div class="header-facts">
          <div class="header-fact">
            <span class="header-fact-label">Domain</span>
            <strong>{{ domainName || "Not selected" }}</strong>
          </div>
          <div class="header-fact">
            <span class="header-fact-label">Mode</span>
            <strong>{{ activeMode || "Not started" }}</strong>
          </div>
          <div class="header-fact">
            <span class="header-fact-label">Action</span>
            <strong>{{ displayTutorAction }}</strong>
          </div>
          <div class="header-fact">
            <span class="header-fact-label">Objective</span>
            <strong>{{ objectiveName || "Not set yet" }}</strong>
          </div>
        </div>
      </div>
      <div :class="['status-pill', statusClass]">{{ currentStatus }}</div>
    </header>

    <nav class="panel tab-strip" aria-label="App sections">
      <button type="button" :class="{ active: activeTab === 'learn' }" @click="activeTab = 'learn'">Tutor</button>
      <button type="button" :class="{ active: activeTab === 'user' }" @click="activeTab = 'user'">User</button>
      <button type="button" :class="{ active: activeTab === 'subjects' }" @click="activeTab = 'subjects'">Subjects</button>
    </nav>

    <template v-if="activeTab === 'user'">
      <IdentityPanel
        :user-display-name="userDisplayName"
        :api-key-mask="maskApiKey(apiKey)"
        :draft-name="draftName"
        :api-key-input="apiKeyInput"
        :subjects="subjects"
        :selected-subject="selectedSubject"
        :busy="isIdentityBusy"
        @update:draft-name="draftName = $event"
        @update:api-key-input="apiKeyInput = $event"
        @create-user="createUser"
        @load-user="loadUserFromApiKey"
        @reset-user="resetUser"
        @select-subject="handleSubjectSelection"
        @bootstrap-subject="bootstrapSelectedSubject()"
      />

      <ProfilePanel
        :profile="profile"
        @update:profile="profile = $event"
        @save-profile="saveProfile"
      />
    </template>

    <template v-else-if="activeTab === 'subjects'">
      <section class="panel" v-if="apiKey">
        <div class="panel-head">
          <h2>Subject Management</h2>
          <p class="muted">
            Selected:
            <strong>{{ selectedSubjectSummary ? selectedSubjectSummary.name : "none" }}</strong>
            <template v-if="selectedSubjectSummary && !selectedSubjectSummary.is_unlocked"> (locked)</template>
            <template v-if="selectedSubjectSummary && selectedSubjectSummary.is_completed"> (completed)</template>
          </p>
        </div>

        <div class="field-grid">
          <label>
            Subject To Edit
            <select
              :value="selectedSubject"
              :disabled="isSubjectBusy || !subjects.length"
              @change="setSubjectForManagement($event.target.value)"
            >
              <option v-for="subject in subjects" :key="subject.subject_id" :value="subject.name">
                {{ subjectManagementLabel(subject) }}
              </option>
            </select>
          </label>

          <label>
            New Subject Name
            <input
              v-model="newSubjectName"
              type="text"
              maxlength="120"
              placeholder="e.g. Evolution of Buddhism in the East"
              :disabled="isSubjectBusy"
            />
          </label>

          <label>
            <input type="checkbox" v-model="newSubjectAsChild" :disabled="isSubjectBusy || !selectedSubjectSummary" />
            Build on currently selected subject
          </label>

          <div class="button-row">
            <button type="button" @click="addSubject" :disabled="isSubjectBusy">Add Subject</button>
            <button
              type="button"
              class="danger"
              @click="deleteSelectedSubject"
              :disabled="isSubjectBusy || !selectedSubjectSummary || !selectedSubjectSummary.is_user_defined"
            >
              Delete Selected Subject
            </button>
          </div>

          <label class="full-row">
            Definition
            <textarea
              v-model="subjectContext.definition"
              maxlength="4000"
              placeholder="What this subject covers."
              :disabled="isSubjectBusy || !selectedSubjectSummary"
            />
          </label>

          <label>
            Scope Kind
            <input
              v-model="subjectContext.scope_kind"
              type="text"
              maxlength="240"
              placeholder="e.g. Thought and history"
              :disabled="isSubjectBusy || !selectedSubjectSummary"
            />
          </label>

          <label class="full-row">
            Source Notes
            <textarea
              v-model="subjectContext.source_notes"
              maxlength="4000"
              placeholder="Preferred sources, periods, methods."
              :disabled="isSubjectBusy || !selectedSubjectSummary"
            />
          </label>

          <label class="full-row">
            Context Notes
            <textarea
              v-model="subjectContext.context_notes"
              maxlength="4000"
              placeholder="Extra constraints and goals for this learner."
              :disabled="isSubjectBusy || !selectedSubjectSummary"
            />
          </label>

          <button type="button" @click="saveSubjectContext" :disabled="isSubjectBusy || !selectedSubjectSummary">
            Save Subject Context
          </button>
        </div>
      </section>

      <section class="panel" v-else>
        <h2>Subject Management</h2>
        <p class="muted">Create or load a user first to manage subjects.</p>
      </section>
    </template>

    <template v-else>
      <section class="panel state-panel" v-if="sessionId">
        <div><span class="muted">Objective mastery</span><strong>{{ fmtPct(objectiveMastery) }}</strong></div>
        <div><span class="muted">Prereqs</span><strong>{{ prereqMasteryText }}</strong></div>
        <div><span class="muted">Retrieval</span><strong>{{ retrievalIndicator || "-" }}</strong></div>
        <div><span class="muted">Version</span><strong>{{ sessionVersion }}</strong></div>
      </section>

      <section class="panel target-panel" v-if="sessionId">
        <div class="target-header">
          <h2>Writing Target</h2>
          <span class="target-level">{{ writingTarget?.demand_level || "-" }}</span>
        </div>
        <p class="target-shape">{{ writingTargetShape }}</p>
        <p class="target-structure">{{ writingTarget?.structure || "-" }}</p>
        <ul class="target-elements" v-if="writingTargetElements.length">
          <li v-for="item in writingTargetElements" :key="item">{{ item }}</li>
        </ul>
        <p class="target-rationale">
          {{ writingTarget?.rationale || "Target selected from current mode and progress." }}
        </p>
      </section>

      <section class="panel" v-if="!sessionId">
        <h2>Tutor Workspace</h2>
        <p class="muted">Open the User tab to create or load a learner and start a subject session.</p>
      </section>

      <section class="panel">
        <h2>Tutor Output</h2>
        <pre class="tutor-message">{{ tutorOutput || "Tutor output will stream here." }}</pre>
      </section>

      <section class="panel" v-if="sessionId">
        <h2>Your Response</h2>
        <p class="muted">Last message: <strong>{{ lastUserMessage || "-" }}</strong></p>
        <label>
          Message
          <textarea
            v-model="messageInput"
            placeholder="Write your answer here..."
            :disabled="isSubmitting || !canRespond"
          />
        </label>
        <div class="button-row">
          <button type="button" :disabled="isSubmitting || !canRespond" @click="submitTurn(null)">
            Submit
          </button>
          <button type="button" class="ghost" :disabled="isSubmitting || !canRespond" @click="submitTurn('FATIGUE')">
            I'm Stuck
          </button>
        </div>
      </section>
    </template>

    <section class="panel" v-if="messageText">
      <p :class="['message', messageKind]">{{ messageText }}</p>
    </section>
  </main>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import IdentityPanel from "./components/IdentityPanel.vue";
import ProfilePanel from "./components/ProfilePanel.vue";
import { useTutorApi } from "./composables/useTutorApi";

const STORAGE_LAST_MESSAGE = "agentic_tutor_last_message";

const api = useTutorApi();

const apiKey = ref("");
const userId = ref("");
const userDisplayName = ref("");
const draftName = ref("Browser Learner");
const apiKeyInput = ref("");
const activeTab = ref("learn");

const subjects = ref([]);
const selectedSubject = ref("");
const sessionId = ref("");
const domainName = ref("");

const activeMode = ref("");
const tutorAction = ref("");
const objectiveName = ref("");
const objectiveMastery = ref(0);
const prerequisiteMasteries = ref([]);
const retrievalIndicator = ref("");
const sessionVersion = ref(0);
const currentStatus = ref("READY");
const writingTarget = ref(null);

const tutorOutput = ref("");
const messageInput = ref("");
const lastUserMessage = ref(localStorage.getItem(STORAGE_LAST_MESSAGE) || "");

const profile = ref({
  age_band: "adult",
  ability_level: "intermediate",
  writing_fluency: "developing",
  cognitive_style: "mixed"
});

const newSubjectName = ref("");
const newSubjectAsChild = ref(true);
const isSubjectBusy = ref(false);
const subjectContext = ref({
  definition: "",
  scope_kind: "",
  source_notes: "",
  context_notes: ""
});

const messageText = ref("");
const messageKind = ref("info");
const isSubmitting = ref(false);
const isBootstrapping = ref(false);
const isIdentityActionBusy = ref(false);
let eventSource = null;

const selectedSubjectSummary = computed(() =>
  subjects.value.find((subject) => subject.name === selectedSubject.value) || null
);

const statusClass = computed(() => {
  if (currentStatus.value === "EVALUATING") return "status-evaluating";
  if (currentStatus.value === "READY") return "status-ready";
  if (currentStatus.value === "DIAGNOSTIC") return "status-diagnostic";
  return "status-default";
});

const prereqMasteryText = computed(() => {
  if (!prerequisiteMasteries.value.length) return "-";
  return prerequisiteMasteries.value.map(fmtPct).join(" / ");
});

const formattedTutorAction = computed(() => {
  const normalized = (tutorAction.value || "").trim().toUpperCase();
  if (!normalized) return "-";
  const map = {
    ASK_DEFINITION: "Definition",
    ASK_EXAMPLE: "Example",
    ASK_CONTRAST: "Contrast",
    ASK_APPLICATION: "Apply",
    RETRIEVAL_CHECK: "Recall",
    RETEACH: "Reteach"
  };
  return map[normalized] || normalized;
});

const displayTutorAction = computed(() => (
  formattedTutorAction.value === "-" ? "Not set yet" : formattedTutorAction.value
));

const writingTargetShape = computed(() => {
  if (!writingTarget.value) return "Waiting for session guidance...";
  const parts = [writingTarget.value.response_type, writingTarget.value.target_length].filter(Boolean);
  return parts.length ? parts.join(" | ") : "No target provided.";
});

const writingTargetElements = computed(() => {
  if (!writingTarget.value) return [];
  const required = Array.isArray(writingTarget.value.required_elements)
    ? writingTarget.value.required_elements.filter(Boolean)
    : [];
  if (required.length) return required;
  return writingTarget.value.prompt_hint ? [writingTarget.value.prompt_hint] : [];
});

const isIdentityBusy = computed(
  () => isBootstrapping.value || isIdentityActionBusy.value || isSubjectBusy.value
);
const canRespond = computed(
  () => currentStatus.value === "READY" || currentStatus.value === "DIAGNOSTIC"
);

watch([selectedSubject, subjects], () => {
  syncSubjectContextFromSelected();
});

function setMessage(text, kind = "info") {
  messageText.value = text;
  messageKind.value = kind;
}

function normalizeOptional(value) {
  const text = typeof value === "string" ? value.trim() : "";
  return text ? text : null;
}

function syncSubjectContextFromSelected() {
  const subject = selectedSubjectSummary.value;
  if (!subject) {
    subjectContext.value = {
      definition: "",
      scope_kind: "",
      source_notes: "",
      context_notes: ""
    };
    return;
  }
  subjectContext.value = {
    definition: subject.definition || "",
    scope_kind: subject.scope_kind || "",
    source_notes: subject.source_notes || "",
    context_notes: subject.context_notes || ""
  };
}

function clearIdentity() {
  apiKey.value = "";
  userId.value = "";
  userDisplayName.value = "";
  localStorage.removeItem(api.storage.keys.apiKey);
  localStorage.removeItem(api.storage.keys.userId);
  localStorage.removeItem(api.storage.keys.displayName);
}

function closeEvents() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
}

function clearSession() {
  closeEvents();
  sessionId.value = "";
  domainName.value = "";
  tutorOutput.value = "";
  subjects.value = [];
  selectedSubject.value = "";
  activeMode.value = "";
  tutorAction.value = "";
  objectiveName.value = "";
  objectiveMastery.value = 0;
  prerequisiteMasteries.value = [];
  retrievalIndicator.value = "";
  sessionVersion.value = 0;
  currentStatus.value = "READY";
  writingTarget.value = null;
  messageInput.value = "";
  newSubjectName.value = "";
  newSubjectAsChild.value = true;
  syncSubjectContextFromSelected();
}

function persistIdentity(payload) {
  apiKey.value = payload.api_key;
  userId.value = payload.user_id;
  userDisplayName.value = payload.display_name;
  apiKeyInput.value = payload.api_key;
  draftName.value = payload.display_name;
  localStorage.setItem(api.storage.keys.apiKey, apiKey.value);
  localStorage.setItem(api.storage.keys.userId, userId.value);
  localStorage.setItem(api.storage.keys.displayName, userDisplayName.value);
}

function persistSelectedSubject(name) {
  selectedSubject.value = name || "";
  if (selectedSubject.value) {
    localStorage.setItem(api.storage.keys.subject, selectedSubject.value);
  } else {
    localStorage.removeItem(api.storage.keys.subject);
  }
}

function persistLastUserMessage(message) {
  const next = (message || "").trim();
  lastUserMessage.value = next;
  if (next) {
    localStorage.setItem(STORAGE_LAST_MESSAGE, next);
  } else {
    localStorage.removeItem(STORAGE_LAST_MESSAGE);
  }
}

function fmtPct(value) {
  return `${Math.round((Number(value) || 0) * 100)}%`;
}

function maskApiKey(value) {
  if (!value) return "-";
  if (value.length <= 12) return value;
  return `${value.slice(0, 8)}...${value.slice(-4)}`;
}

function subjectManagementLabel(subject) {
  if (!subject) return "";
  if (!subject.is_unlocked) return `${subject.name} (locked)`;
  if (subject.is_completed) return `${subject.name} (completed)`;
  return subject.name;
}

async function loadSubjects() {
  subjects.value = await api.listSubjects(apiKey.value);
}

async function initializeSubjects() {
  await loadSubjects();
  if (!subjects.value.length) {
    throw new Error("No subjects available.");
  }

  const unlocked = subjects.value.filter((item) => item.is_unlocked);
  const preferred = localStorage.getItem(api.storage.keys.subject) || selectedSubject.value;
  const preferredMatch = unlocked.find((item) => item.name === preferred);
  const fallback = unlocked[0] || subjects.value[0];
  persistSelectedSubject((preferredMatch || fallback).name);
}

async function refreshState() {
  if (!sessionId.value || !apiKey.value) return;
  const state = await api.getSessionState(apiKey.value, sessionId.value);
  domainName.value = state.domain_name || selectedSubject.value || "";
  activeMode.value = state.active_mode || "";
  tutorAction.value = state.tutor_action || "";
  objectiveName.value = state.objective_concept_name || "";
  objectiveMastery.value = Number(state.objective_mastery || 0);
  prerequisiteMasteries.value = Array.isArray(state.prerequisite_masteries)
    ? state.prerequisite_masteries
    : [];
  retrievalIndicator.value = state.retrieval_indicator || "";
  sessionVersion.value = Number(state.version || 0);
  currentStatus.value = String(state.status || "READY").toUpperCase();
  writingTarget.value = state.writing_target || null;
}

function connectEvents() {
  closeEvents();
  if (!sessionId.value || !apiKey.value) return;

  eventSource = api.openStatusEvents(apiKey.value, sessionId.value, {
    onStatusUpdate: async (status) => {
      const normalized = String(status || "").toUpperCase() || "READY";
      currentStatus.value = normalized;
      if (normalized === "READY") {
        try {
          await refreshState();
        } catch {
          setMessage("Could not refresh state after status update.", "error");
        }
      }
    },
    onError: () => {
      setMessage("Status stream disconnected. Retrying...", "error");
    }
  });
}

async function bootstrapSelectedSubject(overrideSubjectName = null) {
  const chosen = (overrideSubjectName || selectedSubject.value || "").trim();
  if (!apiKey.value) {
    setMessage("Create or load a user first.", "error");
    return;
  }
  if (!chosen) {
    setMessage("Choose a subject first.", "error");
    return;
  }

  const subject = subjects.value.find((item) => item.name === chosen) || null;
  if (subject && !subject.is_unlocked) {
    setMessage(`Subject ${chosen} is locked. Complete its parent first.`, "error");
    return;
  }

  isBootstrapping.value = true;
  try {
    const payload = await api.bootstrap(apiKey.value, chosen);
    sessionId.value = payload.session_id;
    tutorOutput.value = payload.tutor_message || "";
    persistLastUserMessage("");
    messageInput.value = "";
    persistSelectedSubject(chosen);
    await refreshState();
    await loadProfile();
    connectEvents();
    setMessage(`Session started for ${chosen}.`, "success");
  } finally {
    isBootstrapping.value = false;
  }
}

async function handleSubjectSelection(name) {
  const chosen = (name || "").trim();
  if (!chosen) {
    persistSelectedSubject("");
    return;
  }
  if (chosen === selectedSubject.value) {
    return;
  }

  const previous = selectedSubject.value;
  persistSelectedSubject(chosen);

  if (!apiKey.value || isSubmitting.value || isSubjectBusy.value) {
    return;
  }

  const subject = subjects.value.find((item) => item.name === chosen) || null;
  if (subject && !subject.is_unlocked) {
    setMessage(`Subject ${chosen} is locked. Complete its parent first.`, "error");
    return;
  }

  isSubjectBusy.value = true;
  try {
    await bootstrapSelectedSubject(chosen);
  } catch (error) {
    persistSelectedSubject(previous);
    setMessage(error.message || "Could not switch subject.", "error");
  } finally {
    isSubjectBusy.value = false;
  }
}

function setSubjectForManagement(name) {
  const chosen = (name || "").trim();
  if (!chosen) return;
  const subject = subjects.value.find((item) => item.name === chosen) || null;
  if (!subject) return;
  persistSelectedSubject(chosen);
}

async function addSubject() {
  const name = (newSubjectName.value || "").trim();
  if (!name) {
    setMessage("Subject name cannot be empty.", "error");
    return;
  }

  const parentSubjectName =
    newSubjectAsChild.value && selectedSubjectSummary.value ? selectedSubjectSummary.value.name : null;

  isSubjectBusy.value = true;
  try {
    const payload = await api.createSubject(apiKey.value, {
      name,
      parent_subject_name: parentSubjectName
    });
    const created = payload && payload.subject ? payload.subject : null;
    await loadSubjects();

    if (created && created.name) {
      persistSelectedSubject(created.name);
    }
    newSubjectName.value = "";

    const selected = selectedSubjectSummary.value;
    if (selected && selected.is_unlocked) {
      await bootstrapSelectedSubject(selected.name);
      setMessage(`Created subject: ${selected.name}.`, "success");
    } else {
      setMessage(
        `Created subject: ${created?.name || name}. Complete ${created?.parent_name || "its parent"} to unlock it.`,
        "info"
      );
    }
  } catch (error) {
    setMessage(error.message || "Could not create subject.", "error");
  } finally {
    isSubjectBusy.value = false;
  }
}

async function deleteSelectedSubject() {
  const subject = selectedSubjectSummary.value;
  if (!subject) {
    setMessage("No subject selected.", "error");
    return;
  }
  if (!subject.is_user_defined) {
    setMessage("Only user-defined subjects can be deleted.", "error");
    return;
  }

  const confirmed = window.confirm(
    `Delete "${subject.name}" and its child subjects? This cannot be undone.`
  );
  if (!confirmed) return;

  isSubjectBusy.value = true;
  try {
    const payload = await api.deleteSubject(apiKey.value, subject.subject_id);
    const deletedIds = Array.isArray(payload.deleted_subject_ids) ? payload.deleted_subject_ids : [];
    const childCount = Math.max(0, deletedIds.length - 1);

    await loadSubjects();

    if (!subjects.value.length) {
      clearSession();
      setMessage("Deleted subject, but no subjects remain.", "info");
      return;
    }

    const unlocked = subjects.value.filter((item) => item.is_unlocked);
    const fallback = unlocked[0] || subjects.value[0];
    persistSelectedSubject(fallback.name);

    if (fallback.is_unlocked) {
      await bootstrapSelectedSubject(fallback.name);
    }

    setMessage(
      childCount > 0
        ? `Deleted subject: ${subject.name} (+${childCount} child subjects).`
        : `Deleted subject: ${subject.name}.`,
      "success"
    );
  } catch (error) {
    setMessage(error.message || "Could not delete subject.", "error");
  } finally {
    isSubjectBusy.value = false;
  }
}

async function saveSubjectContext() {
  const subject = selectedSubjectSummary.value;
  if (!subject) {
    setMessage("No subject selected.", "error");
    return;
  }

  isSubjectBusy.value = true;
  try {
    await api.updateSubjectContext(apiKey.value, subject.subject_id, {
      definition: normalizeOptional(subjectContext.value.definition),
      scope_kind: normalizeOptional(subjectContext.value.scope_kind),
      source_notes: normalizeOptional(subjectContext.value.source_notes),
      context_notes: normalizeOptional(subjectContext.value.context_notes)
    });
    await loadSubjects();
    syncSubjectContextFromSelected();
    setMessage(`Saved context for ${subject.name}.`, "success");
  } catch (error) {
    setMessage(error.message || "Could not save subject context.", "error");
  } finally {
    isSubjectBusy.value = false;
  }
}

async function loadProfile() {
  if (!sessionId.value) return;
  const response = await api.getProfile(apiKey.value, sessionId.value);
  profile.value = {
    age_band: response.profile.age_band,
    ability_level: response.profile.ability_level,
    writing_fluency: response.profile.writing_fluency,
    cognitive_style: response.profile.cognitive_style || "mixed"
  };
}

async function createUser() {
  isIdentityActionBusy.value = true;
  try {
    const created = await api.register((draftName.value || "Browser Learner").trim());
    persistIdentity(created);
    await initializeSubjects();
    await bootstrapSelectedSubject();
    activeTab.value = "learn";
  } catch (error) {
    setMessage(error.message || "Could not create user.", "error");
  } finally {
    isIdentityActionBusy.value = false;
  }
}

async function loadUserFromApiKey() {
  isIdentityActionBusy.value = true;
  const previous = {
    apiKey: apiKey.value,
    userId: userId.value,
    userDisplayName: userDisplayName.value,
    apiKeyInput: apiKeyInput.value,
    draftName: draftName.value
  };
  try {
    const nextKey = (apiKeyInput.value || "").trim();
    if (!nextKey) {
      setMessage("Paste an API key first.", "error");
      return;
    }
    const me = await api.authMe(nextKey);
    persistIdentity({ ...me, api_key: nextKey });
    await initializeSubjects();
    await bootstrapSelectedSubject();
    activeTab.value = "learn";
    setMessage(`Loaded user ${userDisplayName.value}.`, "success");
  } catch (error) {
    apiKey.value = previous.apiKey;
    userId.value = previous.userId;
    userDisplayName.value = previous.userDisplayName;
    apiKeyInput.value = previous.apiKeyInput;
    draftName.value = previous.draftName;

    if (apiKey.value) {
      localStorage.setItem(api.storage.keys.apiKey, apiKey.value);
    } else {
      localStorage.removeItem(api.storage.keys.apiKey);
    }
    if (userId.value) {
      localStorage.setItem(api.storage.keys.userId, userId.value);
    } else {
      localStorage.removeItem(api.storage.keys.userId);
    }
    if (userDisplayName.value) {
      localStorage.setItem(api.storage.keys.displayName, userDisplayName.value);
    } else {
      localStorage.removeItem(api.storage.keys.displayName);
    }
    setMessage(error.message || "Could not load user.", "error");
  } finally {
    isIdentityActionBusy.value = false;
  }
}

async function saveProfile() {
  try {
    if (!sessionId.value) {
      setMessage("Start a session before saving profile.", "error");
      return;
    }
    const payload = {
      age_band: profile.value.age_band,
      ability_level: profile.value.ability_level,
      writing_fluency: profile.value.writing_fluency,
      cognitive_style: (profile.value.cognitive_style || "mixed").trim() || "mixed"
    };
    const response = await api.patchProfile(apiKey.value, sessionId.value, payload);
    profile.value = { ...response.profile };
    setMessage("Profile saved.", "success");
  } catch (error) {
    setMessage(error.message || "Could not save profile.", "error");
  }
}

function resetUser() {
  clearIdentity();
  clearSession();
  activeTab.value = "user";
  draftName.value = "Browser Learner";
  apiKeyInput.value = "";
  profile.value = {
    age_band: "adult",
    ability_level: "intermediate",
    writing_fluency: "developing",
    cognitive_style: "mixed"
  };
  setMessage("User reset. Create or load a learner.", "info");
}

function appendTutorChunk(text) {
  tutorOutput.value += text;
}

async function submitTurn(signal = null) {
  if (!sessionId.value) {
    setMessage("Start a session first.", "error");
    return;
  }
  if (!canRespond.value || isSubmitting.value) {
    return;
  }

  const outbound = signal === "FATIGUE" ? "" : messageInput.value;
  const trimmed = outbound.trim();
  if (signal !== "FATIGUE" && !trimmed) {
    setMessage("Write a response before submitting.", "error");
    return;
  }

  if (signal !== "FATIGUE") {
    persistLastUserMessage(trimmed);
  }

  isSubmitting.value = true;
  currentStatus.value = "EVALUATING";
  tutorOutput.value = "";

  try {
    await api.submitStream(
      apiKey.value,
      { session_id: sessionId.value, message: outbound, signal },
      ({ eventType, data }) => {
        if (eventType === "tutor_chunk") {
          appendTutorChunk(data);
        } else if (eventType === "tutor_complete") {
          tutorOutput.value += "\n";
        } else if (eventType === "status_update") {
          currentStatus.value = String(data || "READY").toUpperCase();
        } else if (eventType === "error") {
          setMessage(`Error: ${data}`, "error");
        }
      }
    );

    if (signal !== "FATIGUE") {
      messageInput.value = "";
    }

    let refreshed = false;
    for (let attempt = 0; attempt < 18; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 200));
      await refreshState();
      if (currentStatus.value === "READY") {
        refreshed = true;
        break;
      }
    }
    if (!refreshed) {
      setMessage("Turn processed, but state is still updating.", "info");
    }
  } catch (error) {
    setMessage(error.message || "Submit failed.", "error");
    currentStatus.value = "READY";
  } finally {
    isSubmitting.value = false;
  }
}

onMounted(async () => {
  try {
    const storedApiKey = localStorage.getItem(api.storage.keys.apiKey) || "";
    const storedUserName = localStorage.getItem(api.storage.keys.displayName) || "";
    const storedUserId = localStorage.getItem(api.storage.keys.userId) || "";

    if (!storedApiKey) {
      activeTab.value = "user";
      setMessage("Create or load a learner to begin.", "info");
      return;
    }

    apiKeyInput.value = storedApiKey;
    draftName.value = storedUserName || "Browser Learner";
    const me = await api.authMe(storedApiKey);
    persistIdentity({
      api_key: storedApiKey,
      user_id: me.user_id || storedUserId,
      display_name: me.display_name || storedUserName || "Learner"
    });

    await initializeSubjects();
    await bootstrapSelectedSubject();
    activeTab.value = "learn";
  } catch (error) {
    clearIdentity();
    clearSession();
    activeTab.value = "user";
    setMessage(error.message || "Could not restore previous user.", "error");
  }
});

onBeforeUnmount(() => {
  closeEvents();
});
</script>
