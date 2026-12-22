-- Local file imports are distinct from collected or preexisting records.
ALTER TABLE tenders ADD COLUMN ingest_method text NOT NULL DEFAULT 'legacy'
    CHECK (ingest_method IN ('legacy','collector','file'));
