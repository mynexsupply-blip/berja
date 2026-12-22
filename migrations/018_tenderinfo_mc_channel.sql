-- One more owner-approved source, via the same canonical TenderInfo store.
-- Preserve switches, source/lot IDs and feedback; normalize only the operator label.
UPDATE tender_sources SET adapter='tenderinfo_mc'
 WHERE url='https://tender.mc.uz' AND in_scope AND adapter='';

-- Normalize the legacy exact label to the currently verified operator label.
UPDATE tenders t SET origin_name='Quriliş vazirligi — shaffofxarid.uz',
 notice_type='TenderInfo — Quriliş vazirligi — shaffofxarid.uz'
 FROM tender_sources s WHERE s.id=t.source_id AND s.in_scope
 AND s.url='https://tenderinfo.uz' AND t.ingest_method='collector'
 AND t.origin_name='Şaffof Quriliş' AND t.external_id ~ '^[0-9]{1,25}$'
 AND t.url='https://tenderinfo.uz/lot/'||t.external_id;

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
 AND t.url='https://tenderinfo.uz/lot/'||t.external_id;
