-- A previously approved Uzbekistan-only source. Never enable a schedule automatically.
UPDATE tender_sources SET adapter='tanlo_public'
 WHERE url='https://tanlo.uz' AND in_scope AND adapter='';
