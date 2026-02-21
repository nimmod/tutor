from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = None
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as response:
        status = response.getcode()
        body = response.read().decode("utf-8")
        return status, json.loads(body)


def http_text(
    method: str,
    url: str,
    payload: dict,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    request_headers = {"Content-Type": "application/json"}
    request_headers.update(headers or {})
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=request_headers,
        method=method,
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        return response.getcode(), response.read().decode("utf-8")


def require(cond: bool, message: str) -> None:
    if not cond:
        raise RuntimeError(message)


def wait_ready(base: str, session_id: str, auth_headers: dict[str, str], timeout_s: float = 5.0) -> dict:
    start = time.time()
    last_state = {}
    while (time.time() - start) < timeout_s:
        status, state = http_json(
            "GET",
            f"{base}/session/{session_id}/state",
            headers=auth_headers,
        )
        require(status == 200, "state fetch failed while waiting for READY")
        last_state = state
        if state["status"] == "READY":
            return state
        time.sleep(0.05)
    raise RuntimeError(f"session did not return to READY within {timeout_s}s, last={last_state}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Agentic Tutor E2E smoke test")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    llm_provider = os.getenv("LLM_PROVIDER", "stub").strip().lower()

    status, registration = http_json(
        "POST",
        f"{base}/auth/register",
        payload={"display_name": "Smoke User"},
    )
    require(status == 200, "user registration failed")
    auth_headers = {"x-api-key": registration["api_key"]}

    status, bootstrap = http_json(
        "POST",
        f"{base}/session/bootstrap",
        headers=auth_headers,
    )
    require(status == 200, "bootstrap failed")
    session_id = bootstrap["session_id"]
    require(bool((bootstrap.get("tutor_message") or "").strip()), "bootstrap tutor message missing")
    if llm_provider == "stub":
        require(
            "Expected response shape:" in (bootstrap.get("tutor_message") or ""),
            "bootstrap tutor message missing expected response shape",
        )

    status, state = http_json(
        "GET",
        f"{base}/session/{session_id}/state",
        headers=auth_headers,
    )
    require(status == 200, "state fetch failed")
    require(state["status"] in {"READY", "DIAGNOSTIC"}, "session not ready")
    writing_target = state.get("writing_target") or {}
    require(bool(writing_target), "state missing writing_target")
    require(str(writing_target.get("demand_level", "")).startswith("L"), "invalid writing target demand level")
    base_mastery = float(state["objective_mastery"])
    base_version = int(state["version"])

    status, profile_patch = http_json(
        "PATCH",
        f"{base}/profile?session_id={session_id}",
        payload={
            "age_band": "adult",
            "ability_level": "advanced",
            "writing_fluency": "advanced",
            "cognitive_style": "analytic",
        },
        headers=auth_headers,
    )
    require(status == 200, "profile patch failed")
    require(profile_patch["profile"]["ability_level"] == "advanced", "profile patch did not apply")

    status, state_after_profile = http_json(
        "GET",
        f"{base}/session/{session_id}/state",
        headers=auth_headers,
    )
    require(status == 200, "state fetch after profile patch failed")
    prof_target = state_after_profile.get("writing_target") or {}
    require(bool(prof_target), "state after profile patch missing writing_target")

    status, stream_body = http_text(
        "POST",
        f"{base}/submit",
        {"session_id": session_id, "message": "Explain inference with one concrete example."},
        headers=auth_headers,
    )
    require(status == 200, "submit failed")
    require("event: tutor_chunk" in stream_body, "missing tutor_chunk")
    require("event: tutor_complete" in stream_body, "missing tutor_complete")
    require("event: status_update" in stream_body, "missing status_update")
    require("data: EVALUATING" in stream_body, "missing EVALUATING transition")
    if llm_provider == "stub":
        has_structure_marker = (
            ("Expected response shape" in stream_body)
            or ("Teach:" in stream_body)
            or ("Work:" in stream_body)
        )
        require(has_structure_marker, "missing structured tutor guidance in stub output")

    post_state = wait_ready(base, session_id, auth_headers)
    require(int(post_state["version"]) > base_version, "state version did not increment")

    mastery_after_learning = float(post_state["objective_mastery"])
    version_after_learning = int(post_state["version"])

    status, fatigue_stream = http_text(
        "POST",
        f"{base}/submit",
        {"session_id": session_id, "message": "", "signal": "FATIGUE"},
        headers=auth_headers,
    )
    require(status == 200, "fatigue submit failed")
    require("event: status_update" in fatigue_stream, "fatigue missing status_update")
    require("data: EVALUATING" in fatigue_stream, "fatigue missing EVALUATING transition")

    fatigue_state = wait_ready(base, session_id, auth_headers)
    require(
        float(fatigue_state["objective_mastery"]) == mastery_after_learning,
        "fatigue path changed objective mastery",
    )
    require(
        int(fatigue_state["version"]) > version_after_learning,
        "fatigue path did not complete background turn",
    )
    status, post_fatigue_state = http_json(
        "GET",
        f"{base}/session/{session_id}/state",
        headers=auth_headers,
    )
    require(status == 200, "state fetch after fatigue failed")
    post_fatigue_target = post_fatigue_state.get("writing_target") or {}
    require(bool(post_fatigue_target), "missing writing_target after fatigue")
    if llm_provider == "stub":
        require(
            post_fatigue_target.get("demand_level") == "L1",
            "expected fatigue adaptation to downshift writing target to L1",
        )

    print("Smoke test passed:")
    print(f"  session_id={session_id}")
    print(f"  active_mode={post_state['active_mode']}")
    print(f"  objective_mastery_start={base_mastery}")
    print(f"  objective_mastery_after_learning={mastery_after_learning}")
    print(f"  objective_mastery_after_fatigue={fatigue_state['objective_mastery']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        print(f"HTTP error: {exc.code} {exc.reason}")
        raise
