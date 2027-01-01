ALTER TABLE tender_ai_policy ADD COLUMN auto_scan_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE tender_ai_policy ADD COLUMN daily_attempt_limit integer NOT NULL DEFAULT 400
    CHECK(daily_attempt_limit BETWEEN 1 AND 500);
ALTER TABLE tender_ai_jobs ADD COLUMN priority integer NOT NULL DEFAULT 0 CHECK(priority IN (0,1));
CREATE TABLE tender_ai_daily_usage (
    quota_day date PRIMARY KEY,
    attempts integer NOT NULL DEFAULT 0 CHECK(attempts >= 0)
);
