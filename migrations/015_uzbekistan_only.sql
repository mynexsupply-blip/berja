-- Uzbekistan only: exact owner-approved registry. Retain applied 014 unchanged.
-- Hidden sources with history stay archived; empty excluded rows are removed.
ALTER TABLE tender_sources ADD COLUMN in_scope boolean NOT NULL DEFAULT false;
UPDATE tender_sources SET in_scope=true, region='UZ'
 WHERE url IN (
    'https://xarid.uzex.uz',
    'https://etender.uzex.uz',
    'https://xt-xarid.uz',
    'https://tender.mc.uz',
    'https://xarid.mf.uz',
    'https://cooperation.uz',
    'https://tender-xarid.ebirja.uz/tender',
    'https://ekoplatforma.uz',
    'https://agro.uzex.uz',
    'https://farma.xarid.uz',
    'https://uzex.uz',
    'https://tendex.uz',
    'https://tenderinfo.uz',
    'https://tanlo.uz',
    'https://uztender.com',
    'https://tender.asia',
    'https://projects.worldbank.org'
 );
UPDATE tender_sources SET search_enabled=false,enabled=false,next_run_at=NULL,adapter=''
 WHERE NOT in_scope;
UPDATE tender_jobs j SET status='cancelled',finished_at=now(),
 error='SOURCE_OUT_OF_SCOPE: Площадка исключена из согласованного перечня.'
 FROM tender_sources s WHERE j.source_id=s.id AND NOT s.in_scope
 AND j.status IN ('queued','processing');
DELETE FROM tender_sources s WHERE NOT in_scope
 AND NOT EXISTS (SELECT 1 FROM tenders t WHERE t.source_id=s.id)
 AND NOT EXISTS (SELECT 1 FROM tender_jobs j WHERE j.source_id=s.id);
ALTER TABLE tender_sources ADD CONSTRAINT tender_sources_approved_scope CHECK (
 NOT in_scope OR (region='UZ' AND url IN (
    'https://xarid.uzex.uz',
    'https://etender.uzex.uz',
    'https://xt-xarid.uz',
    'https://tender.mc.uz',
    'https://xarid.mf.uz',
    'https://cooperation.uz',
    'https://tender-xarid.ebirja.uz/tender',
    'https://ekoplatforma.uz',
    'https://agro.uzex.uz',
    'https://farma.xarid.uz',
    'https://uzex.uz',
    'https://tendex.uz',
    'https://tenderinfo.uz',
    'https://tanlo.uz',
    'https://uztender.com',
    'https://tender.asia',
    'https://projects.worldbank.org'
 ))
);
ALTER TABLE tender_sources ADD CONSTRAINT tender_sources_archive_disabled CHECK (
 in_scope OR (NOT search_enabled AND NOT enabled AND adapter='' AND next_run_at IS NULL)
);
