-- Existing data and previous migrations are not modified.
CREATE TABLE import_policy (
    id integer PRIMARY KEY CHECK (id=1),
    config jsonb NOT NULL CHECK (jsonb_typeof(config)='object')
);
ALTER TABLE import_jobs ADD COLUMN report jsonb NOT NULL DEFAULT '{}';
INSERT INTO categories(name,priority) VALUES
('Горная и карьерная техника',95),
('Строительная спецтехника',90),
('Запасные части и комплектующие',95),
('Буровые станки DTH',100),
('Буровые станки RC',100),
('Буровой инструмент',95),
('Компрессорное оборудование',90),
('Гидравлика и пневматика',90),
('Двигатели и трансмиссии',90),
('Расходные материалы',85)
ON CONFLICT DO NOTHING;
CREATE INDEX import_jobs_source_idx ON import_jobs(source_id,id);
