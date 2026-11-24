BEGIN;
CREATE TABLE IF NOT EXISTS schedule_change_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    requester_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    publication_id bigint NOT NULL REFERENCES timetable_versions(id),
    schedule_id uuid NOT NULL,
    original jsonb NOT NULL,
    proposed jsonb NOT NULL,
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by uuid REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at timestamptz,
    decision_note text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS schedule_change_pending_unique
    ON schedule_change_requests(schedule_id) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS timetable_notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_id uuid NOT NULL REFERENCES schedule_change_requests(id) ON DELETE CASCADE,
    publication_id bigint NOT NULL REFERENCES timetable_versions(id),
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz,
    UNIQUE (user_id, request_id)
);
CREATE INDEX IF NOT EXISTS timetable_notifications_owner_idx
    ON timetable_notifications(user_id, created_at DESC);
COMMIT;
