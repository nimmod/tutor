<template>
  <main class="app-shell probe-shell">
    <header class="panel probe-header">
      <div>
        <h1>Learning Pipeline Probe</h1>
        <p class="muted">Lightweight UI for human end-to-end pipeline testing.</p>
      </div>
      <a class="probe-link" href="/">Open Full UI</a>
    </header>

    <section class="panel">
      <div class="probe-grid">
        <label>
          Display Name
          <input v-model="draftName" type="text" maxlength="120" :disabled="isIdentityBusy" />
        </label>
        <label>
          API Key
          <input v-model="apiKeyInput" type="text" :disabled="isIdentityBusy" placeholder="Paste API key" />
        </label>
      </div>
      <div class="button-row">
        <button type="button" @click="createUser" :disabled="isIdentityBusy">Create User</button>
        <button type="button" class="ghost" @click="loadUser" :disabled="isIdentityBusy || !apiKeyInput.trim()">Load User</button>
      </div>
      <p class="muted" v-if="apiKey">User: <strong>{{ userDisplayName || "loaded" }}</strong> · key {{ maskApiKey(apiKey) }}</p>
    </section>

    <section class="panel" v-if="apiKey">
      <div class="probe-grid">
        <label>
          Subject
          <select v-model="selectedSubject" :disabled="isBootstrapping || !subjects.length">
            <option v-for="subject in subjects" :key="subject.subject_id" :value="subject.name">
              {{ subject.name }}
            </option>
          </select>
        </label>
        <label>
          Session ID
          <input :value="sessionId || 'none'" type="text" readonly />
        </label>
      </div>
      <div class="button-row">
        <button type="button" @click="bootstrapSession" :disabled="isBootstrapping || !selectedSubject">Bootstrap Session</button>
        <button type="button" class="ghost" @click="refreshRuntimePanels" :disabled="!sessionId">Refresh State + Pipeline</button>
      </div>
    </section>

    <section class="panel" v-if="sessionId">
      <div class="state-panel probe-state">
        <div>
          <span class="header-fact-label">Status</span>
          <strong>{{ currentStatus || "-" }}</strong>
        </div>
        <div>
          <span class="header-fact-label">Domain</span>
          <strong>{{ domainName || "-" }}</strong>
        </div>
        <div>
          <span class="header-fact-label">Mode</span>
          <strong>{{ activeMode || "-" }}</strong>
        </div>
        <div>
          <span class="header-fact-label">Objective</span>
          <strong>{{ objectiveName || "-" }}</strong>
        </div>
      </div>
      <div class="probe-grid">
        <label>
          Age Band
          <select v-model="profile.age_band">
            <option value="child">child</option>
            <option value="teen">teen</option>
            <option value="adult">adult</option>
          </select>
        </label>
        <label>
          Ability
          <select v-model="profile.ability_level">
            <option value="foundational">foundational</option>
            <option value="intermediate">intermediate</option>
            <option value="advanced">advanced</option>
          </select>
        </label>
        <label>
          Writing Fluency
          <select v-model="profile.writing_fluency">
            <option value="emerging">emerging</option>
            <option value="developing">developing</option>
            <option value="proficient">proficient</option>
            <option value="advanced">advanced</option>
          </select>
        </label>
        <label>
          Cognitive Style
          <input v-model="profile.cognitive_style" type="text" maxlength="200" />
        </label>
      </div>
      <div class="button-row">
        <button type="button" class="ghost" @click="saveProfile" :disabled="!sessionId">Save Profile</button>
      </div>
      <p class="muted">Mastery: {{ objectiveMastery.toFixed(2) }} · Retrieval: {{ retrievalIndicator || "-" }}</p>
    </section>

    <section class="probe-columns" v-if="sessionId">
      <section class="panel">
        <div class="panel-head">
          <h2>Tutor Loop</h2>
        </div>
        <div class="probe-chat-log">
          <article
            v-for="(turn, idx) in chatTurns"
            :key="`${turn.role}-${turn.at}-${idx}`"
            :class="['probe-turn', turn.role]"
          >
            <header>
              <strong>{{ turn.role }}</strong>
              <span class="muted">{{ turn.at }}</span>
            </header>
            <p>{{ turn.text }}</p>
          </article>
          <article v-if="liveTutorBuffer" class="probe-turn tutor pending">
            <header><strong>tutor</strong><span class="muted">streaming</span></header>
            <p>{{ liveTutorBuffer }}</p>
          </article>
        </div>
        <label>
          Learner Message
          <textarea
            v-model="messageInput"
            placeholder="Enter a learner message and submit."
            :disabled="isSubmitting"
          />
        </label>
        <div class="button-row">
          <button type="button" @click="submitTurn()" :disabled="isSubmitting || !messageInput.trim()">Submit Turn</button>
          <button type="button" class="ghost" @click="submitTurn('FATIGUE')" :disabled="isSubmitting">Send FATIGUE</button>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>Pipeline Snapshot</h2>
          <button type="button" class="ghost" @click="refreshPipeline" :disabled="isPipelineBusy">Refresh</button>
        </div>
        <div class="probe-kv">
          <div>
            <span class="header-fact-label">Timeline</span>
            <strong>{{ pipeline.timeline_exists ? "present" : "none" }}</strong>
          </div>
          <div>
            <span class="header-fact-label">Current Curriculum Version</span>
            <strong>{{ pipeline.current_curriculum_version ?? "-" }}</strong>
          </div>
          <div>
            <span class="header-fact-label">Events Loaded</span>
            <strong>{{ pipeline.events.length }}</strong>
          </div>
          <div>
            <span class="header-fact-label">Traces Loaded</span>
            <strong>{{ pipeline.traces.length }}</strong>
          </div>
        </div>

        <h3>Latest Decisions</h3>
        <div class="probe-trace-list">
          <details v-for="trace in pipeline.traces.slice(0, 8)" :key="trace.trace_id" class="probe-trace-item">
            <summary>
              <strong>{{ summarizeTrace(trace).selectedNode }}</strong>
              <span class="muted">mode={{ summarizeTrace(trace).mode }}</span>
              <span class="muted">source={{ summarizeTrace(trace).selectionSource }}</span>
            </summary>
            <p class="muted">
              fallback={{ summarizeTrace(trace).fallbackPolicy }}
              · safety_attempts={{ summarizeTrace(trace).safetyAttempts }}
              · content_source={{ summarizeTrace(trace).contentSource }}
            </p>
            <pre>{{ prettyJson(trace.payload) }}</pre>
          </details>
        </div>

        <h3>Latest Events</h3>
        <ul class="probe-events">
          <li v-for="event in pipeline.events.slice(0, 10)" :key="event.event_id">
            #{{ event.sequence_no }} · {{ event.payload.event_type || "-" }} · {{ event.payload.node_id || "-" }}
          </li>
        </ul>
      </section>
    </section>

    <section class="panel" v-if="sessionId">
      <div class="panel-head">
        <h2>Human Turn Feedback</h2>
        <button type="button" class="ghost" @click="exportFeedback" :disabled="!feedbackEntries.length">Export JSON</button>
      </div>
      <div class="probe-grid">
        <label>
          Clarity
          <select v-model="feedbackDraft.clarity">
            <option value="clear">clear</option>
            <option value="mixed">mixed</option>
            <option value="confusing">confusing</option>
          </select>
        </label>
        <label>
          Helpfulness
          <select v-model="feedbackDraft.helpful">
            <option value="helpful">helpful</option>
            <option value="neutral">neutral</option>
            <option value="unhelpful">unhelpful</option>
          </select>
        </label>
        <label>
          Difficulty Fit
          <select v-model="feedbackDraft.difficulty">
            <option value="too_easy">too_easy</option>
            <option value="right">right</option>
            <option value="too_hard">too_hard</option>
          </select>
        </label>
      </div>
      <label>
        Notes
        <textarea v-model="feedbackDraft.note" maxlength="1000" placeholder="What felt off? What worked?" />
      </label>
      <div class="button-row">
        <button type="button" @click="saveFeedback" :disabled="!canSaveFeedback">Save Feedback</button>
      </div>
      <ul class="probe-feedback-list">
        <li v-for="item in feedbackEntries.slice(0, 12)" :key="item.id">
          <strong>{{ item.at }}</strong>
          · clarity={{ item.clarity }}
          · helpful={{ item.helpful }}
          · difficulty={{ item.difficulty }}
          · node={{ item.selected_node || "-" }}
        </li>
      </ul>
    </section>

    <section class="panel" v-if="uiMessage">
      <p :class="['probe-message', uiMessageKind]">{{ uiMessage }}</p>
    </section>
  </main>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import { useTutorApi } from "./composables/useTutorApi";

