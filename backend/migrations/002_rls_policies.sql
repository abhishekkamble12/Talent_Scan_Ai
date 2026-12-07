-- Enable RLS on all tenant-sensitive tables
ALTER TABLE users          ENABLE ROW LEVEL SECURITY;
ALTER TABLE organizations  ENABLE ROW LEVEL SECURITY;
ALTER TABLE org_members    ENABLE ROW LEVEL SECURITY;
ALTER TABLE resumes        ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluations    ENABLE ROW LEVEL SECURITY;
ALTER TABLE resume_chunks  ENABLE ROW LEVEL SECURITY;
ALTER TABLE jobs           ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_criteria   ENABLE ROW LEVEL SECURITY;
ALTER TABLE stage_history  ENABLE ROW LEVEL SECURITY;
ALTER TABLE hiring_packets ENABLE ROW LEVEL SECURITY;

-- Users can read/update only their own user row
DROP POLICY IF EXISTS users_self_isolation ON users;
CREATE POLICY users_self_isolation ON users
    USING (supabase_auth_id = auth.uid()::text)
    WITH CHECK (supabase_auth_id = auth.uid()::text);

-- Non-recursive org membership policy
DROP POLICY IF EXISTS org_members_self_isolation ON org_members;
CREATE POLICY org_members_self_isolation ON org_members
    USING (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text))
    WITH CHECK (user_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text));

-- Organizations visible to owners or members
DROP POLICY IF EXISTS organizations_member_isolation ON organizations;
CREATE POLICY organizations_member_isolation ON organizations
    USING (
        owner_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
        OR id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        owner_id IN (SELECT id FROM users WHERE supabase_auth_id = auth.uid()::text)
    );

-- Organization-scoped tables via org_members + users
DROP POLICY IF EXISTS resume_org_isolation ON resumes;
CREATE POLICY resume_org_isolation ON resumes
    USING (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    );

DROP POLICY IF EXISTS eval_org_isolation ON evaluations;
CREATE POLICY eval_org_isolation ON evaluations
    USING (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    );

DROP POLICY IF EXISTS resume_chunks_org_isolation ON resume_chunks;
CREATE POLICY resume_chunks_org_isolation ON resume_chunks
    USING (
        resume_id IN (
            SELECT id FROM resumes
            WHERE org_id IN (
                SELECT om.org_id
                FROM org_members om
                JOIN users u ON u.id = om.user_id
                WHERE u.supabase_auth_id = auth.uid()::text
            )
        )
    )
    WITH CHECK (
        resume_id IN (
            SELECT id FROM resumes
            WHERE org_id IN (
                SELECT om.org_id
                FROM org_members om
                JOIN users u ON u.id = om.user_id
                WHERE u.supabase_auth_id = auth.uid()::text
            )
        )
    );

DROP POLICY IF EXISTS job_org_isolation ON jobs;
CREATE POLICY job_org_isolation ON jobs
    USING (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    );

DROP POLICY IF EXISTS job_criteria_org_isolation ON job_criteria;
CREATE POLICY job_criteria_org_isolation ON job_criteria
    USING (
        job_id IN (
            SELECT id FROM jobs
            WHERE org_id IN (
                SELECT om.org_id
                FROM org_members om
                JOIN users u ON u.id = om.user_id
                WHERE u.supabase_auth_id = auth.uid()::text
            )
        )
    )
    WITH CHECK (
        job_id IN (
            SELECT id FROM jobs
            WHERE org_id IN (
                SELECT om.org_id
                FROM org_members om
                JOIN users u ON u.id = om.user_id
                WHERE u.supabase_auth_id = auth.uid()::text
            )
        )
    );

DROP POLICY IF EXISTS stage_history_org_isolation ON stage_history;
CREATE POLICY stage_history_org_isolation ON stage_history
    USING (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    );

DROP POLICY IF EXISTS hiring_packets_org_isolation ON hiring_packets;
CREATE POLICY hiring_packets_org_isolation ON hiring_packets
    USING (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    )
    WITH CHECK (
        org_id IN (
            SELECT om.org_id
            FROM org_members om
            JOIN users u ON u.id = om.user_id
            WHERE u.supabase_auth_id = auth.uid()::text
        )
    );

-- Service role bypasses all RLS (used by backend workers)
