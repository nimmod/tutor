<template>
  <main class="app-shell">
    <header :class="['panel', 'header-panel', { 'header-focus': isFocusMode && !showAdvancedTutorUi }]">
      <div>
        <h1>{{ isFocusMode && !showAdvancedTutorUi ? "Tutor Focus" : "Agentic Tutor (Vue)" }}</h1>
        <p class="muted" v-if="showAdvancedTutorUi">Session: <strong>{{ sessionId || "none" }}</strong></p>
        <div class="header-facts" v-if="showAdvancedTutorUi">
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
      <div v-if="showAdvancedTutorUi" :class="['status-pill', statusClass]">{{ currentStatus }}</div>
    </header>

    <nav class="panel tab-strip" aria-label="App sections" v-if="showAdvancedTutorUi">
      <button type="button" :class="{ active: activeTab === 'learn' }" @click="activeTab = 'learn'">Tutor</button>
      <button type="button" :class="{ active: activeTab === 'user' }" @click="activeTab = 'user'">User</button>
      <button type="button" :class="{ active: activeTab === 'subjects' }" @click="activeTab = 'subjects'">Subjects</button>
      <button type="button" :class="{ active: activeTab === 'builder' }" @click="openBuilderTab">Builder</button>
      <button
        v-if="isFocusMode"
        type="button"
        class="ghost controls-toggle"
        @click="toggleTutorControls"
      >
        Hide Controls
      </button>
    </nav>
    <nav class="panel tab-strip focus-tab-strip" aria-label="App sections" v-else>
      <button type="button" class="active">Tutor</button>
      <button type="button" class="ghost controls-toggle" @click="toggleTutorControls">Tutor Controls</button>
    </nav>

    <template v-if="activeTab === 'user'">
      <IdentityPanel
        :user-display-name="userDisplayName"
        :api-key-mask="maskApiKey(apiKey)"
        :draft-name="draftName"
        :api-key-input="apiKeyInput"
        :selected-known-user-id="selectedKnownUserId"
        :known-users="knownUsers"
        :subjects="subjects"
        :selected-subject="selectedSubject"
        :busy="isIdentityBusy"
        @update:draft-name="draftName = $event"
        @update:api-key-input="apiKeyInput = $event"
        @update:selected-known-user-id="selectedKnownUserId = $event"
        @create-user="createUser"
        @load-user="loadUserFromApiKey"
        @load-known-user="loadKnownUser"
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
              @change="setSelectedSubjectLocal($event.target.value)"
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
    <template v-else-if="activeTab === 'builder'">
      <section class="panel" v-if="apiKey">
        <div class="panel-head">
          <h2>Content Builder</h2>
          <p class="muted">
            Build a subject plan through explicit stages. Current status:
            <strong>{{ builderStatus }}</strong>
          </p>
        </div>
        <div class="field-grid">
          <label>
            Subject
            <input
              v-model="builderSubject"
              type="text"
              maxlength="120"
              :placeholder="selectedSubject || 'General Reasoning'"
              :disabled="isBuilderBusy"
            />
          </label>
          <div class="button-row">
            <button type="button" :disabled="isBuilderBusy" @click="startBuilderSession">Start New Builder Session</button>
            <button type="button" class="ghost" :disabled="isBuilderBusy" @click="loadLatestBuilderSession">
              Load Latest Session
            </button>
            <button type="button" class="danger" :disabled="isBuilderBusy || !builderSessionId" @click="deleteCurrentBuilderSession">
              Delete Current Session
            </button>
          </div>
        </div>
      </section>

      <section class="panel" v-if="builderSessionId">
        <div class="builder-stage-head">
          <h2>Step {{ builderCurrentStepNumber }} of {{ builderStages.length }}</h2>
          <strong>{{ builderCurrentStage?.title || "Workflow" }}</strong>
        </div>
        <p class="muted">{{ builderCurrentStage?.description || "No stage selected." }}</p>
        <ol class="builder-stage-rail">
          <li
            v-for="(stage, index) in builderStages"
            :key="stage.key"
            :class="{
              current: index === builderCurrentStageIndex,
              done: index < builderCurrentStageIndex
            }"
          >
            <span>{{ index + 1 }}.</span> {{ stage.title }}
          </li>
        </ol>
      </section>

      <section class="panel builder-context" v-if="builderSessionId">
        <h2>Context In Use</h2>
        <p class="muted">
          Profile:
          <strong>
            {{ builderProfile.age_band }} / {{ builderProfile.ability_level }} /
            {{ builderProfile.writing_fluency }} / {{ builderProfile.cognitive_style }}
          </strong>
        </p>
        <p class="muted" v-if="builderSubjectContext">Subject context: {{ builderSubjectContext }}</p>
      </section>

      <section class="panel" v-if="builderSessionId">
        <h2>Builder Chat</h2>
        <div class="builder-chat-log">
          <article v-for="item in builderMessages" :key="item.id" :class="['builder-msg', item.role]">
            <header>
              <strong>{{ item.role }}</strong>
              <span class="muted">{{ item.stage_key }}</span>
            </header>
            <p>{{ item.content }}</p>
          </article>
        </div>
        <label>
          Message
          <textarea
            v-model="builderInput"
            placeholder="Describe what should change in this stage..."
            :disabled="isBuilderBusy || builderStatus === 'COMPLETE'"
          />
        </label>
        <div class="button-row">
          <button type="button" :disabled="isBuilderBusy || builderStatus === 'COMPLETE'" @click="sendBuilderMessage">
            Send To Builder Agent
          </button>
          <button type="button" class="ghost" :disabled="isBuilderBusy || !canApproveBuilderStep" @click="decideBuilder('APPROVE')">
            Approve Step
          </button>
          <button type="button" class="ghost" :disabled="isBuilderBusy || builderStatus === 'COMPLETE'" @click="decideBuilder('REVISE')">
            Request Revision
          </button>
        </div>
      </section>

      <section class="panel" v-if="builderSessionId">
        <h2>Artifact Review</h2>
        <p class="muted" v-if="artifactForReview && !latestBuilderArtifact">
          No draft exists yet for this step. Showing latest draft from
          <strong>{{ artifactForReview.stage_key }}</strong>.
        </p>
        <p class="muted" v-if="artifactForReview">
          {{ artifactForReview.summary }} ({{ artifactForReview.stage_key }} v{{ artifactForReview.version }})
        </p>
        <pre class="tutor-message builder-artifact">{{ artifactForReview?.content || "No artifact generated yet." }}</pre>
      </section>

      <section class="panel" v-if="!builderSessionId">
        <h2>Content Builder</h2>
        <p class="muted">Start a builder session to begin the step-by-step planning workflow.</p>
      </section>
    </template>

    <template v-else>
      <section class="panel" v-if="apiKey && showAdvancedTutorUi">
        <h2>Study Subject</h2>
        <div class="field-grid">
          <label>
            Subject
            <select
              :value="selectedSubject"
              :disabled="isIdentityBusy || !subjects.length"
              @change="setSelectedSubjectLocal($event.target.value)"
            >
              <option
                v-for="subject in subjects"
                :key="subject.subject_id"
                :value="subject.name"
                :disabled="!subject.is_unlocked"
              >
                {{ subjectManagementLabel(subject) }}
              </option>
            </select>
          </label>
          <button type="button" :disabled="isIdentityBusy || !selectedSubject" @click="bootstrapSelectedSubject()">
            Start Session For Subject
          </button>
        </div>
      </section>

      <section class="panel progress-panel" v-if="sessionId">
        <div class="progress-head">
          <h2>Learning Progress</h2>
          <strong>{{ masteryPercent }}%</strong>
        </div>
        <div
          class="progress-track"
          role="progressbar"
          aria-label="Objective mastery progress"
          :aria-valuemin="0"
          :aria-valuemax="100"
          :aria-valuenow="masteryPercent"
        >
          <div class="progress-fill" :style="{ width: `${masteryPercent}%` }" />
        </div>
        <p class="progress-stage">{{ progressStage }}</p>
        <p class="progress-meta">{{ progressTurnText }}</p>
        <p v-if="masteryDeltaText" :class="['progress-delta', progressDeltaClass]">{{ masteryDeltaText }}</p>
      </section>

      <section class="panel state-panel" v-if="sessionId && showAdvancedTutorUi">
        <div><span class="muted">Objective mastery</span><strong>{{ fmtPct(objectiveMastery) }}</strong></div>
        <div><span class="muted">Prereqs</span><strong>{{ prereqMasteryText }}</strong></div>
        <div><span class="muted">Retrieval</span><strong>{{ retrievalIndicator || "-" }}</strong></div>
        <div><span class="muted">Version</span><strong>{{ sessionVersion }}</strong></div>
      </section>

      <section class="panel target-panel" v-if="sessionId && showAdvancedTutorUi">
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

      <section class="panel" v-if="!sessionId && showAdvancedTutorUi">
        <h2>Tutor Workspace</h2>
        <p class="muted">Open the User tab to create or load a learner and start a subject session.</p>
      </section>

      <section class="panel">
        <div class="tutor-output-head">
          <h2>Tutor Output</h2>
          <div class="view-toggle" v-if="sessionId && showAdvancedTutorUi">
            <button
              type="button"
              :class="{ active: tutorView === 'learner' }"
              @click="setTutorView('learner')"
            >
              Learner View
            </button>
            <button
              type="button"
              :class="{ active: tutorView === 'full' }"
              @click="setTutorView('full')"
            >
              Full Text
            </button>
          </div>
        </div>

        <template v-if="tutorView === 'learner' && hasStructuredTutor">
          <div class="learner-card">
            <div v-if="visibleLearningPath.length" class="learner-block">
              <h3>Learning Order</h3>
              <ol class="learner-path">
                <li
                  v-for="item in visibleLearningPath"
                  :key="item.index"
                  :class="{ active: item.index + 1 === learnerCurrentStepIndex }"
                >
                  <span>{{ item.text }}</span>
                </li>
              </ol>
              <p v-if="learnerCurrentStep" class="current-step"><strong>Now:</strong> {{ learnerCurrentStep }}</p>
            </div>

            <div v-if="learnerWorkText" class="learner-block">
              <h3>What To Do Now</h3>
              <p>{{ learnerWorkText }}</p>
              <p v-if="starterTemplate" class="starter-template"><strong>Starter:</strong> {{ starterTemplate }}</p>
            </div>

            <div class="button-row" v-if="isLowLoadProfileActive && hasHelpContent">
              <button type="button" class="ghost" @click="showTutorHelp = !showTutorHelp">
                {{ showTutorHelp ? "Hide Help" : "Need Help?" }}
              </button>
            </div>

            <template v-if="!isLowLoadProfileActive || showTutorHelp">
              <div v-if="learnerTeachText" class="learner-block">
                <h3>Why This Helps</h3>
                <p>{{ learnerTeachText }}</p>
              </div>

              <div v-if="learnerCheckText" class="learner-block">
                <h3>Quick Check</h3>
                <p>{{ learnerCheckText }}</p>
              </div>
            </template>

            <div v-if="visibleChecklist.length" class="learner-block">
              <h3>{{ learnerChecklistTitle }}</h3>
              <ul class="learner-checklist">
                <li v-for="item in visibleChecklist" :key="item.index">
                  <label class="check-row">
                    <input
                      type="checkbox"
                      :checked="item.checked"
                      @change="setChecklistItem(item.index, $event.target.checked)"
                    />
                    <span>{{ item.text }}</span>
                  </label>
                </li>
              </ul>
            </div>

            <div class="button-row" v-if="tutorDetails.length && showAdvancedTutorUi">
              <button type="button" class="ghost" @click="showTutorDetails = !showTutorDetails">
                {{ showTutorDetails ? "Hide Details" : "Show Details" }}
              </button>
            </div>

            <div v-if="showTutorDetails && tutorDetails.length && showAdvancedTutorUi" class="tutor-details">
              <div v-for="detail in tutorDetails" :key="detail.label" class="tutor-detail-item">
                <strong>{{ detail.label }}:</strong>
                <span>{{ detail.value }}</span>
              </div>
            </div>
          </div>
        </template>

        <template v-else>
          <pre class="tutor-message">{{ tutorOutput || "Tutor output will stream here." }}</pre>
        </template>
      </section>

      <section class="panel" v-if="sessionId">
        <h2>Your Response</h2>
        <p class="muted" v-if="showAdvancedTutorUi">Last message: <strong>{{ lastUserMessage || "-" }}</strong></p>
        <label>
          Message
          <textarea
            v-model="messageInput"
            placeholder="Write your answer here..."
            :disabled="isSubmitting || !canRespond"
            :class="{ 'compact-input': isFocusMode && !showAdvancedTutorUi }"
          />
        </label>
        <p v-if="isFocusMode && !showAdvancedTutorUi" class="focus-hint">One short sentence is enough.</p>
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
import {
  buildStarterTemplate,
  isLowLoadProfile,
  parseTutorSections
} from "./utils/learnerView";

