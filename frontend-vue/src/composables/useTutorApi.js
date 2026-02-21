const STORAGE_API_KEY = "agentic_tutor_api_key";
const STORAGE_USER_ID = "agentic_tutor_user_id";
const STORAGE_DISPLAY_NAME = "agentic_tutor_display_name";
const STORAGE_SUBJECT = "agentic_tutor_subject";

function readJson(response) {
  return response.json().catch(() => ({}));
}

async function expectOk(response, fallbackMessage) {
  if (response.ok) return;
  const payload = await readJson(response);
  const detail = typeof payload.detail === "string" ? payload.detail : fallbackMessage;
  throw new Error(`${detail} (HTTP ${response.status})`);
}

function authHeaders(apiKey, extra = {}) {
  const headers = { ...extra };
  if (apiKey) headers["x-api-key"] = apiKey;
  return headers;
}

export function useTutorApi() {
  async function register(displayName) {
    const response = await fetch("/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName || "Browser Learner" })
    });
    await expectOk(response, "Could not register learner.");
    return response.json();
  }

  async function authMe(apiKey) {
    const response = await fetch("/auth/me", { headers: authHeaders(apiKey) });
    await expectOk(response, "Could not resolve learner for API key.");
    return response.json();
  }

  async function listUsers() {
    const response = await fetch("/auth/users");
    await expectOk(response, "Could not load users from this instance.");
    const payload = await response.json();
    return Array.isArray(payload.users) ? payload.users : [];
  }

  async function listBuilderSessions(apiKey) {
    const response = await fetch("/builder/sessions", { headers: authHeaders(apiKey) });
    await expectOk(response, "Could not load content builder sessions.");
    const payload = await response.json();
    return Array.isArray(payload.sessions) ? payload.sessions : [];
  }

  async function createBuilderSession(apiKey, subject) {
    const response = await fetch("/builder/sessions", {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify({ subject: subject || null }),
    });
    await expectOk(response, "Could not create content builder session.");
    return response.json();
  }

  async function getBuilderSession(apiKey, sessionId) {
    const response = await fetch(`/builder/sessions/${encodeURIComponent(sessionId)}`, {
      headers: authHeaders(apiKey),
    });
    await expectOk(response, "Could not load content builder session.");
    return response.json();
  }

  async function deleteBuilderSession(apiKey, sessionId) {
    const response = await fetch(`/builder/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      headers: authHeaders(apiKey),
    });
    await expectOk(response, "Could not delete content builder session.");
    return response.json();
  }

  async function postBuilderMessage(apiKey, sessionId, message) {
    const response = await fetch(`/builder/sessions/${encodeURIComponent(sessionId)}/message`, {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify({ message }),
    });
    await expectOk(response, "Could not send builder message.");
    return response.json();
  }

  async function postBuilderDecision(apiKey, sessionId, decision, notes = null) {
    const response = await fetch(`/builder/sessions/${encodeURIComponent(sessionId)}/decision`, {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify({ decision, notes }),
    });
    await expectOk(response, "Could not apply builder decision.");
    return response.json();
  }

  async function listSubjects(apiKey) {
    const response = await fetch("/subjects", { headers: authHeaders(apiKey) });
    await expectOk(response, "Could not load subjects.");
    const payload = await response.json();
    return Array.isArray(payload.subjects) ? payload.subjects : [];
  }

  async function createSubject(apiKey, payload) {
    const response = await fetch("/subjects", {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    await expectOk(response, "Could not create subject.");
    return response.json();
  }

  async function deleteSubject(apiKey, subjectId) {
    const response = await fetch(`/subjects/${encodeURIComponent(subjectId)}`, {
      method: "DELETE",
      headers: authHeaders(apiKey)
    });
    await expectOk(response, "Could not delete subject.");
    return response.json();
  }

  async function updateSubjectContext(apiKey, subjectId, payload) {
    const response = await fetch(`/subjects/${encodeURIComponent(subjectId)}/context`, {
      method: "PATCH",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });
    await expectOk(response, "Could not save subject context.");
    return response.json();
  }

  async function bootstrap(apiKey, subject) {
    const response = await fetch("/session/bootstrap", {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify({ subject: subject || null })
    });
    await expectOk(response, "Could not bootstrap session.");
    return response.json();
  }

  async function getProfile(apiKey, sessionId) {
    const response = await fetch(`/profile?session_id=${encodeURIComponent(sessionId)}`, {
      headers: authHeaders(apiKey)
    });
    await expectOk(response, "Could not load learner profile.");
    return response.json();
  }

  async function patchProfile(apiKey, sessionId, profile) {
    const response = await fetch(`/profile?session_id=${encodeURIComponent(sessionId)}`, {
      method: "PATCH",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify(profile)
    });
    await expectOk(response, "Could not save learner profile.");
    return response.json();
  }

  async function getSessionState(apiKey, sessionId) {
    const response = await fetch(`/session/${encodeURIComponent(sessionId)}/state`, {
      headers: authHeaders(apiKey)
    });
    await expectOk(response, "Could not load session state.");
    return response.json();
  }

  async function getSessionPipeline(apiKey, sessionId, limit = 20) {
    const response = await fetch(
      `/session/${encodeURIComponent(sessionId)}/pipeline?limit=${encodeURIComponent(String(limit))}`,
      { headers: authHeaders(apiKey) }
    );
    await expectOk(response, "Could not load session pipeline snapshot.");
    return response.json();
  }

  function parseSseBlock(block) {
    const lines = block.split("\n");
    let eventType = "message";
    let data = "";

    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventType = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        let piece = line.slice(5);
        if (piece.startsWith(" ")) {
          piece = piece.slice(1);
        }
        if (data) data += "\n";
        data += piece;
      }
    }
    return { eventType, data };
  }

  async function submitStream(apiKey, payload, onEvent) {
    const response = await fetch("/submit", {
      method: "POST",
      headers: authHeaders(apiKey, { "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    });

    if (!response.ok || !response.body) {
      await expectOk(response, "Submit failed.");
      return;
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
        const event = parseSseBlock(block);
        if (typeof onEvent === "function") {
          onEvent(event);
        }
      }
    }
  }

  function openStatusEvents(apiKey, sessionId, handlers = {}) {
    const source = new EventSource(
      `/events?session_id=${encodeURIComponent(sessionId)}&api_key=${encodeURIComponent(apiKey || "")}`
    );

    source.addEventListener("status_update", (event) => {
      if (typeof handlers.onStatusUpdate === "function") {
        handlers.onStatusUpdate(String(event.data || ""));
      }
    });

    source.onerror = () => {
      if (typeof handlers.onError === "function") {
        handlers.onError();
      }
    };

    return source;
  }

  return {
    register,
    authMe,
    listUsers,
    listBuilderSessions,
    createBuilderSession,
    getBuilderSession,
    deleteBuilderSession,
    postBuilderMessage,
    postBuilderDecision,
    listSubjects,
    createSubject,
    deleteSubject,
    updateSubjectContext,
    bootstrap,
    getProfile,
    patchProfile,
    getSessionState,
    getSessionPipeline,
    submitStream,
    openStatusEvents,
    storage: {
      keys: {
        apiKey: STORAGE_API_KEY,
        userId: STORAGE_USER_ID,
        displayName: STORAGE_DISPLAY_NAME,
        subject: STORAGE_SUBJECT
      }
    }
  };
}
