-- Private, source-backed discovery vocabulary, distinct from sellable products and verified OEM relations.
CREATE TABLE knowledge_entries (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 kind text NOT NULL CHECK(kind IN ('manufacturer','supplier','series','model','part','term')),
 brand text NOT NULL DEFAULT '', brand_key text NOT NULL,
 code text NOT NULL, code_key text NOT NULL,
 name text NOT NULL, category text NOT NULL DEFAULT '',
 aliases jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(aliases)='array'),
 description text NOT NULL DEFAULT '', website text NOT NULL DEFAULT '',
 evidence jsonb NOT NULL CHECK(jsonb_typeof(evidence)='array'),
 enabled boolean NOT NULL DEFAULT true,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(kind,brand_key,code_key)
);
CREATE INDEX knowledge_kind_enabled_idx ON knowledge_entries(kind,enabled,id);
CREATE INDEX knowledge_code_key_idx ON knowledge_entries(code_key);
