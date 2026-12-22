-- Xarid data arrives only from the active Tender Radar collector.
-- The BERJA worker must not make direct requests to Xarid from this host.
UPDATE tender_sources SET adapter='xarid_relay', enabled=false, next_run_at=NULL
 WHERE url='https://xarid.uzex.uz' AND in_scope
 AND adapter IN ('', 'tenderinfo_xarid', 'xarid_public');
