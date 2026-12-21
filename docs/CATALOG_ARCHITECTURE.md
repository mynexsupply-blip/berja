# BERJA — спецификация справочника товаров и поставщиков (v0.1)

Новый самостоятельный сервис мониторинга тендеров Узбекистана. Репозиторий: mynexsupply-blip/berja. Старый Tender Radar не подключать, не изменять и не импортировать его данные без отдельного решения.

## Цель
По товарам, брендам, моделям, артикулам, совместимости и параметрам из каталогов поставщиков находить подходящие закупочные позиции на площадках Узбекистана. Формировать объяснимые совпадения и давать оператору возможность обучать систему.

## Ключевой принцип
Товарная сущность (Product) != предложение поставщика (SupplierOffer) != поисковое правило (SearchConcept) != закупочная позиция (TenderItem). Связи между ними версионируются, новые сведения проходят проверку источника и ручное подтверждение, если уверенность низкая.

## Источники обогащения справочника
1. Загрузка PDF/XLSX/CSV/DOCX каталогов и прайс-листов в админку.
2. Добавление сайта производителя или поставщика (разрешённый robots.txt/API/feed).
3. Импорт подтверждённых результатов из предыдущих обработок.
4. Ручные записи и исправления.
5. Предложения AI к добавлению; без автоматического принятия сомнительных артикулов/аналогов.

Каждый импорт: источник, URL/файл, время получения, версия, сырые данные, извлечённые поля, уверенность, статус «черновик / на проверке / утверждено / отклонено».

## Предметная модель (PostgreSQL)
- suppliers: id, name, website, country, status
- catalog_sources: id, supplier_id, source_type, url, cadence, last_checked_at, status, error
- brands: id, canonical_name, aliases[]
- categories: id, parent_id, name, enabled, priority
- products: id, category_id, canonical_name, type, brand_id, model, description, attributes jsonb, status
- product_identifiers: id, product_id, identifier_type (OEM/MPN/SKU/other), raw_value, normalized_value, manufacturer_id, verified, source_id
- compatibility: id, product_id, equipment_brand_id, equipment_model, conditions, source_id, confidence, verification_status
- analog_relations: id, product_a_id, product_b_id, relation (exact/substitute/compatible), constraints, source_id, verification_status
- supplier_offers: id, product_id, supplier_id, supplier_sku, url, available, price, currency, updated_at, visibility
- terms: id, concept_type, concept_id, language, text, normalized_text, source_id, quality_status
- search_rules: id, concept_id, positive_terms, negative_terms, category_filters, priority, enabled, version
- documents: id, source_id, file_path, checksum, parsed_at, parse_status
- import_candidates: id, document_id, suggested_entity, payload jsonb, confidence, status, reviewer, reviewed_at
- tender_sources: id, title, base_url, connector_type, enabled, status
- tenders: id, source_id, source_lot_id, title, buyer, region, deadline, canonical_url, raw_payload, status
- tender_items: id, tender_id, title, quantity, unit, specs jsonb, identifiers jsonb
- matches: id, tender_item_id, product_id, evidence jsonb, rule_score, semantic_score, verified_status
- user_feedback: id, match_id, verdict, note, created_at
- audit_events: id, actor, action, entity, before jsonb, after jsonb, created_at

Индексы: UNIQUE(source_id, source_lot_id), UNIQUE(product_id, identifier_type, normalized_value, manufacturer_id) с учётом null, trigram для нормализованных имён и названий, FTS для RU/UZ/EN, pgvector для семантического этапа при достаточном количестве данных.

## Матчинг
1. Сохранение всех доступных закупочных позиций (не фильтровать по словам на этапе сбора, где это возможно).
2. Нормализация русских/узбекских кириллических и латинских/английских обозначений; модели и OEM-артикулы сохранять с оригиналом.
3. Высокоточное совпадение по модели и артикулу с проверкой производителя; исключить короткие и общие артикулы.
4. Уточнение по категориям, назначению, совместимости и техническим параметрам.
5. FTS + синонимы и алиасы брендов и товарных классов.
6. Семантический поиск на оставшихся кандидатах.
7. Gemini разбирает только неоднозначные случаи и ТЗ, отдаёт структурированный JSON с доказательствами.
8. Отсечение несовместимых лотов; оценка с объяснением и указанием недостающих полей.
9. При низкой уверенности — «проверить», а не автоматическое исключение.
10. Дедупликация карточек из нескольких источников, отслеживание корректировок цены/срока.

## Защита от ошибочного разрастания
- Никакое предложение AI не должно автоматически создавать подтверждённую совместимость деталей.
- У термина есть тип (точный идентификатор, синоним, контекст, стоп-слово); универсальные слова типа «оборудование» не делают лот целевым.
- Не собирать ассортимент по любому совпадению бренда без проверки товарной категории.
- Разделять поиск и коммерческую доступность; отсутствие на складе не означает, что лот нерелевантен.
- Проверка «золотого набора» размеченных лотов до публикации новых словарных правил; откат версий.
- Управлять частотой обращения к сайтам, соблюдать условия использования и robots; никакого обхода защиты.

## Панель
Разделы: Сводка; Источники тендеров; Поставщики; Каталоги; Товары; Марки/модели; Аналоги; Поисковые правила; На проверке; Лоты; Качество поиска; Настройки.
Основной UX: «Добавить поставщика» -> ссылка/файл -> предварительный разбор -> кандидаты -> одобрить -> запуск переиндексации и сравнение выдачи -> публикация.

## VPS
Python/FastAPI + PostgreSQL (FTS, pg_trgm, pgvector) + Redis queue + worker(s) + Aiogram bot + React admin + Docker Compose + nginx/Caddy TLS + ежедневные бэкапы. Секреты в env/secret manager, не в Git. По умолчанию весь каталог/прайсы хранятся в БД/закрытом хранилище на VPS, а не в публичном репозитории.

## Порядок внедрения
1. Основа проекта, миграции, аутентификация панели, сущности и импорт CSV/XLSX.
2. Разбор PDF и подключение сайтов поставщиков с ручным подтверждением кандидатов.
3. Поисковое ядро и тестовый корпус лотов.
4. Адаптеры закупочных площадок и единая база.
5. Telegram, обратная связь и аналитика.
6. Gemini и семантический подбор с измерением precision/recall.