const FEEDBACK_STORAGE_KEY = "agentic_tutor_probe_feedback_v1";

const api = useTutorApi();

const apiKey = ref("");
const userDisplayName = ref("");
const draftName = ref("Pipeline Tester");
const apiKeyInput = ref("");
const subjects = ref([]);
const selectedSubject = ref("");

const sessionId = ref("");
const domainName = ref("");
const activeMode = ref("");
const objectiveName = ref("");
const objectiveMastery = ref(0);
const retrievalIndicator = ref("");
const currentStatus = ref("READY");

const profile = ref({
  age_band: "adult",
  ability_level: "intermediate",
  writing_fluency: "developing",
  cognitive_style: "mixed",
});

const chatTurns = ref([]);
const liveTutorBuffer = ref("");
const messageInput = ref("");
const isSubmitting = ref(false);
const isBootstrapping = ref(false);
const isIdentityBusy = ref(false);
const isPipelineBusy = ref(false);

const pipeline = ref({
  timeline_exists: false,
  current_curriculum_version: null,
  events: [],
  traces: [],
  latest_response: null,
});

const feedbackDraft = ref({
  clarity: "clear",
  helpful: "helpful",
  difficulty: "right",
  note: "",
});
const feedbackEntries = ref([]);

const uiMessage = ref("");
const uiMessageKind = ref("info");

