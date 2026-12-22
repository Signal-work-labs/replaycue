-- Evidence is snapshotted because rerunning an analysis can replace the call's segment rows.
CREATE TABLE coaching_actions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id UUID NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    call_id UUID NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    segment_idx INT NOT NULL,
    evidence_start_s DOUBLE PRECISION NOT NULL,
    evidence_speaker TEXT NOT NULL,
    evidence_text TEXT NOT NULL,
    instruction TEXT NOT NULL,
    assignee TEXT NOT NULL,
    due_on DATE NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    acknowledged_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    completed_by TEXT,
    CHECK (completed_at IS NULL OR acknowledged_at IS NOT NULL)
);
CREATE INDEX coaching_actions_workspace_due ON coaching_actions (org_id, due_on, id);
CREATE INDEX coaching_actions_assignee_due ON coaching_actions (org_id, assignee, due_on, id);
CREATE INDEX coaching_actions_call ON coaching_actions (call_id);
