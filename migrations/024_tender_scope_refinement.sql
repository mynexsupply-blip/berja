-- Editable intent refinements; avoid generic bans on compressors/hydraulics.
INSERT INTO tender_search_rules(rule_type,group_name,term,category,weight,language,reason_code)
VALUES
('exclude','rental','предоставлению спецтехники','',0,'und','excluded_rental'),
('exclude','rental','предоставление спецтехники','',0,'und','excluded_rental'),
('exclude','rental','доставка гусеничного экскаватора на объекты','',0,'und','excluded_rental'),
('exclude','rental','доставка колёсного экскаватора на объекты','',0,'und','excluded_rental'),
('exclude','rental','доставка азотного компрессора на объекты','',0,'und','excluded_rental'),
('exclude','rental','механизм хизматларини кўрсатиш','',0,'und','excluded_rental'),
('exclude','rental','механизмлар ишлатиш','',0,'und','excluded_rental'),
('exclude','rental','механизм хизматларини курсатиш','',0,'und','excluded_rental'),
('exclude','rental','механизмлардан фойдаланиш','',0,'und','excluded_rental'),
('exclude','rental','mexanizm xizmatlarini ko''rsatish','',0,'und','excluded_rental'),
('exclude','rental','maxsus texnika xizmatlari','',0,'und','excluded_rental'),
('exclude','scope','тепловоз','',0,'und','excluded_scope'),
('exclude','scope','тепловоза','',0,'und','excluded_scope'),
('exclude','scope','тепловозов','',0,'und','excluded_scope'),
('exclude','scope','lokomotiv','',0,'und','excluded_scope'),
('exclude','scope','locomotive','',0,'und','excluded_scope'),
('exclude','scope','компрессоров КТ-6','',0,'und','excluded_scope'),
('exclude','scope','компрессор КТ-6','',0,'und','excluded_scope'),
('exclude','scope','KT-6 kompressorlari','',0,'und','excluded_scope'),
('exclude','scope','для автомобилей Damas','',0,'und','excluded_scope'),
('exclude','scope','автомобиля Damas','',0,'und','excluded_scope'),
('exclude','scope','Damas va Labo','',0,'und','excluded_scope')
ON CONFLICT(rule_type,group_name,term) DO NOTHING;
UPDATE tender_ai_policy SET updated_at=now() WHERE id=1;
