
CREATE TABLE suppliers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (length(trim(name)) > 0),
    website text NOT NULL DEFAULT '',
    country text NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true
);
CREATE UNIQUE INDEX suppliers_name_unique ON suppliers(lower(name));
CREATE TABLE brands (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (length(trim(name)) > 0),
    aliases text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX brands_name_unique ON brands(lower(name));
CREATE TABLE categories (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    parent_id bigint REFERENCES categories(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(trim(name)) > 0),
    priority int NOT NULL DEFAULT 50 CHECK(priority BETWEEN 0 AND 100),
    enabled boolean NOT NULL DEFAULT true,
    CHECK(parent_id IS DISTINCT FROM id)
);
CREATE UNIQUE INDEX categories_name_unique ON categories(coalesce(parent_id, 0), lower(name));
CREATE TABLE equipment_models (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    brand_id bigint NOT NULL REFERENCES brands(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(trim(name)) > 0),
    aliases text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX model_unique ON equipment_models(brand_id, lower(name));
CREATE TABLE catalog_sources (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    supplier_id bigint NOT NULL REFERENCES suppliers(id) ON DELETE RESTRICT,
    name text NOT NULL,
    kind text NOT NULL CHECK(kind IN ('website','xlsx','xls','csv','pdf')),
    url text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE documents (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id bigint NOT NULL REFERENCES catalog_sources(id) ON DELETE RESTRICT,
    filename text NOT NULL,
    checksum text NOT NULL,
    contents bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(source_id,checksum)
);
CREATE TABLE import_jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id bigint NOT NULL REFERENCES catalog_sources(id) ON DELETE RESTRICT,
    document_id bigint REFERENCES documents(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','processing','review','failed','duplicate','complete')),
    error text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX jobs_queue ON import_jobs(status,id);
CREATE TABLE products (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (length(trim(name)) > 0),
    category_id bigint NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    brand_id bigint REFERENCES brands(id) ON DELETE RESTRICT,
    model_id bigint REFERENCES equipment_models(id) ON DELETE RESTRICT,
    description text NOT NULL DEFAULT '',
    attributes jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(attributes)='object'),
    active boolean NOT NULL DEFAULT true
);
CREATE INDEX product_text_search ON products USING gin(to_tsvector('simple', name || ' ' || description));
CREATE TABLE product_identifiers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    manufacturer_id bigint REFERENCES brands(id) ON DELETE RESTRICT,
    kind text NOT NULL CHECK(kind IN ('OEM','MPN','SKU','other')),
    raw_value text NOT NULL,
    normalized_value text NOT NULL CHECK(length(normalized_value)>0),
    verified boolean NOT NULL DEFAULT false,
    document_id bigint REFERENCES documents(id) ON DELETE RESTRICT,
    UNIQUE NULLS NOT DISTINCT(product_id,kind,normalized_value,manufacturer_id)
);
CREATE INDEX identifier_lookup ON product_identifiers(normalized_value);
CREATE TABLE supplier_offers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    supplier_id bigint NOT NULL REFERENCES suppliers(id) ON DELETE RESTRICT,
    supplier_sku text NOT NULL DEFAULT '',
    document_id bigint REFERENCES documents(id) ON DELETE RESTRICT,
    price numeric(18,4) CHECK(price >= 0),
    currency text NOT NULL DEFAULT '',
    UNIQUE(product_id,supplier_id,supplier_sku)
);
CREATE TABLE import_candidates (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES import_jobs(id) ON DELETE RESTRICT,
    locator text NOT NULL,
    raw jsonb NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
    product_id bigint REFERENCES products(id) ON DELETE RESTRICT,
    reviewed_at timestamptz
);
CREATE INDEX candidate_queue ON import_candidates(status,job_id,id);
CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor text NOT NULL,
    action text NOT NULL,
    entity text NOT NULL,
    entity_id bigint NOT NULL,
    details jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
-- Начальные группы, без коммерческих данных.
INSERT INTO categories(name,priority) VALUES
('Буровое оборудование',95),('Буровой инструмент',95),('Компрессорное оборудование',90),('Спецтехника',90),('Запасные части',90);
