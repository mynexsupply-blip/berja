-- Use the officially announced new Cooperation portal and its public auction adapter.
ALTER TABLE tender_sources DROP CONSTRAINT tender_sources_approved_scope;

UPDATE tender_sources SET url='https://new.cooperation.uz', adapter='cooperation_public'
 WHERE url='https://cooperation.uz' AND in_scope;

ALTER TABLE tender_sources ADD CONSTRAINT tender_sources_approved_scope CHECK (
 NOT in_scope OR (region='UZ' AND url IN (
    'https://xarid.uzex.uz',
    'https://etender.uzex.uz',
    'https://xt-xarid.uz',
    'https://tender.mc.uz',
    'https://xarid.mf.uz',
    'https://new.cooperation.uz',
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
