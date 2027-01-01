-- Optional second-stage Gemini relevance review for dictionary-matched procurement lots.
CREATE TABLE tender_ai_policy (
    id integer PRIMARY KEY CHECK (id=1),
    enabled boolean NOT NULL DEFAULT false,
    minimum_match_weight integer NOT NULL DEFAULT 45 CHECK (minimum_match_weight BETWEEN 1 AND 100),
    instruction text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL DEFAULT ''
);
INSERT INTO tender_ai_policy(id,instruction) VALUES (1,
'Оценивай лот только по его тексту и текущему ТЗ BERJA. Найди закупки промышленной техники, оборудования, запчастей, бурового инструмента и сменного оборудования, а также сервисные услуги в пределах ТЗ. Ремонт промышленных компрессоров включай; остальные ремонтные услуги исключай. Исключай аренду, легковые автомобили, сельхозтехнику, шины и ГСМ. Слово «бокорезы» считай подходящим только рядом с ковшом, отвалом или экскаватором. Не считай упоминание марки без подходящего предмета достаточным основанием. При неоднозначности выбирай review. Не додумывай отсутствующие факты. Возвращай краткую причину и дословные фрагменты исходного текста.')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE tender_ai_jobs (
    tender_id bigint PRIMARY KEY REFERENCES tenders(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','processing','complete','failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
    error_code text NOT NULL DEFAULT '',
    enqueued_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX tender_ai_jobs_queue_idx ON tender_ai_jobs(status,enqueued_at,tender_id);

CREATE TABLE tender_ai_evaluations (
    tender_id bigint PRIMARY KEY REFERENCES tenders(id) ON DELETE CASCADE,
    decision text NOT NULL CHECK(decision IN ('relevant','irrelevant','review')),
    confidence integer NOT NULL CHECK(confidence BETWEEN 0 AND 100),
    categories jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(categories)='array'),
    rationale text NOT NULL CHECK(length(rationale)<=1500),
    evidence jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(evidence)='array'),
    input_hash text NOT NULL,
    policy_hash text NOT NULL,
    model text NOT NULL,
    evaluated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tender_ai_decision_idx ON tender_ai_evaluations(decision,evaluated_at DESC);
