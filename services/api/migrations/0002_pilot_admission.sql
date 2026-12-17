ALTER TABLE sessions ADD COLUMN pilot_admitted INTEGER
    NOT NULL DEFAULT 0 CHECK (pilot_admitted IN (0, 1));

CREATE INDEX sessions_pilot_grants ON sessions (workspace, created_at DESC)
    WHERE pilot_admitted = 1;

CREATE INDEX sessions_pilot_pending ON sessions (workspace)
    WHERE pilot_admitted = 1 AND status = 'pending';
