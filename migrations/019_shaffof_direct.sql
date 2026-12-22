-- Direct Shaffof Xarid, still the original Tender MC registry entry.
-- Explicit TenderInfo provenance for exactly matched direct cards.
ALTER TABLE tenders ADD COLUMN tenderinfo_url text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN tenderinfo_seen_at timestamptz;
UPDATE tender_sources SET adapter='shaffof_public'
 WHERE url='https://tender.mc.uz' AND in_scope AND adapter='tenderinfo_mc';
CREATE OR REPLACE VIEW tender_source_memberships AS
 SELECT t.id AS tender_id,t.source_id
 FROM tenders t JOIN tender_sources s ON s.id=t.source_id WHERE s.in_scope
 UNION ALL
 SELECT t.id,target.id
 FROM tenders t JOIN tender_sources canonical ON canonical.id=t.source_id
 JOIN tender_sources target ON target.in_scope AND (
    (target.url='https://xarid.uzex.uz' AND t.origin_name='UZEX — Elektron auksion')
    OR (target.url='https://tender-xarid.ebirja.uz/tender'
        AND t.origin_name='E-Birja — Toşkent tovar-xomaşyo birjasi')
    OR (target.url='https://tender.mc.uz'
        AND t.origin_name='Quriliş vazirligi — shaffofxarid.uz'))
 WHERE canonical.in_scope AND canonical.url='https://tenderinfo.uz'
 AND t.ingest_method='collector' AND t.external_id ~ '^[0-9]{1,25}$'
 AND t.url='https://tenderinfo.uz/lot/'||t.external_id
 UNION ALL
 SELECT t.id,ti.id
 FROM tenders t JOIN tender_sources mc ON mc.id=t.source_id AND mc.in_scope
 JOIN tender_sources ti ON ti.in_scope AND ti.url='https://tenderinfo.uz'
 WHERE mc.url='https://tender.mc.uz' AND t.ingest_method='collector'
 AND t.external_id ~ '^[0-9]{1,25}$'
 AND t.url ~ '^https://shaffofxarid\.uz/tender/(tenders|best-offer|invitation)/[0-9]{1,25}$'
 AND t.tenderinfo_url='https://tenderinfo.uz/lot/'||t.external_id;
