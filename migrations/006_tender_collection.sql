-- Existing registry and tenders remain intact. Collection is explicitly opt-in.
ALTER TABLE tender_sources ADD COLUMN next_run_at timestamptz;
ALTER TABLE tenders ADD COLUMN published_on date;
ALTER TABLE tenders ADD COLUMN deadline_on date;
ALTER TABLE tenders ADD COLUMN deadline_local_time text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN notice_status text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN notice_type text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN reference_no text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN project_name text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN last_seen_at timestamptz;
CREATE TABLE tender_jobs (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id bigint NOT NULL REFERENCES tender_sources(id),
 status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','complete','partial','failed')),
 scheduled boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz,
 finished_at timestamptz,
 report jsonb NOT NULL DEFAULT '{}',
 error text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX tender_jobs_one_active ON tender_jobs(source_id) WHERE status IN ('queued','processing');
CREATE INDEX tender_jobs_source_history ON tender_jobs(source_id,id DESC);
CREATE INDEX tenders_deadline_on_idx ON tenders(deadline_on);
UPDATE tender_sources SET adapter='world_bank' WHERE url='https://projects.worldbank.org';
