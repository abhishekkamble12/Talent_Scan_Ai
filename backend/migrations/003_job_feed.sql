CREATE TABLE IF NOT EXISTS job_feed (
    id            uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    source        text NOT NULL,
    external_id   text,
    content_hash  text UNIQUE,
    title         text NOT NULL,
    company       text,
    location      text,
    is_remote     bool DEFAULT false,
    apply_url     text,
    jd_text       text,
    embedding     vector(768),
    criteria_json jsonb DEFAULT '[]',
    posted_at     timestamptz,
    ingested_at   timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS job_alerts (
    id                  uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id             uuid REFERENCES users(id) ON DELETE CASCADE,
    resume_id           uuid REFERENCES resumes(id),
    keywords            text[],
    locations           text[],
    min_score_threshold int DEFAULT 68,
    is_active           bool DEFAULT true,
    created_at          timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_job_feed_hash      ON job_feed(content_hash);
CREATE INDEX IF NOT EXISTS idx_job_feed_posted    ON job_feed(posted_at DESC);
CREATE INDEX IF NOT EXISTS idx_job_feed_embedding ON job_feed
    USING hnsw (embedding vector_cosine_ops);

ALTER TABLE job_feed   ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_alerts ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS job_feed_authenticated_read ON job_feed;
CREATE POLICY job_feed_authenticated_read ON job_feed
    FOR SELECT
    TO authenticated
    USING (true);

DROP POLICY IF EXISTS job_alerts_user_isolation ON job_alerts;
CREATE POLICY job_alerts_user_isolation ON job_alerts
    USING (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text))
    WITH CHECK (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text));

CREATE TABLE IF NOT EXISTS job_matches (
    id          uuid PRIMARY KEY DEFAULT uuid_generate_v4(),
    alert_id    uuid REFERENCES job_alerts(id) ON DELETE CASCADE,
    resume_id   uuid REFERENCES resumes(id) ON DELETE CASCADE,
    job_feed_id uuid REFERENCES job_feed(id) ON DELETE CASCADE,
    fit_score   int,
    summary     text,
    gaps_json   jsonb DEFAULT '[]',
    status      text DEFAULT 'matched',
    created_at  timestamptz DEFAULT now(),
    UNIQUE (alert_id, resume_id, job_feed_id)
);

CREATE INDEX IF NOT EXISTS idx_job_matches_alert ON job_matches(alert_id);
CREATE INDEX IF NOT EXISTS idx_job_alerts_active ON job_alerts(is_active);

ALTER TABLE job_matches ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS job_matches_user_isolation ON job_matches;
CREATE POLICY job_matches_user_isolation ON job_matches
    USING (
        alert_id IN (
            SELECT id FROM job_alerts
            WHERE user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
        )
    )
    WITH CHECK (
        alert_id IN (
            SELECT id FROM job_alerts
            WHERE user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
        )
    );