const STORAGE_LAST_MESSAGE = "agentic_tutor_last_message";
const STORAGE_KNOWN_USERS = "agentic_tutor_known_users";

const api = useTutorApi();

const apiKey = ref("");
const userId = ref("");
const userDisplayName = ref("");
const draftName = ref("Browser Learner");
const apiKeyInput = ref("");
const knownUsers = ref([]);
const selectedKnownUserId = ref("");
const activeTab = ref("learn");
const builderSessionId = ref("");
const builderSubject = ref("");
const builderStages = ref([]);
const builderCurrentStageIndex = ref(0);
const builderStatus = ref("ACTIVE");
const builderMessages = ref([]);
const builderArtifacts = ref([]);
const builderProfile = ref({
  age_band: "adult",
  ability_level: "intermediate",
  writing_fluency: "developing",
  cognitive_style: "mixed"
});
const builderSubjectContext = ref("");
const builderInput = ref("");
const isBuilderBusy = ref(false);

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
const tutorView = ref("full");
const tutorViewTouched = ref(false);
const showTutorControls = ref(false);
const showTutorDetails = ref(false);
const showTutorHelp = ref(false);
const checklistState = ref([]);
const lastMasteryDelta = ref(null);
const progressSessionKey = ref("");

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
const masteryPercent = computed(() => {
  const clamped = Math.max(0, Math.min(1, Number(objectiveMastery.value) || 0));
  return Math.round(clamped * 100);
});
const progressStage = computed(() => {
  if (masteryPercent.value >= 90) return "Almost there. One more strong turn should do it.";
  if (masteryPercent.value >= 70) return "Great momentum. You are in the final stretch.";
  if (masteryPercent.value >= 45) return "Solid progress. Keep building with one clear step at a time.";
  if (masteryPercent.value >= 20) return "Good start. Your understanding is building.";
  return "New objective. You are setting the foundation.";
});
const progressTurnText = computed(() => {
  if (!sessionVersion.value) return "No completed turns yet for this objective.";
  if (sessionVersion.value === 1) return "1 turn completed in this objective.";
  return `${sessionVersion.value} turns completed in this objective.`;
});
const masteryDeltaText = computed(() => {
  if (lastMasteryDelta.value === null) return "";
  const percentDelta = Math.round(lastMasteryDelta.value * 100);
  if (percentDelta > 0) return `+${percentDelta}% since your previous turn`;
  if (percentDelta < 0) return `${percentDelta}% since your previous turn`;
  return "No change from your previous turn";
});
const progressDeltaClass = computed(() => {
  if (lastMasteryDelta.value === null) return "";
  if (lastMasteryDelta.value > 0) return "up";
  if (lastMasteryDelta.value < 0) return "down";
  return "flat";
});

