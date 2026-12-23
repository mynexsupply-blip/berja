"""BERJA tender vocabulary and business-scope rules from the approved product brief.

Terms are search evidence, not proof of exact fit. Keep aliases explicit and
preserve source text; do not infer models, part numbers, or compatibility.
"""

PROCUREMENT_GROUPS = {
    "Навесное оборудование экскаваторов": [
        "excavator bucket", "excavator buckets", "heavy duty bucket", "rock bucket",
        "ripper bucket", "crusher bucket", "hydraulic breaker", "hydraulic hammer",
        "quick coupler", "quick hitch", "hydraulic shear", "hydraulic auger",
        "vibratory pile driver", "vibro hammer", "rotary cutter", "milling head",
        "excavator grapple", "material grapple", "scrap magnet", "excavator electromagnet",
        "vibratory compactor", "vibratory rammer",
        "ковш экскаватора", "ковши экскаватора", "усиленный ковш", "скальный ковш",
        "рыхлительный ковш", "ковш рыхлитель", "дробильный ковш", "гидромолот",
        "гидравлический молот", "быстросъемное устройство", "быстросъем",
        "быстросъемный адаптер", "гидроножницы", "гидробур", "вибропогружатель",
        "вибромолот", "роторная фреза", "фреза на экскаватор", "грейфер",
        "электромагнит для экскаватора", "вибротрамбовка",
        "ekskavator kovshi", "kuchaytirilgan kovsh", "tosh kovsh", "maydalovchi kovsh",
        "gidromolot", "tez ulanadigan moslama", "gidravlik qaychi", "gidrobur",
        "vibrozaboyka", "rotor freza", "greyfer", "elektromagnit", "vibrotrambovka",
    ],
    "Дробильно-сортировочное оборудование": [
        "crushing and screening equipment", "crushing plant", "crusher", "crushers",
        "screening plant", "vibrating screen", "vibratory screen", "vibrating feeder",
        "vibratory feeder", "belt conveyor", "crushing screening equipment",
        "дробильно-сортировочное оборудование", "дробильно сортировочный комплекс",
        "дробилка", "дробилки", "дробильная установка", "грохот", "грохоты",
        "вибрационный питатель", "вибропитатель", "конвейер",
        "maydalash saralash uskunasi", "maydalagich", "elak", "vibratsion oziqlantirgich",
        "konveyer",
    ],
    "Бетонные смесительные установки": [
        "concrete batching plant", "concrete batching plants", "batching plant",
        "concrete mixing plant", "concrete mixer plant", "бетоносмесительный узел",
        "бетоносмесительные узлы", "бетоносмесительная установка",
        "бетоносмесительные установки", "бетонный завод", "БСУ",
        "beton aralashtirish uzeli", "beton qorishmasi qurilmasi", "beton zavodi",
    ],
    "Промышленные компрессоры": [
        "industrial compressor", "industrial air compressor", "screw compressor",
        "centrifugal compressor", "rotary compressor", "rotary screw compressor",
        "винтовой компрессор", "центробежный компрессор", "роторный компрессор",
        "промышленный компрессор", "промышленные компрессоры",
        "sanoat kompressori", "markazdan qochma kompressor", "vintli kompressor",
    ],
    "Подземное буровое и проходческое оборудование": [
        "underground drilling rig", "underground drill rig", "underground mining equipment",
        "underground drilling machine", "roadheader", "tunneling machine", "tunnel boring machine",
        "подземная буровая установка", "подземные буровые установки",
        "подземная проходческая машина", "проходческая машина", "проходческие машины",
        "тоннелепроходческий комплекс", "подземное буровое оборудование",
        "yer osti burg'ilash qurilmasi", "yerosti burg'ulash uskunasi",
        "konchilik o'tish mashinasi",
    ],
    "Буровые установки DTH и RC": [
        "DTH drilling rig", "down the hole drilling rig", "RC drilling rig",
        "reverse circulation drilling rig", "DTH rig", "RC rig",
        "буровая установка DTH", "буровые установки DTH", "буровая установка RC",
        "буровые установки RC", "станок обратной циркуляции",
        "DTH burg'ilash qurilmasi", "RC burg'ilash qurilmasi",
    ],
    "Буровой инструмент DTH и RC": [
        "DTH hammer", "down the hole hammer", "RC hammer", "drill rods", "drill rod",
        "drill bits", "drill bit", "drill pipe adapter", "буровой инструмент",
        "буровая штанга", "буровые штанги", "буровая коронка", "буровые коронки",
        "переходник буровой", "переходники буровые", "пневмоударник", "пневмоударники",
        "штанги DTH", "коронки DTH", "burg'ilash shtangasi",
        "burg'ilash koronkalari", "burg'ilash adapteri",
    ],
    "Запчасти и изнашиваемые детали спецтехники": [
        "bucket teeth", "bucket tooth adapter", "bucket adapters", "bucket pins",
        "bucket bushings", "side cutters for bucket", "grader blade", "dozer blade",
        "cutting edge", "track chain", "track sprocket", "idler wheel", "track roller",
        "bucket teeth and adapters",
        "зубья ковша", "зуб ковша", "адаптер зуба ковша", "адаптеры зубьев",
        "пальцы ковша", "втулки ковша", "боковые ножи ковша", "бокорезы ковша",
        "нож отвала", "ножи отвала", "отвал бульдозера", "отвалы бульдозера",
        "нож грейдера", "ножи грейдера", "гусеничная цепь", "гусеничные цепи",
        "звездочка гусеничная", "направляющее колесо", "опорный каток",
        "zangli yurish qismi", "tayanch g'altak", "tishli kovsh", "kovsh adapteri",
        "ekskavator vtulkasi", "ekskavator barmog'i", "buldozer ag'dargichi",
        "greyder pichog'i",
    ],
    "Гидравлика спецтехники": [
        "hydraulic pump", "hydraulic cylinder", "hydraulic motor", "hydraulic valve",
        "hydraulic parts", "гидронасос", "гидроцилиндр", "гидромотор",
        "гидрораспределитель", "гидравлические запасные части",
        "gidravlik nasos", "gidravlik silindr", "gidravlik taqsimlagich",
    ],
}

