-- Verified public read-only Etender interface. Preserve prior master switch,
-- saved manual imports and scheduling preferences. No auto-activation.
ALTER TABLE tenders ADD COLUMN budget_amount text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN budget_currency text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN buyer_region text NOT NULL DEFAULT '';
ALTER TABLE tenders ADD COLUMN detail_checked_at timestamptz;
UPDATE tender_sources SET adapter='etender_public'
 WHERE url='https://etender.uzex.uz' AND adapter='';