const parsedTutor = computed(() => parseTutorSections(tutorOutput.value));
const hasStructuredTutor = computed(() => parsedTutor.value.structured);
const isLowLoadProfileActive = computed(() => isLowLoadProfile(profile.value));
const isFocusMode = computed(() =>
  Boolean(sessionId.value && activeTab.value === "learn" && isLowLoadProfileActive.value)
);
const showAdvancedTutorUi = computed(() => !isFocusMode.value || showTutorControls.value);
const learnerTeachText = computed(() => parsedTutor.value.sections["Teach"] || "");
const learnerCheckText = computed(() => parsedTutor.value.sections["Check"] || "");
const learnerWorkText = computed(() => parsedTutor.value.sections["Work"] || "");
const learnerDoneWhen = computed(() => parsedTutor.value.doneWhen || []);
const learnerLearningPath = computed(() => parsedTutor.value.learningPath || []);
const learnerCurrentStep = computed(() => parsedTutor.value.sections["Current step"] || "");
const learnerCurrentStepIndex = computed(() => {
  const text = learnerCurrentStep.value;
  const match = String(text || "").match(/Step\s+(\d+)\s*\/\s*3/i);
  if (!match) return 0;
  const parsed = Number(match[1]);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(0, Math.min(3, Math.trunc(parsed)));
});
const visibleLearningPath = computed(() =>
  learnerLearningPath.value.map((text, index) => ({ index, text }))
);
const learnerChecklistTitle = computed(() =>
  isFocusMode.value && !showAdvancedTutorUi.value ? "Goal" : "Done When"
);
const starterTemplate = computed(() =>
  buildStarterTemplate({
    action: tutorAction.value,
    writingTarget: writingTarget.value
  })
);
const hasHelpContent = computed(() => Boolean(learnerTeachText.value || learnerCheckText.value));
const visibleChecklist = computed(() => {
  if (!learnerDoneWhen.value.length) return [];

  return learnerDoneWhen.value.map((text, index) => ({
    index,
    text,
    checked: Boolean(checklistState.value[index])
  }));
});
const tutorDetails = computed(() => {
  const sections = parsedTutor.value.sections;
  const orderedLabels = [
    "Expected response shape",
    "Feedback",
    "Next",
    "Mode",
    "Objective",
    "Context",
    "You wrote"
  ];
  return orderedLabels
    .filter((label) => sections[label])
    .map((label) => ({ label, value: sections[label] }));
});

