CREATE TABLE IF NOT EXISTS coding_problems (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    title        text NOT NULL,
    difficulty   text CHECK (difficulty IN ('easy','medium','hard')),
    description  text NOT NULL,
    starter_code jsonb NOT NULL,
    sample_tests jsonb NOT NULL,
    hidden_tests jsonb NOT NULL,
    tags         text[],
    created_at   timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS interview_sessions (
    id                   uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id              uuid REFERENCES users(id),
    job_id               uuid REFERENCES jobs(id),
    resume_id            uuid REFERENCES resumes(id),
    problem_id           uuid REFERENCES coding_problems(id),
    room_name            text UNIQUE NOT NULL,
    transcript_json      jsonb DEFAULT '[]',
    final_code           text,
    final_scorecard_json jsonb,
    status               text DEFAULT 'pending' CHECK (status IN ('pending','active','ended')),
    created_at           timestamptz DEFAULT now(),
    ended_at             timestamptz
);

CREATE TABLE IF NOT EXISTS coding_submissions (
    id           uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id   uuid REFERENCES interview_sessions(id) ON DELETE CASCADE,
    problem_id   uuid REFERENCES coding_problems(id),
    language     text NOT NULL,
    source_code  text NOT NULL,
    tests_passed int DEFAULT 0,
    tests_total  int DEFAULT 0,
    runtime_ms   int,
    ai_feedback  text,
    submitted_at timestamptz DEFAULT now()
);

ALTER TABLE interview_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE coding_submissions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS interview_sessions_user_isolation ON interview_sessions;
CREATE POLICY interview_sessions_user_isolation ON interview_sessions
    USING (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text))
    WITH CHECK (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text));

DROP POLICY IF EXISTS coding_submissions_user_isolation ON coding_submissions;
CREATE POLICY coding_submissions_user_isolation ON coding_submissions
    USING (
        session_id IN (
            SELECT id FROM interview_sessions
            WHERE user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
        )
    )
    WITH CHECK (
        session_id IN (
            SELECT id FROM interview_sessions
            WHERE user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
        )
    );
