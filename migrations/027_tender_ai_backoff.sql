-- Durable provider-wide gate for tender reviews, independent of individual jobs.
ALTER TABLE tender_ai_policy ADD COLUMN pause_until timestamptz;
ALTER TABLE tender_ai_policy ADD COLUMN last_error_code text NOT NULL DEFAULT '';
ALTER TABLE tender_ai_policy ADD COLUMN last_error_details jsonb NOT NULL DEFAULT '{}';
