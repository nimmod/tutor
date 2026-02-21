<template>
  <section class="panel">
    <div class="panel-head">
      <h2>User Management</h2>
      <p class="muted">Current learner: <strong>{{ userDisplayName || "Not signed in" }}</strong></p>
      <p class="muted">API key: <code>{{ apiKeyMask }}</code></p>
    </div>

    <div class="field-grid">
      <p class="muted full-row">
        <code>Create New User</code> makes a new learner and a new API key.
        <code>Load Existing User</code> signs into an existing learner only.
      </p>

      <h3 class="full-row">Create New User</h3>
      <label>
        New Learner Name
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
        <button type="button" :disabled="busy" @click="$emit('create-user')">Create New User</button>
      </div>

      <h3 class="full-row">Load Existing User</h3>
      <label>
        Existing Users (This Instance)
        <select
          :value="selectedKnownUserId"
          :disabled="busy || !knownUsers.length"
          @change="$emit('update:selectedKnownUserId', $event.target.value)"
        >
          <option value="" disabled>{{ knownUsers.length ? "Choose a user" : "No users found in this instance" }}</option>
          <option v-for="user in knownUsers" :key="user.user_id" :value="user.user_id">
            {{ user.display_name }} ({{ maskKnownApiKey(user.api_key) }})
          </option>
        </select>
      </label>

      <div class="button-row">
        <button type="button" :disabled="busy || !selectedKnownUserId" @click="$emit('load-known-user')">
          Load Selected User
        </button>
        <button type="button" class="danger" :disabled="busy" @click="$emit('reset-user')">Reset User</button>
      </div>

      <label>
        Or Load By API Key
        <input
          :value="apiKeyInput"
          type="password"
          placeholder="Paste API key"
          :disabled="busy"
          @input="$emit('update:apiKeyInput', $event.target.value)"
        />
      </label>

      <button type="button" :disabled="busy" @click="$emit('load-user')">Load By API Key</button>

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
  selectedKnownUserId: { type: String, default: "" },
  knownUsers: { type: Array, default: () => [] },
  selectedSubject: { type: String, default: "" },
  subjects: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false }
});

defineEmits([
  "update:draftName",
  "update:apiKeyInput",
  "update:selectedKnownUserId",
  "create-user",
  "load-user",
  "load-known-user",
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

function maskKnownApiKey(value) {
  if (!value) return "-";
  if (value.length <= 10) return value;
  return `${value.slice(0, 6)}...${value.slice(-4)}`;
}
</script>