const canSaveFeedback = computed(() => Boolean(sessionId.value && pipeline.value.traces.length > 0));

function setMessage(message, kind = "info") {
  uiMessage.value = message;
  uiMessageKind.value = kind;
}

function maskApiKey(key) {
  if (!key) return "none";
  if (key.length <= 8) return key;
  return `${key.slice(0, 4)}...${key.slice(-4)}`;
}

function prettyJson(value) {
  try {
    return JSON.stringify(value || {}, null, 2);
  } catch {
    return "{}";
  }
}

function summarizeTrace(trace) {
  const payload = trace?.payload || {};
  const resolution = payload?.resolution || {};
  const extensions = resolution?.extensions || {};
  const navigator = extensions?.navigator || {};
  return {
    selectedNode: resolution?.chosen_node || navigator?.selected_node || payload?.validation?.target_node || "-",
    mode: navigator?.mode || "-",
    selectionSource: navigator?.selection_source || "-",
    fallbackPolicy: navigator?.fallback_policy?.rule_id || "-",
    safetyAttempts: payload?.safety_retry?.attempts ?? 0,
    contentSource: payload?.content_resolution?.source || "-",
  };
}

function latestTurnTexts() {
  const learner = [...chatTurns.value].reverse().find((turn) => turn.role === "learner");
  const tutor = [...chatTurns.value].reverse().find((turn) => turn.role === "tutor");
  return {
    learner: learner?.text || "",
    tutor: tutor?.text || "",
  };
}

function persistFeedback() {
  localStorage.setItem(FEEDBACK_STORAGE_KEY, JSON.stringify(feedbackEntries.value));
}

async function refreshSubjects() {
  if (!apiKey.value) return;
  subjects.value = await api.listSubjects(apiKey.value);
  if (!selectedSubject.value && subjects.value.length) {
    selectedSubject.value = subjects.value[0].name;
  }
}

async function createUser() {
  isIdentityBusy.value = true;
  try {
    const result = await api.register(draftName.value.trim() || "Pipeline Tester");
    apiKey.value = result.api_key;
    apiKeyInput.value = result.api_key;
    userDisplayName.value = result.display_name || "";
    localStorage.setItem(api.storage.keys.apiKey, apiKey.value);
    localStorage.setItem(api.storage.keys.displayName, userDisplayName.value);
    await refreshSubjects();
    setMessage("User created.", "ok");
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  } finally {
    isIdentityBusy.value = false;
  }
}

async function loadUser() {
  const key = apiKeyInput.value.trim();
  if (!key) return;
  isIdentityBusy.value = true;
  try {
    const result = await api.authMe(key);
    apiKey.value = key;
    userDisplayName.value = result.display_name || "";
    localStorage.setItem(api.storage.keys.apiKey, apiKey.value);
    localStorage.setItem(api.storage.keys.displayName, userDisplayName.value);
    await refreshSubjects();
    setMessage("User loaded.", "ok");
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  } finally {
    isIdentityBusy.value = false;
  }
}

async function loadSessionState() {
  if (!apiKey.value || !sessionId.value) return;
  const state = await api.getSessionState(apiKey.value, sessionId.value);
  domainName.value = state.domain_name || "";
  activeMode.value = state.active_mode || "";
  objectiveName.value = state.objective_concept_name || "";
  objectiveMastery.value = Number(state.objective_mastery || 0);
  retrievalIndicator.value = state.retrieval_indicator || "";
  currentStatus.value = state.status || "READY";
}

