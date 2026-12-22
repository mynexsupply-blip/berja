-- Keep all existing tenders, sources and schedules. New automated sources are opt-in.
ALTER TABLE tenders ADD COLUMN origin_name text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN origin_url text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN origin_checked_at timestamptz;
UPDATE tender_sources SET adapter='aiib_rss' WHERE url='https://www.aiib.org';
UPDATE tender_sources SET adapter='tenderinfo_public' WHERE url='https://tenderinfo.uz';
INSERT INTO tender_sources(name,url,region) VALUES
 ('Xarid ICPPA','https://xarid.icppa.uz','UZ')
 ON CONFLICT (url) DO NOTHING;
