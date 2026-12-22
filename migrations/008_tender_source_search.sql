-- Master switch is separate from the 24-hour schedule. Preserve currently
-- working/manual sources and their saved records and automatic schedules.
ALTER TABLE tender_sources ADD COLUMN search_enabled boolean NOT NULL DEFAULT false;
UPDATE tender_sources SET search_enabled=true WHERE adapter<>'';

ALTER TABLE tender_jobs DROP CONSTRAINT tender_jobs_status_check;
ALTER TABLE tender_jobs ADD CONSTRAINT tender_jobs_status_check
    CHECK (status IN ('queued','processing','complete','partial','failed','cancelled'));
