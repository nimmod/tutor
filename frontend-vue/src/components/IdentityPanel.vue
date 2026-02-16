<template>
  <section class="panel">
    <div class="panel-head">
      <h2>Learner Identity</h2>
      <p class="muted">Current learner: <strong>{{ userDisplayName || "Not signed in" }}</strong></p>
      <p class="muted">API key: <code>{{ apiKeyMask }}</code></p>
    </div>

    <div class="field-grid">
      <label>
        New User Name
        <input
          :value="draftName"
          type="text"
          maxlength="120"
          placeholder="Browser Learner"
          :disabled="busy"
          @input="$emit('update:draftName', $event.target.value)"
        />
      </label>

      <div class="button-row">
        <button type="button" :disabled="busy" @click="$emit('create-user')">Create User</button>
        <button type="button" class="danger" :disabled="busy" @click="$emit('reset-user')">Reset User</button>
      </div>

      <label>
        Load Existing API Key
        <input
          :value="apiKeyInput"
          type="password"
          placeholder="Paste API key"
          :disabled="busy"
          @input="$emit('update:apiKeyInput', $event.target.value)"
        />
      </label>

      <button type="button" :disabled="busy" @click="$emit('load-user')">Load User</button>

      <label>
        Subject
        <select :value="selectedSubject" :disabled="busy" @change="$emit('select-subject', $event.target.value)">
          <option v-for="subject in subjects" :key="subject.subject_id" :value="subject.name" :disabled="!subject.is_unlocked">
            {{ subjectLabel(subject) }}
          </option>
        </select>
      </label>

      <button type="button" :disabled="busy" @click="$emit('bootstrap-subject')">Start Session For Subject</button>
    </div>
  </section>
</template>

<script setup>
defineProps({
  userDisplayName: { type: String, default: "" },
  apiKeyMask: { type: String, default: "-" },
  draftName: { type: String, default: "" },
  apiKeyInput: { type: String, default: "" },
  selectedSubject: { type: String, default: "" },
  subjects: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false }
});

defineEmits([
  "update:draftName",
  "update:apiKeyInput",
  "create-user",
  "load-user",
  "reset-user",
  "select-subject",
  "bootstrap-subject"
]);

function subjectLabel(subject) {
  if (!subject) return "";
  if (!subject.is_unlocked) return `${subject.name} (locked)`;
  if (subject.is_completed) return `${subject.name} (completed)`;
  return subject.name;
}
</script>