BRAND_VARIANTS = {
    "SANY": ("SANY",),
    "LiuGong": ("LiuGong", "Liu Gong", "Liugong", "LuiGong"),
    "ZEGA": ("ZEGA", "Zega"),
}

# Repair is omitted until the owner resolves the compressor-repair exception.
RENTAL_TERMS = (
    "аренда", "аренды", "аренду", "аренде", "арендой", "аренда спецтехники",
    "услуга экскаватора", "экскаватор хизмати", "услуга бульдозера",
    "механизм хизматини кўрсатиш", "ijara", "ijaraga", "yollash", "ijara asosida",
    "texnika ijarasi", "rent", "rental", "rental service", "equipment hire",
    "excavator hire", "equipment for works",
)
OUT_OF_SCOPE_TERMS = (
    "легковой автомобиль", "легковые автомобили", "легковой авто", "passenger car",
    "passenger cars", "yengil avtomobil", "yengil avtomobillar",
    "сельхозтехника", "сельскохозяйственная техника", "сельхозмашина", "трактор",
    "agricultural machinery", "agricultural equipment", "farm machinery", "tractor",
    "qishloq xo'jaligi texnikasi", "qishloq xo'jaligi mashinasi",
    "шины", "покрышки", "автошины", "tire", "tires", "tyre", "tyres", "shina",
    "гсм", "горюче-смазочные материалы", "дизельное топливо", "бензин",
    "fuel supply", "fuel procurement", "diesel fuel", "gasoline", "lubricants",
    "yoqilg'i yetkazib berish", "yoqilg'i mahsulotlari",
)
SIDE_CUTTER_TERMS = ("бокорез", "бокорезы", "side cutter", "side cutters")
SIDE_CUTTER_CONTEXT = (
    "ковш", "ковша", "ковше", "отвал", "отвала", "экскаватор", "экскаватора",
    "bucket", "excavator", "blade",
)