const isIdentityBusy = computed(
  () => isBootstrapping.value || isIdentityActionBusy.value || isSubjectBusy.value
);
const canRespond = computed(
  () => currentStatus.value === "READY" || currentStatus.value === "DIAGNOSTIC"
);
const builderCurrentStepNumber = computed(() => {
  if (!builderStages.value.length) return 0;
  return Math.max(1, Math.min(builderStages.value.length, builderCurrentStageIndex.value + 1));
});
const builderCurrentStage = computed(() => {
  if (!builderStages.value.length) return null;
  return builderStages.value[Math.max(0, Math.min(builderStages.value.length - 1, builderCurrentStageIndex.value))];
});
const latestBuilderArtifact = computed(() => {
  const currentKey = builderCurrentStage.value?.key;
  if (!currentKey) return null;
  const sameStage = builderArtifacts.value.filter((item) => item.stage_key === currentKey);
  if (!sameStage.length) return null;
  return sameStage[sameStage.length - 1];
});
const artifactForReview = computed(() => {
  if (latestBuilderArtifact.value) return latestBuilderArtifact.value;
  if (!builderArtifacts.value.length) return null;
  return builderArtifacts.value[builderArtifacts.value.length - 1];
});
const canApproveBuilderStep = computed(() => Boolean(latestBuilderArtifact.value) && builderStatus.value !== "COMPLETE");

