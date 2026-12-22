-- Independent opt-in World Bank country searches; national portals are registry
-- entries for permitted manual exports until their data channels are confirmed.
INSERT INTO tender_sources(name,url,region,adapter) VALUES
 ('World Bank — Казахстан','https://search.worldbank.org/api/procnotices?format=json&project_ctry_name=Kazakhstan','KZ','world_bank_regional'),
 ('World Bank — Кыргызстан','https://search.worldbank.org/api/procnotices?format=json&project_ctry_name=Kyrgyz+Republic','KG','world_bank_regional'),
 ('World Bank — Таджикистан','https://search.worldbank.org/api/procnotices?format=json&project_ctry_name=Tajikistan','TJ','world_bank_regional'),
 ('World Bank — Туркменистан','https://search.worldbank.org/api/procnotices?format=json&project_ctry_name=Turkmenistan','TM','world_bank_regional'),
 ('Госзакупки Казахстана','https://goszakup.gov.kz','KZ',''),
 ('Самрук-Қазына','https://zakup.sk.kz','KZ',''),
 ('Госзакупки Кыргызстана','https://zakupki.gov.kg','KG',''),
 ('Госзакупки Таджикистана','https://eprocurement.gov.tj','TJ',''),
 ('EBRD ECEPP','https://ecepp.ebrd.com','INT','')
ON CONFLICT (url) DO NOTHING;
