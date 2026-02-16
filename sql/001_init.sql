CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    display_name TEXT NOT NULL,
    api_key TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS subject_catalog (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    parent_subject_id UUID REFERENCES subject_catalog(id) ON DELETE SET NULL,
    created_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    is_user_defined BOOLEAN NOT NULL DEFAULT FALSE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE subject_catalog
    ADD COLUMN IF NOT EXISTS parent_subject_id UUID REFERENCES subject_catalog(id) ON DELETE SET NULL;
ALTER TABLE subject_catalog
    ADD COLUMN IF NOT EXISTS created_by_user_id UUID REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE subject_catalog
    ADD COLUMN IF NOT EXISTS is_user_defined BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE subject_catalog
    ADD COLUMN IF NOT EXISTS is_default BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE subject_catalog
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE subject_catalog
    DROP CONSTRAINT IF EXISTS subject_catalog_name_key;

CREATE TABLE IF NOT EXISTS subject_seed_concepts (
    subject_id UUID NOT NULL REFERENCES subject_catalog(id) ON DELETE CASCADE,
    concept_key TEXT NOT NULL,
    name TEXT NOT NULL,
    difficulty INT NOT NULL DEFAULT 1,
    abstraction_level INT NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (subject_id, concept_key)
);

CREATE TABLE IF NOT EXISTS subject_seed_edges (
    subject_id UUID NOT NULL REFERENCES subject_catalog(id) ON DELETE CASCADE,
    parent_key TEXT NOT NULL,
    child_key TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (subject_id, parent_key, child_key),
    CHECK (parent_key <> child_key)
);

CREATE TABLE IF NOT EXISTS learner_subject_progress (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id UUID NOT NULL REFERENCES subject_catalog(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'NOT_STARTED' CHECK (status IN ('NOT_STARTED', 'IN_PROGRESS', 'COMPLETED')),
    mastery FLOAT NOT NULL DEFAULT 0.0,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, subject_id)
);

CREATE TABLE IF NOT EXISTS subject_user_context (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id UUID NOT NULL REFERENCES subject_catalog(id) ON DELETE CASCADE,
    definition TEXT,
    scope_kind TEXT,
    source_notes TEXT,
    context_notes TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, subject_id)
);

CREATE TABLE IF NOT EXISTS domains (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tracks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (domain_id, name)
);

