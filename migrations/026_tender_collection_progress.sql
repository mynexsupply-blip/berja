-- Continuation is committed in the same transaction as collected Hayot lots.
CREATE TABLE tender_collection_progress (
    source_id bigint NOT NULL REFERENCES tender_sources(id) ON DELETE CASCADE,
    section text NOT NULL CHECK(section IN ('tender','selection','request_proposals','reduction','local_reduction')),
    next_page integer NOT NULL DEFAULT 1 CHECK(next_page BETWEEN 1 AND 100000),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(source_id,section)
);
