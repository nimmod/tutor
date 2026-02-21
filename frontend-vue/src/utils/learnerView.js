const SECTION_LABELS = [
  "Mode",
  "Objective",
  "Context",
  "Learning path",
  "Current step",
  "Expected response shape",
  "Feedback",
  "You wrote",
  "Teach",
  "Check",
  "Work",
  "Done when",
  "Next"
];

export function isLowLoadProfile(profile) {
  const ageBand = String(profile?.age_band || "").trim().toLowerCase();
  const ability = String(profile?.ability_level || "").trim().toLowerCase();
  const fluency = String(profile?.writing_fluency || "").trim().toLowerCase();
  if (ageBand !== "teen") return false;
  return ability === "foundational" || fluency === "emerging";
}

export function parseTutorSections(rawValue) {
  const raw = typeof rawValue === "string" ? rawValue.replace(/\r\n/g, "\n").trim() : "";
  if (!raw) {
    return { structured: false, sections: {}, doneWhen: [], learningPath: [] };
  }

  const labelPattern = new RegExp(`(${SECTION_LABELS.map(escapeRegExp).join("|")}):`, "gi");
  const matches = Array.from(raw.matchAll(labelPattern));
  if (!matches.length) {
    return { structured: false, sections: {}, doneWhen: [], learningPath: [] };
  }

  const sections = {};
  for (let idx = 0; idx < matches.length; idx += 1) {
    const current = matches[idx];
    const next = matches[idx + 1];
    const rawLabel = (current[1] || "").trim();
    const canonicalLabel =
      SECTION_LABELS.find((item) => item.toLowerCase() === rawLabel.toLowerCase()) || rawLabel;
    const valueStart = current.index + current[0].length;
    const valueEnd = next ? next.index : raw.length;
    const value = raw.slice(valueStart, valueEnd).trim();
    if (value) {
      sections[canonicalLabel] = value;
    }
  }

  return {
    structured: true,
    sections,
    doneWhen: parseDoneWhen(sections["Done when"] || ""),
    learningPath: parseOrderedList(sections["Learning path"] || "")
  };
}

export function trimToBudget(text, maxWords) {
  const normalized = String(text || "").replace(/\s+/g, " ").trim();
  if (!normalized) return "";

  const firstSentence = splitFirstSentence(normalized);
  const candidate = firstSentence || normalized;
  const words = candidate.split(" ").filter(Boolean);
  if (words.length <= maxWords) return candidate;
  return `${words.slice(0, maxWords).join(" ")}...`;
}

export function buildStarterTemplate({ action, writingTarget }) {
  const normalizedAction = String(action || "").trim().toUpperCase();
  if (normalizedAction === "ASK_CONTRAST") {
    return "___ and ___ are different because ___.";
  }
  if (normalizedAction === "ASK_APPLICATION") {
    return "In ___, I would ___ because ___.";
  }
  if (normalizedAction === "RETRIEVAL_CHECK") {
    return "Key point: ___ because ___.";
  }
  if (normalizedAction === "ASK_DEFINITION") {
    return "___ means ___ because ___.";
  }

  const targetLength = String(writingTarget?.target_length || "").toLowerCase();
  if (targetLength.includes("1 sentence")) {
    return "I think ___ because ___.";
  }
  if (targetLength.includes("2-3")) {
    return "I think ___ because ___. For example, ___.";
  }
  return "My main idea is ___ because ___.";
}

function parseDoneWhen(value) {
  const text = String(value || "").trim();
  if (!text) return [];

  const newlineParts = text
    .split("\n")
    .map((line) => line.trim().replace(/^-+\s*/, ""))
    .filter(Boolean);
  if (newlineParts.length > 1) return newlineParts;

  const inlineParts = text
    .replace(/\n/g, " ")
    .split(/\s+-\s+/)
    .map((part) => part.trim().replace(/^-+\s*/, ""))
    .filter(Boolean);
  if (inlineParts.length > 1) return inlineParts;

  return [text.replace(/^-+\s*/, "")];
}

function parseOrderedList(value) {
  const text = String(value || "").trim();
  if (!text) return [];

  const lines = text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  if (!lines.length) return [];

  const parsed = lines
    .map((line) => line.replace(/^\d+[.)]\s*/, "").replace(/^-\s*/, "").trim())
    .filter(Boolean);
  if (parsed.length > 1) return parsed;

  return text
    .split(/\s+\d+[.)]\s+/)
    .map((part) => part.trim().replace(/^\d+[.)]\s*/, ""))
    .filter(Boolean);
}

function splitFirstSentence(text) {
  const match = text.match(/^(.+?[.!?])(?:\s|$)/);
  return match ? match[1].trim() : text;
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