CREATE TABLE IF NOT EXISTS concepts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    track_id UUID REFERENCES tracks(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    difficulty INT NOT NULL DEFAULT 1,
    abstraction_level INT NOT NULL DEFAULT 1,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE concepts
    ADD COLUMN IF NOT EXISTS track_id UUID REFERENCES tracks(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS concept_edges (
    parent_id UUID NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    child_id UUID NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    PRIMARY KEY (parent_id, child_id),
    CHECK (parent_id <> child_id)
);

CREATE TABLE IF NOT EXISTS learner_state (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    mastery JSONB NOT NULL DEFAULT '{}'::jsonb,
    preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    age_band TEXT NOT NULL DEFAULT 'adult',
    abstraction_tolerance FLOAT NOT NULL DEFAULT 0.5,
    version INT NOT NULL DEFAULT 0,
    domain_progress_summary TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, domain_id)
);

CREATE TABLE IF NOT EXISTS session_state (
    session_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain_id UUID NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    objective_concept_id UUID REFERENCES concepts(id),
    active_mode TEXT NOT NULL DEFAULT 'DIAGNOSTIC',
    status TEXT NOT NULL CHECK (status IN ('READY', 'EVALUATING')) DEFAULT 'READY',
    diagnostic_task_count INT NOT NULL DEFAULT 0,
    version INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_tutor_action TEXT,
    last_tutor_subtopic TEXT,
    last_tutor_rationale TEXT,
    UNIQUE (user_id, domain_id)
);
ALTER TABLE session_state
    ADD COLUMN IF NOT EXISTS last_tutor_action TEXT;
ALTER TABLE session_state
    ADD COLUMN IF NOT EXISTS last_tutor_subtopic TEXT;
ALTER TABLE session_state
    ADD COLUMN IF NOT EXISTS last_tutor_rationale TEXT;

CREATE TABLE IF NOT EXISTS attempts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    session_id UUID REFERENCES session_state(session_id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('SUCCESS', 'PARTIAL', 'FAIL')),
    error_type TEXT,
    correctness_score FLOAT NOT NULL DEFAULT 0.5,
    format_adherence_score FLOAT NOT NULL DEFAULT 0.5,
    completeness_score FLOAT NOT NULL DEFAULT 0.5,
    structure_score FLOAT NOT NULL DEFAULT 0.5,
    reasoning_clarity_score FLOAT NOT NULL DEFAULT 0.5,
    evidence_use_score FLOAT NOT NULL DEFAULT 0.5,
    confidence_score FLOAT NOT NULL DEFAULT 0.5,
    low_stamina_guardrail BOOLEAN NOT NULL DEFAULT FALSE,
    downshift_recommended BOOLEAN NOT NULL DEFAULT FALSE,
    age_band_snapshot TEXT,
    ability_level_snapshot TEXT,
    writing_fluency_snapshot TEXT,
    cognitive_style_snapshot TEXT,
    scaffolding_level INT NOT NULL DEFAULT 0,
    latency_ms INT,
    learner_message_chars INT,
    tutor_response_chars INT,
    fatigue_signal BOOLEAN NOT NULL DEFAULT FALSE,
    retry_count INT NOT NULL DEFAULT 0,
    tutor_plan_action TEXT,
    tutor_plan_subtopic TEXT,
    tutor_plan_rationale TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS session_id UUID REFERENCES session_state(session_id) ON DELETE CASCADE;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS correctness_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS format_adherence_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS completeness_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS structure_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS reasoning_clarity_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS evidence_use_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS confidence_score FLOAT NOT NULL DEFAULT 0.5;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS low_stamina_guardrail BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS downshift_recommended BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS age_band_snapshot TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS ability_level_snapshot TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS writing_fluency_snapshot TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS cognitive_style_snapshot TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS learner_message_chars INT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS tutor_response_chars INT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS fatigue_signal BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS retry_count INT NOT NULL DEFAULT 0;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS tutor_plan_action TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS tutor_plan_subtopic TEXT;
ALTER TABLE attempts
    ADD COLUMN IF NOT EXISTS tutor_plan_rationale TEXT;

CREATE TABLE IF NOT EXISTS retrieval_queue (
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    concept_id UUID NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    due_at TIMESTAMPTZ NOT NULL,
    interval INT NOT NULL,
    ease FLOAT NOT NULL,
    PRIMARY KEY (user_id, concept_id)
);

CREATE TABLE IF NOT EXISTS dialogue_turns (
    id BIGSERIAL PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES session_state(session_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('tutor', 'learner')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO subject_catalog (name, is_default, is_active) VALUES
    ('General Reasoning', TRUE, TRUE),
    ('Algebra Foundations', FALSE, TRUE),
    ('Scientific Thinking', FALSE, TRUE),
    ('Writing Craft', FALSE, TRUE)
ON CONFLICT DO NOTHING;

UPDATE subject_catalog
SET is_default = TRUE
WHERE name = 'General Reasoning'
  AND NOT EXISTS (SELECT 1 FROM subject_catalog WHERE is_default = TRUE);

UPDATE subject_catalog
SET is_user_defined = FALSE
WHERE name IN ('General Reasoning', 'Algebra Foundations', 'Scientific Thinking', 'Writing Craft');

WITH ranked_active AS (
    SELECT
        id,
        ROW_NUMBER() OVER (
            PARTITION BY created_by_user_id, lower(name)
            ORDER BY is_default DESC, created_at ASC, id ASC
        ) AS rn
    FROM subject_catalog
    WHERE is_active = TRUE
)
UPDATE subject_catalog AS s
SET is_active = FALSE,
    is_default = FALSE
FROM ranked_active AS r
WHERE s.id = r.id
  AND r.rn > 1;

INSERT INTO subject_seed_concepts (subject_id, concept_key, name, difficulty, abstraction_level)
SELECT s.id, v.concept_key, v.name, v.difficulty, v.abstraction_level
FROM subject_catalog AS s
JOIN (
    VALUES
        ('General Reasoning', 'claim_evidence', 'Claim vs Evidence', 1, 1),
        ('General Reasoning', 'inference', 'Inference', 2, 2),
        ('General Reasoning', 'boundary_cases', 'Boundary Cases', 3, 3),
        ('Algebra Foundations', 'variables_expressions', 'Variables and Expressions', 1, 1),
        ('Algebra Foundations', 'linear_equations', 'Solving Linear Equations', 2, 2),
        ('Algebra Foundations', 'systems_equations', 'Systems of Equations', 3, 3),
        ('Scientific Thinking', 'hypothesis_formation', 'Hypothesis Formation', 1, 1),
        ('Scientific Thinking', 'experimental_controls', 'Experimental Controls', 2, 2),
        ('Scientific Thinking', 'interpreting_evidence', 'Interpreting Evidence', 3, 2),
        ('Writing Craft', 'claim_clarity', 'Claim Clarity', 1, 1),
        ('Writing Craft', 'paragraph_structure', 'Paragraph Structure', 2, 2),
        ('Writing Craft', 'counterargument_integration', 'Counterargument Integration', 3, 3)
) AS v(subject_name, concept_key, name, difficulty, abstraction_level)
ON s.name = v.subject_name
ON CONFLICT (subject_id, concept_key) DO NOTHING;

INSERT INTO subject_seed_edges (subject_id, parent_key, child_key)
SELECT s.id, v.parent_key, v.child_key
FROM subject_catalog AS s
JOIN (
    VALUES
        ('General Reasoning', 'claim_evidence', 'inference'),
        ('General Reasoning', 'inference', 'boundary_cases'),
        ('Algebra Foundations', 'variables_expressions', 'linear_equations'),
        ('Algebra Foundations', 'linear_equations', 'systems_equations'),
        ('Scientific Thinking', 'hypothesis_formation', 'experimental_controls'),
        ('Scientific Thinking', 'experimental_controls', 'interpreting_evidence'),
        ('Writing Craft', 'claim_clarity', 'paragraph_structure'),
        ('Writing Craft', 'paragraph_structure', 'counterargument_integration')
) AS v(subject_name, parent_key, child_key)
ON s.name = v.subject_name
ON CONFLICT (subject_id, parent_key, child_key) DO NOTHING;

CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_catalog_single_default
ON subject_catalog (is_default)
WHERE is_default = TRUE;
CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_catalog_default_name
ON subject_catalog ((lower(name)))
WHERE created_by_user_id IS NULL
  AND is_active = TRUE;
CREATE UNIQUE INDEX IF NOT EXISTS idx_subject_catalog_user_name
ON subject_catalog (created_by_user_id, (lower(name)))
WHERE created_by_user_id IS NOT NULL
  AND is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_subject_catalog_parent ON subject_catalog(parent_subject_id);
CREATE INDEX IF NOT EXISTS idx_subject_catalog_creator ON subject_catalog(created_by_user_id);
CREATE INDEX IF NOT EXISTS idx_subject_progress_user ON learner_subject_progress(user_id);
CREATE INDEX IF NOT EXISTS idx_subject_user_context_subject ON subject_user_context(subject_id);

CREATE INDEX IF NOT EXISTS idx_session_state_user_domain ON session_state(user_id, domain_id);
CREATE INDEX IF NOT EXISTS idx_tracks_domain ON tracks(domain_id);
CREATE INDEX IF NOT EXISTS idx_concepts_track ON concepts(track_id);
CREATE INDEX IF NOT EXISTS idx_users_api_key ON users(api_key);
CREATE INDEX IF NOT EXISTS idx_attempts_user_created ON attempts(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_attempts_session_created ON attempts(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_retrieval_due ON retrieval_queue(user_id, due_at);
CREATE INDEX IF NOT EXISTS idx_dialogue_session_created ON dialogue_turns(session_id, created_at DESC);
