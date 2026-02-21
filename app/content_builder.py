from __future__ import annotations

from typing import Any

from app.schemas import LearnerProfile

STAGES: list[dict[str, str]] = [
    {
        "key": "intake",
        "title": "Intake",
        "description": "Clarify scope, outcomes, constraints, and success signals.",
    },
    {
        "key": "concept_map",
        "title": "Concept Map",
        "description": "Draft the concept graph and prerequisite order.",
    },
    {
        "key": "learning_sequence",
        "title": "Learning Sequence",
        "description": "Convert concepts into unit-by-unit teaching flow.",
    },
    {
        "key": "assessments",
        "title": "Assessments",
        "description": "Define checks, mastery gates, and rubric expectations.",
    },
    {
        "key": "review_publish",
        "title": "Review & Publish",
        "description": "Finalize v0 plan and publish implementation checklist.",
    },
]


def stage_index(stage_key: str) -> int:
    key = (stage_key or "").strip().lower()
    for index, stage in enumerate(STAGES):
        if stage["key"] == key:
            return index
    return 0


def stage_key_for_index(index: int) -> str:
    if index < 0:
        return STAGES[0]["key"]
    if index >= len(STAGES):
        return STAGES[-1]["key"]
    return STAGES[index]["key"]


def stage_for_key(stage_key: str) -> dict[str, str]:
    key = (stage_key or "").strip().lower()
    for stage in STAGES:
        if stage["key"] == key:
            return stage
    return STAGES[0]


def stage_intro_text(*, stage_key: str, subject: str) -> str:
    stage = stage_for_key(stage_key)
    return (
        f"Step {stage_index(stage_key) + 1}/{len(STAGES)}: {stage['title']}. "
        f"We are now working on {stage['description']} "
        f"for subject '{subject}'."
    )


def initial_system_messages(*, subject: str, profile: LearnerProfile) -> list[dict[str, str]]:
    current = STAGES[0]
    return [
        {
            "role": "system",
            "stage_key": current["key"],
            "content": (
                f"Content Builder started for '{subject}'. "
                f"Learner profile: age={profile.age_band}, ability={profile.ability_level}, "
                f"writing={profile.writing_fluency}, style={profile.cognitive_style}."
            ),
        },
        {
            "role": "system",
            "stage_key": current["key"],
            "content": (
                f"Step 1/{len(STAGES)}: {current['title']}. "
                "Describe scope, outcomes, and constraints for this subject."
            ),
        },
    ]


def build_artifact(
    *,
    stage_key: str,
    subject: str,
    profile: LearnerProfile,
    subject_context: str | None,
    user_message: str,
    latest_artifacts: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    directives = (user_message or "").strip() or "(no additional directives provided)"
    context = (subject_context or "(none)").strip()

    if stage_key == "intake":
        summary = f"Intake brief for {subject}"
        content = (
            f"## Subject Brief v0\n"
            f"Subject: {subject}\n"
            f"Learner fit: {profile.age_band}/{profile.ability_level}/{profile.writing_fluency}\n\n"
            f"### User directives\n- {directives}\n\n"
            "### Draft scope\n"
            "- Define core ideas before edge cases.\n"
            "- Keep examples concrete and age-appropriate.\n"
            "- Exclude advanced material until mastery gates pass.\n\n"
            "### Success criteria\n"
            "- Learner can explain each core concept in plain language.\n"
            "- Learner can apply concepts to one concrete scenario.\n"
            "- Learner can pass short mastery checks per unit.\n\n"
            f"### Existing context from subject record\n{context}\n"
        )
        return summary, content

    if stage_key == "concept_map":
        intake = (latest_artifacts.get("intake") or {}).get("summary", "Intake brief")
        summary = f"Concept graph for {subject}"
        content = (
            f"## Concept Graph v0\n"
            f"Based on: {intake}\n\n"
            "### Candidate concepts (ordered)\n"
            "1. Foundations and vocabulary\n"
            "2. Core mechanism\n"
            "3. Worked examples\n"
            "4. Common misconceptions\n"
            "5. Practical application\n\n"
            "### Prerequisite edges\n"
            "- Foundations and vocabulary -> Core mechanism\n"
            "- Core mechanism -> Worked examples\n"
            "- Worked examples -> Practical application\n"
            "- Common misconceptions -> Practical application\n\n"
            f"### Revision directives\n- {directives}\n"
        )
        return summary, content

    if stage_key == "learning_sequence":
        graph = (latest_artifacts.get("concept_map") or {}).get("summary", "Concept graph")
        summary = f"Learning sequence for {subject}"
        content = (
            f"## Learning Plan v0\n"
            f"Based on: {graph}\n\n"
            "### Unit order\n"
            "1. Unit 1: Foundations and terms\n"
            "2. Unit 2: Mechanisms and distinctions\n"
            "3. Unit 3: Guided practice and examples\n"
            "4. Unit 4: Independent application\n\n"
            "### Per-unit flow\n"
            "- Teach (short explanation)\n"
            "- Check (one question)\n"
            "- Work (one constrained task)\n"
            "- Done when (2 criteria)\n\n"
            f"### Revision directives\n- {directives}\n"
        )
        return summary, content

    if stage_key == "assessments":
        sequence = (latest_artifacts.get("learning_sequence") or {}).get("summary", "Learning sequence")
        summary = f"Assessment pack for {subject}"
        content = (
            f"## Assessment Pack v0\n"
            f"Based on: {sequence}\n\n"
            "### Check types\n"
            "- Retrieval checks: one-sentence recall.\n"
            "- Application checks: one concrete scenario.\n"
            "- Misconception checks: contrast correct vs incorrect claim.\n\n"
            "### Mastery gate rubric\n"
            "- Pass: clear claim + supporting reason + correct concept use.\n"
            "- Partial: mostly correct with one missing element.\n"
            "- Reteach: incorrect core concept or missing reasoning.\n\n"
            "### Exit criteria for subject progression\n"
            "- Two consecutive successful checks in current unit.\n"
            "- One successful transfer/application response.\n\n"
            f"### Revision directives\n- {directives}\n"
        )
        return summary, content

    sequence = (latest_artifacts.get("learning_sequence") or {}).get("summary", "Learning sequence")
    assessments = (latest_artifacts.get("assessments") or {}).get("summary", "Assessment pack")
    summary = f"Publish checklist for {subject}"
    content = (
        f"## Publish Checklist v0\n"
        f"Plan references: {sequence}; {assessments}\n\n"
        "### Final validation\n"
        "- Scope and prerequisites are explicit.\n"
        "- Each unit has teach/check/work and done-when criteria.\n"
        "- Assessment gates are defined and learner-appropriate.\n"
        "- Profile adaptations are visible for reading load and writing demand.\n\n"
        "### Launch tasks\n"
        "- Seed subject context and plan metadata.\n"
        "- Run one synthetic walkthrough (strong/struggling).\n"
        "- Patch weak steps before publishing.\n\n"
        f"### Revision directives\n- {directives}\n"
    )
    return summary, content