watch([selectedSubject, subjects], () => {
  syncSubjectContextFromSelected();
});

watch(
  () => [profile.value.age_band, profile.value.ability_level, profile.value.writing_fluency],
  () => {
    if (tutorViewTouched.value) return;
    const learnerDefault = isLowLoadProfile(profile.value);
    tutorView.value = learnerDefault ? "learner" : "full";
  },
  { immediate: true }
);

watch(tutorOutput, () => {
  showTutorDetails.value = false;
  showTutorHelp.value = false;
  checklistState.value = parseTutorSections(tutorOutput.value).doneWhen.map(() => false);
});

watch(isFocusMode, (focused) => {
  if (!focused) return;
  tutorView.value = "learner";
  showTutorControls.value = false;
});

watch(activeTab, (tab) => {
  if (tab !== "learn") {
    showTutorControls.value = false;
  }
});

function setMessage(text, kind = "info") {
  if (isFocusMode.value && !showAdvancedTutorUi.value && kind !== "error") {
    return;
  }
  messageText.value = text;
  messageKind.value = kind;
}

function normalizeOptional(value) {
  const text = typeof value === "string" ? value.trim() : "";
  return text ? text : null;
}

function setTutorView(mode) {
  if (isFocusMode.value && !showAdvancedTutorUi.value && mode === "full") {
    return;
  }
  tutorView.value = mode === "learner" ? "learner" : "full";
  tutorViewTouched.value = true;
}

