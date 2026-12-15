-- Additional playbooks override the workspace default when a call is linked to a deal stage.
CREATE TABLE org_stage_playbooks (
    org_id UUID NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
    stage_key TEXT NOT NULL,
    stage TEXT NOT NULL,
    playbook JSONB NOT NULL,
    version INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, stage_key)
);
