CREATE TABLE tender_sources (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 name text NOT NULL, url text NOT NULL UNIQUE, region text NOT NULL,
 adapter text NOT NULL DEFAULT '', enabled boolean NOT NULL DEFAULT false
);
CREATE TABLE tenders (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id bigint NOT NULL REFERENCES tender_sources(id),
 external_id text NOT NULL, title text NOT NULL, description text NOT NULL DEFAULT '',
 url text NOT NULL, buyer text NOT NULL DEFAULT '', deadline timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(source_id,external_id)
);
INSERT INTO tender_sources(name,url,region) VALUES
('UZEX Xarid','https://xarid.uzex.uz','UZ'),
('UZEX Etender','https://etender.uzex.uz','UZ'),
('Hayot','https://xt-xarid.uz','UZ'),
('Строительные тендеры','https://tender.mc.uz','UZ'),
('Минфин Xarid','https://xarid.mf.uz','UZ'),
('Cooperation','https://cooperation.uz','UZ'),
('New Cooperation','https://new.cooperation.uz','UZ'),
('Ebirja','https://tender-xarid.ebirja.uz/tender','UZ'),
('Ekoplatforma','https://ekoplatforma.uz','UZ'),
('Agro UZEX','https://agro.uzex.uz','UZ'),
('Farma Xarid','https://farma.xarid.uz','UZ'),
('UZEX','https://uzex.uz','UZ'),
('Tendex','https://tendex.uz','UZ'),
('Tenderinfo','https://tenderinfo.uz','UZ'),
('Tanlo','https://tanlo.uz','UZ'),
('UZTender','https://uztender.com','UZ'),
('Tender Asia','https://tender.asia','ASIA'),
('World Bank','https://projects.worldbank.org','INT'),
('ADB','https://www.adb.org','ASIA'),
('AIIB','https://www.aiib.org','ASIA'),
('Bidsfactory','https://bidsfactory.com','INT');
