-- Targeted collection via the already approved TenderInfo public channel.
-- A tender has one canonical row (and one feedback record); the two source
-- views expose that same row, never a duplicate copy. No schedule is enabled.
UPDATE tender_sources SET adapter='tenderinfo_xarid'
 WHERE url='https://xarid.uzex.uz' AND in_scope AND adapter='';
UPDATE tender_sources SET adapter='tenderinfo_ebirja'
 WHERE url='https://tender-xarid.ebirja.uz/tender' AND in_scope AND adapter='';

-- Canonicalize the earlier exact E-Birja label on collected cards only.
UPDATE tenders t SET origin_name='E-Birja — Toşkent tovar-xomaşyo birjasi',
 notice_type='TenderInfo — E-Birja — Toşkent tovar-xomaşyo birjasi'
 FROM tender_sources s WHERE s.id=t.source_id AND s.in_scope
 AND s.url='https://tenderinfo.uz' AND t.ingest_method='collector'
 AND t.origin_name='E-Birja' AND t.external_id ~ '^[0-9]{1,25}$'
 AND t.url='https://tenderinfo.uz/lot/'||t.external_id;

CREATE VIEW tender_source_memberships AS
 SELECT t.id AS tender_id,t.source_id
 FROM tenders t JOIN tender_sources s ON s.id=t.source_id WHERE s.in_scope
 UNION ALL
 SELECT t.id,target.id
 FROM tenders t JOIN tender_sources canonical ON canonical.id=t.source_id
 JOIN tender_sources target ON target.in_scope AND (
    (target.url='https://xarid.uzex.uz' AND t.origin_name='UZEX — Elektron auksion')
    OR (target.url='https://tender-xarid.ebirja.uz/tender'
        AND t.origin_name='E-Birja — Toşkent tovar-xomaşyo birjasi'))
 WHERE canonical.in_scope AND canonical.url='https://tenderinfo.uz'
 AND t.ingest_method='collector' AND t.external_id ~ '^[0-9]{1,25}$'
 AND t.url='https://tenderinfo.uz/lot/'||t.external_id;
