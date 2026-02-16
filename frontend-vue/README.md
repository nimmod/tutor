# Vue Frontend

This workspace is a Vue 3 + Vite frontend for the tutor API.

## Current scope

- Identity workflow: create user, load user from API key, reset user.
- Subject workflow: list subjects and start a session for selected subject.
- Subject management: add subject, delete user-defined subject trees, edit/save subject context.
- Session state workflow: show mode, action, objective, mastery, retrieval indicator.
- Tutor loop: stream `/submit` tutor output, send learner messages, send fatigue signal.
- Profile workflow: load/save `age_band`, `ability_level`, `writing_fluency`, `cognitive_style`.
- Status workflow: subscribe to `/events` for `status_update` and refresh state.

## Run

1. Start backend API on `http://127.0.0.1:8000`.
2. Install dependencies:
   - `npm install`
3. Start dev server:
   - `npm run dev`
4. Open `http://127.0.0.1:5173`.

The Vite dev server proxies tutor API routes to `http://127.0.0.1:8000` by default.
Use a different backend with:

- `BACKEND_URL='http://127.0.0.1:8000' npm run dev`
