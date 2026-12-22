-- Decisions are per procurement procedure, independent of source updates.
CREATE TABLE tender_feedback (
    tender_id bigint PRIMARY KEY REFERENCES tenders(id) ON DELETE CASCADE,
    decision text NOT NULL CHECK (decision IN ('suitable','unsuitable')),
    note text NOT NULL DEFAULT '' CHECK (length(note)<=1000),
    actor text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tender_feedback_decision_idx ON tender_feedback(decision,tender_id);
CREATE INDEX tenders_source_published_idx ON tenders(source_id,published_on DESC NULLS LAST,id DESC);