function toggleTutorControls() {
  showTutorControls.value = !showTutorControls.value;
  if (!showTutorControls.value && isFocusMode.value) {
    activeTab.value = "learn";
    tutorView.value = "learner";
  }
}

function setChecklistItem(index, checked) {
  const next = [...checklistState.value];
  next[index] = Boolean(checked);
  checklistState.value = next;
}

function clearBuilderSessionState() {
  builderSessionId.value = "";
  builderStages.value = [];
  builderCurrentStageIndex.value = 0;
  builderStatus.value = "ACTIVE";
  builderMessages.value = [];
  builderArtifacts.value = [];
  builderSubjectContext.value = "";
  builderInput.value = "";
}

function applyBuilderSession(payload) {
  builderSessionId.value = payload.session_id || "";
  builderSubject.value = payload.subject || builderSubject.value || selectedSubject.value || "General Reasoning";
  builderStages.value = Array.isArray(payload.stages) ? payload.stages : [];
  builderCurrentStageIndex.value = Number(payload.current_stage_index || 0);
  builderStatus.value = String(payload.status || "ACTIVE").toUpperCase();
  builderMessages.value = Array.isArray(payload.messages) ? payload.messages : [];
  builderArtifacts.value = Array.isArray(payload.artifacts) ? payload.artifacts : [];
  builderProfile.value = payload.profile_snapshot || {
    age_band: "adult",
    ability_level: "intermediate",
    writing_fluency: "developing",
    cognitive_style: "mixed"
  };
  builderSubjectContext.value = payload.subject_context || "";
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
  progressSessionKey.value = "";
  lastMasteryDelta.value = null;
  showTutorControls.value = false;
  showTutorHelp.value = false;
  checklistState.value = [];
  messageInput.value = "";
  newSubjectName.value = "";
  newSubjectAsChild.value = true;
  clearBuilderSessionState();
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
  upsertKnownUser({
    user_id: userId.value,
    display_name: userDisplayName.value,
    api_key: apiKey.value
  });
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

function loadKnownUsersFromStorage() {
  const raw = localStorage.getItem(STORAGE_KNOWN_USERS) || "[]";
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      knownUsers.value = [];
      selectedKnownUserId.value = "";
      return;
    }
    knownUsers.value = normalizeKnownUsers(parsed);
    if (!knownUsers.value.some((item) => item.user_id === selectedKnownUserId.value)) {
      selectedKnownUserId.value = knownUsers.value[0]?.user_id || "";
    }
  } catch {
    knownUsers.value = [];
    selectedKnownUserId.value = "";
  }
}

function normalizeKnownUsers(items) {
  const byUser = new Map();
  for (const item of items) {
    const user_id = String(item?.user_id || "").trim();
    const display_name = String(item?.display_name || "").trim();
    const api_key = String(item?.api_key || "").trim();
    const last_used_at = Number(item?.last_used_at || 0);
    if (!user_id || !api_key) continue;
    const existing = byUser.get(user_id);
    const nextEntry = {
      user_id,
      display_name: display_name || "Learner",
      api_key,
      last_used_at: Number.isFinite(last_used_at) ? last_used_at : 0
    };
    if (!existing || nextEntry.last_used_at >= existing.last_used_at) {
      byUser.set(user_id, nextEntry);
    }
  }
  return [...byUser.values()]
    .sort((a, b) => b.last_used_at - a.last_used_at)
    .slice(0, 25);
}

function persistKnownUsers(items) {
  knownUsers.value = normalizeKnownUsers(items);
  localStorage.setItem(STORAGE_KNOWN_USERS, JSON.stringify(knownUsers.value));
  if (!knownUsers.value.some((item) => item.user_id === selectedKnownUserId.value)) {
    selectedKnownUserId.value = knownUsers.value[0]?.user_id || "";
  }
}

