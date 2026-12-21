-- PostgreSQL server packages normally provide pg_trgm. Embedded test builds may omit it.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name='pg_trgm') THEN
        CREATE EXTENSION IF NOT EXISTS pg_trgm;
        CREATE INDEX IF NOT EXISTS product_name_trgm ON products USING gin(name gin_trgm_ops);
    ELSE
        RAISE NOTICE 'pg_trgm unavailable: product name search falls back to sequential matching';
    END IF;
END $$;
