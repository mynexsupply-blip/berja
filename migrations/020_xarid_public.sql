-- Direct, bounded, read-only UZEX Xarid API adapter.
-- Keep the approved source URL and records; switch only the implementation channel.
UPDATE tender_sources SET adapter='xarid_public'
 WHERE url='https://xarid.uzex.uz' AND in_scope
 AND adapter IN ('', 'tenderinfo_xarid');
