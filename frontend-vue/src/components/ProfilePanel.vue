<template>
  <section class="panel">
    <div class="panel-head">
      <h2>Learner Profile</h2>
      <p class="muted">Adjust demand calibration and writing constraints.</p>
    </div>

    <div class="field-grid">
      <label>
        Age Band
        <select :value="profile.age_band" @change="update('age_band', $event.target.value)">
          <option value="child">Child</option>
          <option value="teen">Teen</option>
          <option value="adult">Adult</option>
        </select>
      </label>

      <label>
        Ability Level
        <select :value="profile.ability_level" @change="update('ability_level', $event.target.value)">
          <option value="foundational">Foundational</option>
          <option value="intermediate">Intermediate</option>
          <option value="advanced">Advanced</option>
        </select>
      </label>

      <label>
        Writing Fluency
        <select :value="profile.writing_fluency" @change="update('writing_fluency', $event.target.value)">
          <option value="emerging">Emerging</option>
          <option value="developing">Developing</option>
          <option value="proficient">Proficient</option>
          <option value="advanced">Advanced</option>
        </select>
      </label>

      <label class="full-row">
        Cognitive Style Brief
        <textarea
          :value="profile.cognitive_style"
          maxlength="4000"
          placeholder="Teach me through constrained making: map -> micro-steps -> verified output -> iteration."
          @input="update('cognitive_style', $event.target.value)"
        />
      </label>

      <button type="button" @click="$emit('save-profile')">Save Profile</button>
    </div>
  </section>
</template>

<script setup>
const props = defineProps({
  profile: {
    type: Object,
    required: true
  }
});

const emit = defineEmits(["update:profile", "save-profile"]);

function update(key, value) {
  emit("update:profile", { ...props.profile, [key]: value });
}
</script>
