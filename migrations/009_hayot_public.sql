-- Adapter for publicly readable Hayot listings, no login or private endpoints.
-- The master switch and the 24h schedule remain opt-in for this new adapter.
UPDATE tender_sources SET adapter='hayot_public' WHERE url='https://xt-xarid.uz';
