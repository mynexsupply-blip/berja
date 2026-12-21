ALTER TABLE catalog_sources ADD COLUMN auto_refresh boolean NOT NULL DEFAULT false;
ALTER TABLE catalog_sources ADD COLUMN next_refresh_at timestamptz;
ALTER TABLE import_jobs ADD COLUMN scheduled boolean NOT NULL DEFAULT false;
CREATE INDEX catalog_refresh_due ON catalog_sources(next_refresh_at) WHERE auto_refresh AND kind='website';