async function loadProfile() {
  if (!apiKey.value || !sessionId.value) return;
  const payload = await api.getProfile(apiKey.value, sessionId.value);
  if (payload?.profile) {
    profile.value = {
      ...profile.value,
      ...payload.profile,
    };
  }
}

async function saveProfile() {
  if (!apiKey.value || !sessionId.value) return;
  try {
    await api.patchProfile(apiKey.value, sessionId.value, profile.value);
    setMessage("Profile saved.", "ok");
    await loadSessionState();
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  }
}

async function refreshPipeline() {
  if (!apiKey.value || !sessionId.value) return;
  isPipelineBusy.value = true;
  try {
    pipeline.value = await api.getSessionPipeline(apiKey.value, sessionId.value, 25);
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  } finally {
    isPipelineBusy.value = false;
  }
}

async function refreshRuntimePanels() {
  await Promise.all([loadSessionState(), loadProfile(), refreshPipeline()]);
}

async function bootstrapSession() {
  if (!apiKey.value) return;
  isBootstrapping.value = true;
  try {
    const payload = await api.bootstrap(apiKey.value, selectedSubject.value || null);
    sessionId.value = payload.session_id;
    currentStatus.value = "READY";
    if (payload.tutor_message) {
      chatTurns.value.push({
        role: "tutor",
        text: payload.tutor_message,
        at: new Date().toISOString(),
      });
    }
    await refreshRuntimePanels();
    setMessage("Session bootstrapped.", "ok");
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  } finally {
    isBootstrapping.value = false;
  }
}

async function submitTurn(signal = null) {
  if (!apiKey.value || !sessionId.value) return;
  const learnerMessage = signal ? "" : messageInput.value.trim();
  if (!signal && !learnerMessage) return;

  isSubmitting.value = true;
  liveTutorBuffer.value = "";
  if (learnerMessage) {
    chatTurns.value.push({
      role: "learner",
      text: learnerMessage,
      at: new Date().toISOString(),
    });
  }
  currentStatus.value = "EVALUATING";

  try {
    await api.submitStream(
      apiKey.value,
      {
        session_id: sessionId.value,
        message: learnerMessage,
        signal,
      },
      (event) => {
        if (event.eventType === "tutor_chunk") {
          liveTutorBuffer.value += event.data || "";
        } else if (event.eventType === "status_update") {
          currentStatus.value = String(event.data || currentStatus.value);
        } else if (event.eventType === "error") {
          setMessage(String(event.data || "submit error"), "error");
        } else if (event.eventType === "tutor_complete") {
          if (liveTutorBuffer.value.trim()) {
            chatTurns.value.push({
              role: "tutor",
              text: liveTutorBuffer.value.trim(),
              at: new Date().toISOString(),
            });
          }
          liveTutorBuffer.value = "";
        }
      }
    );
  } catch (error) {
    setMessage(String(error?.message || error), "error");
  } finally {
    isSubmitting.value = false;
    messageInput.value = "";
    await refreshRuntimePanels();
  }
}

function saveFeedback() {
  if (!canSaveFeedback.value) return;
  const latestTrace = pipeline.value.traces[0];
  const summary = summarizeTrace(latestTrace);
  const turns = latestTurnTexts();
  const entry = {
    id: crypto.randomUUID(),
    at: new Date().toISOString(),
    session_id: sessionId.value,
    subject: selectedSubject.value,
    clarity: feedbackDraft.value.clarity,
    helpful: feedbackDraft.value.helpful,
    difficulty: feedbackDraft.value.difficulty,
    note: feedbackDraft.value.note.trim(),
    selected_node: summary.selectedNode,
    mode: summary.mode,
    selection_source: summary.selectionSource,
    learner_message: turns.learner,
    tutor_message: turns.tutor,
  };
  feedbackEntries.value.unshift(entry);
  feedbackDraft.value.note = "";
  persistFeedback();
  setMessage("Feedback saved locally.", "ok");
}

function exportFeedback() {
  const blob = new Blob([JSON.stringify(feedbackEntries.value, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `pipeline_feedback_${new Date().toISOString().slice(0, 10)}.json`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

onMounted(async () => {
  try {
    const raw = localStorage.getItem(FEEDBACK_STORAGE_KEY);
    feedbackEntries.value = raw ? JSON.parse(raw) : [];
  } catch {
    feedbackEntries.value = [];
  }
  const storedApiKey = localStorage.getItem(api.storage.keys.apiKey) || "";
  const storedName = localStorage.getItem(api.storage.keys.displayName) || "";
  if (storedApiKey) {
    apiKeyInput.value = storedApiKey;
    draftName.value = storedName || draftName.value;
    await loadUser();
  }
});
</script>