function upsertKnownUser(entry) {
  const user_id = String(entry?.user_id || "").trim();
  const display_name = String(entry?.display_name || "").trim() || "Learner";
  const api_key = String(entry?.api_key || "").trim();
  if (!user_id || !api_key) return;
  const now = Date.now();
  const others = knownUsers.value.filter((item) => item.user_id !== user_id);
  persistKnownUsers([{ user_id, display_name, api_key, last_used_at: now }, ...others]);
  selectedKnownUserId.value = user_id;
}

async function refreshKnownUsersFromInstance() {
  try {
    const users = await api.listUsers();
    const normalized = users.map((item) => ({
      user_id: item.user_id,
      display_name: item.display_name,
      api_key: item.api_key,
      last_used_at: Number(new Date(item.created_at || 0).getTime() || 0),
    }));
    persistKnownUsers(normalized);
  } catch {
    // Keep browser-stored fallback list when instance listing is unavailable.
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
  if (progressSessionKey.value !== sessionId.value) {
    progressSessionKey.value = sessionId.value;
    lastMasteryDelta.value = null;
  }
  const previousVersion = sessionVersion.value;
  const previousMastery = objectiveMastery.value;
  const state = await api.getSessionState(apiKey.value, sessionId.value);
  domainName.value = state.domain_name || selectedSubject.value || "";
  activeMode.value = state.active_mode || "";
  tutorAction.value = state.tutor_action || "";
  objectiveName.value = state.objective_concept_name || "";
  const nextMastery = Number(state.objective_mastery || 0);
  const nextVersion = Number(state.version || 0);
  objectiveMastery.value = nextMastery;
  prerequisiteMasteries.value = Array.isArray(state.prerequisite_masteries)
    ? state.prerequisite_masteries
    : [];
  retrievalIndicator.value = state.retrieval_indicator || "";
  sessionVersion.value = nextVersion;
  if (nextVersion > previousVersion && previousVersion >= 0) {
    lastMasteryDelta.value = nextMastery - previousMastery;
  }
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

function setSelectedSubjectLocal(name) {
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

async function loadLatestBuilderSession() {
  if (!apiKey.value) {
    setMessage("Create or load a learner first.", "error");
    return;
  }
  isBuilderBusy.value = true;
  try {
    const sessions = await api.listBuilderSessions(apiKey.value);
    if (!sessions.length) {
      clearBuilderSessionState();
      setMessage("No builder sessions yet. Start a new one.", "info");
      return;
    }
    const latest = await api.getBuilderSession(apiKey.value, sessions[0].session_id);
    applyBuilderSession(latest);
  } catch (error) {
    setMessage(error.message || "Could not load builder session.", "error");
  } finally {
    isBuilderBusy.value = false;
  }
}

async function startBuilderSession() {
  if (!apiKey.value) {
    setMessage("Create or load a learner first.", "error");
    return;
  }
  isBuilderBusy.value = true;
  try {
    const subject = (builderSubject.value || selectedSubject.value || "General Reasoning").trim();
    const payload = await api.createBuilderSession(apiKey.value, subject);
    applyBuilderSession(payload);
    builderInput.value = "";
    activeTab.value = "builder";
    setMessage(`Builder session started for ${subject}.`, "success");
  } catch (error) {
    setMessage(error.message || "Could not start builder session.", "error");
  } finally {
    isBuilderBusy.value = false;
  }
}

async function deleteCurrentBuilderSession() {
  if (!builderSessionId.value) {
    setMessage("No builder session is loaded.", "error");
    return;
  }
  const confirmed = window.confirm("Delete this builder session and all its artifacts/messages?");
  if (!confirmed) return;

  const sessionToDelete = builderSessionId.value;
  isBuilderBusy.value = true;
  try {
    await api.deleteBuilderSession(apiKey.value, sessionToDelete);
    const sessions = await api.listBuilderSessions(apiKey.value);
    if (!sessions.length) {
      clearBuilderSessionState();
      setMessage("Builder session deleted.", "success");
      return;
    }
    const latest = await api.getBuilderSession(apiKey.value, sessions[0].session_id);
    applyBuilderSession(latest);
    setMessage("Builder session deleted. Loaded latest remaining session.", "success");
  } catch (error) {
    setMessage(error.message || "Could not delete builder session.", "error");
  } finally {
    isBuilderBusy.value = false;
  }
}

function openBuilderTab() {
  activeTab.value = "builder";
  if (!builderSubject.value) {
    builderSubject.value = selectedSubject.value || "General Reasoning";
  }
  if (!builderSessionId.value && apiKey.value) {
    loadLatestBuilderSession();
  }
}

async function sendBuilderMessage() {
  if (!builderSessionId.value) {
    setMessage("Start or load a builder session first.", "error");
    return;
  }
  const text = (builderInput.value || "").trim();
  if (!text) {
    setMessage("Write a builder message before sending.", "error");
    return;
  }
  isBuilderBusy.value = true;
  try {
    const payload = await api.postBuilderMessage(apiKey.value, builderSessionId.value, text);
    applyBuilderSession(payload);
    builderInput.value = "";
    setMessage("Builder draft updated.", "success");
  } catch (error) {
    setMessage(error.message || "Could not send builder message.", "error");
  } finally {
    isBuilderBusy.value = false;
  }
}

async function decideBuilder(decision) {
  if (!builderSessionId.value) return;
  const notes = decision === "REVISE" ? ((builderInput.value || "").trim() || null) : null;
  isBuilderBusy.value = true;
  try {
    const payload = await api.postBuilderDecision(apiKey.value, builderSessionId.value, decision, notes);
    applyBuilderSession(payload);
    if (decision === "APPROVE") {
      setMessage("Builder step approved.", "success");
    } else {
      if (notes) {
        builderInput.value = "";
        setMessage("Revision request sent with your notes.", "info");
      } else {
        setMessage("Revision request sent. Provide guidance in chat.", "info");
      }
    }
  } catch (error) {
    setMessage(error.message || "Could not apply builder decision.", "error");
  } finally {
    isBuilderBusy.value = false;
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
    await refreshKnownUsersFromInstance();
    await initializeSubjects();
    await bootstrapSelectedSubject();
    activeTab.value = "learn";
    setMessage(`Created new user ${userDisplayName.value}.`, "success");
  } catch (error) {
    setMessage(error.message || "Could not create user.", "error");
  } finally {
    isIdentityActionBusy.value = false;
  }
}

async function loadUserFromApiKey(overrideApiKey = null) {
  isIdentityActionBusy.value = true;
  const previous = {
    apiKey: apiKey.value,
    userId: userId.value,
    userDisplayName: userDisplayName.value,
    apiKeyInput: apiKeyInput.value,
    draftName: draftName.value
  };
  try {
    const nextKey = (overrideApiKey || apiKeyInput.value || "").trim();
    if (!nextKey) {
      setMessage("Paste an API key first.", "error");
      return;
    }
    const me = await api.authMe(nextKey);
    persistIdentity({ ...me, api_key: nextKey });
    await refreshKnownUsersFromInstance();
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

async function loadKnownUser() {
  const selected = knownUsers.value.find((item) => item.user_id === selectedKnownUserId.value);
  if (!selected) {
    setMessage("Choose a saved user first.", "error");
    return;
  }
  apiKeyInput.value = selected.api_key;
  draftName.value = selected.display_name;
  await loadUserFromApiKey(selected.api_key);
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
  tutorViewTouched.value = false;
  tutorView.value = "full";
  showTutorControls.value = false;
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
    loadKnownUsersFromStorage();
    await refreshKnownUsersFromInstance();

    const storedApiKey = localStorage.getItem(api.storage.keys.apiKey) || "";
    const storedUserName = localStorage.getItem(api.storage.keys.displayName) || "";
    const storedUserId = localStorage.getItem(api.storage.keys.userId) || "";
    if (storedUserId && knownUsers.value.some((item) => item.user_id === storedUserId)) {
      selectedKnownUserId.value = storedUserId;
    }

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
