"""Persisted import settings and conservative, deterministic relevance checks."""
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from berja.db import jsonb

# Ordered: specialized categories win over general equipment categories.
RULES = {
    "Буровые станки DTH": r"\bdth\b|down.the.hole|погружн\w* пневмоудар|пневмоударн\w* буров\w* стан",
    "Буровые станки RC": r"\brc\b|reverse circulation|обратн\w* циркуляц",
    "Буровой инструмент": r"буров\w* (?:инструмент|штанг|корон|долот)|пневмоударник|drill (?:bit|rod|tool|pipe)|rock drill|hammer bit|dth hammer|rc hammer|tricone|钻头|钻杆",
    "Компрессорное оборудование": r"компрессор|compressor|kompressor|压缩机",
    "Гидравлика и пневматика": r"гидравл|пневмоцилиндр|гидронасос|гидроцилиндр|hydraulic|pneumatic|gidravl|液压",
    "Двигатели и трансмиссии": r"двигател|трансмисс|редуктор|коробк\w* передач|\bengine\b|transmission|gearbox|发动机",
    "Расходные материалы": r"фильтр|смазк|масл\w* (?:мотор|гидравл)|\bfilter\b|lubricant|grease|coolant|filtr|滤芯",
    "Запасные части и комплектующие": r"запчаст|запасн\w* част|комплектующ|подшипник|сальник|уплотнен|spare part|replacement part|bearing|gasket|seal kit|ehtiyot qism|配件",
    "Горная и карьерная техника": r"карьер|горнодобы|горн\w* техник|дробил|шахтн|mining|quarry|haul truck|crusher|矿山",
    "Строительная спецтехника": r"экскаватор|бульдозер|погрузчик|самосвал|автокран|(?:вседорожн\w*|гусеничн\w*|башенн\w*)\s+кран|грейдер|дорожн\w* каток|бетононасос|бетонн\w* насос|бетон[о]?смесител|буров\w* (?:стан|установк)|excavator|bulldozer|loader|dump truck|crane|grader|road roller|concrete (?:pump|mixer)|drill(?:ing)? rig|ekskavator|yuklagich|挖掘机",
}
CATEGORIES = (
    "Горная и карьерная техника", "Строительная спецтехника",
    "Запасные части и комплектующие", "Буровые станки DTH", "Буровые станки RC",
    "Буровой инструмент", "Компрессорное оборудование", "Гидравлика и пневматика",
    "Двигатели и трансмиссии", "Расходные материалы",
)
DEFAULT_INSTRUCTION = ("Извлекай только реальные товары промышленного назначения, модели оборудования, "
    "артикулы запчастей и технические характеристики. Игнорируй рекламные тексты, контакты, "
    "меню, новости и информацию о компании. Не придумывай данные. Сохраняй ссылку на первоисточник.")
class ImportPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["auto", "manual"] = "auto"
    categories: list[str] = Field(default_factory=lambda: list(CATEGORIES), min_length=1, max_length=10)
    max_pages: int = Field(default=100, ge=1, le=100)
    instruction: str = Field(default=DEFAULT_INSTRUCTION, min_length=1, max_length=4000)

    @field_validator("categories")
    @classmethod
    def known_categories(cls, value):
        if len(set(value)) != len(value) or any(x not in CATEGORIES for x in value):
            raise ValueError("Выберите уникальные категории из списка.")
        return value

def load_policy(conn):
    row = conn.execute("SELECT config FROM import_policy WHERE id=1").fetchone()
    return ImportPolicy.model_validate(row["config"] if row else {})

def save_policy(conn, policy):
    conn.execute("""INSERT INTO import_policy(id,config) VALUES(1,%s)
       ON CONFLICT(id) DO UPDATE SET config=excluded.config""", (jsonb(policy.model_dump()),))

NOISE = re.compile(r"^(?:главная|о компании|контакты|новости|каталог|продукция|меню|home|about us|contact(?: us)?|news|products|catalog(?:ue)?|menu|privacy policy|read more|learn more|all rights reserved|прайс.лист|copyright)(?:\s|$|[.!:])", re.I)
NOT_PRODUCT = re.compile(r"\b(?:repair service|rental service|vacancy|job opening|training course|financing|warranty service)\b|услуги|ваканси|аренда|ремонт (?:и|оборудования)|обучение", re.I)

def category_for(name):
    if not name or len(name) > 500 or NOISE.search(name.strip()) or NOT_PRODUCT.search(name):
        return None
    # Component nouns beat equipment merely mentioned as compatibility;
    # a hydraulic excavator itself is equipment, not a hydraulic component.
    components=(
        ("Расходные материалы",r"фильтр|\bfilter\b|смазк|lubricant|grease|фильтрующ"),
        ("Двигатели и трансмиссии",r"двигател|трансмисс|редуктор|\bengine\b|gearbox|transmission"),
        ("Гидравлика и пневматика",r"гидронасос|гидроцилиндр|гидромотор|гидрораспределител|(?:гидравл\w*|пневмат\w*)\s+(?:насос|цилиндр|клапан|шланг|мотор)|(?:hydraulic|pneumatic)\s+(?:pump|cylinder|valve|motor|hose)"),
        ("Запасные части и комплектующие",r"подшипник|уплотнен|сальник|bearing|gasket|seal kit|spare part|replacement part|запчаст"),
    )
    for category,pattern in components:
        if re.search(pattern,name,re.I):
            return category
    # DTH/RC tools are not rigs.
    if re.search(RULES["Буровой инструмент"], name, re.I):
        return "Буровой инструмент"
    if re.search(RULES["Горная и карьерная техника"],name,re.I): return "Горная и карьерная техника"
    if re.search(RULES["Строительная спецтехника"],name,re.I) and not re.search(r"\bdth\b|\brc\b|reverse circulation|down.the.hole",name,re.I): return "Строительная спецтехника"
    for category, pattern in RULES.items():
        if re.search(pattern, name, re.I):
            if category in ("Буровые станки DTH", "Буровые станки RC") and not re.search(r"станок|станки|буров|\brig\b|drill(?:ing)? machine|drill(?:ing)? rig", name, re.I):
                continue
            return category
    return None

def category_for_record(name, raw):
    """A model-only title can enter review if the same product evidence names its category."""
    category=category_for(name)
    if category or not plausible_code(name) or NOISE.search(name) or NOT_PRODUCT.search(name):
        return category
    if raw.get("method")=="json-ld":
        context=raw.get("category_hint","") or raw.get("description","")
    elif raw.get("method")=="gemini":
        context=raw.get("quote","")
    else:
        return None
    return category_for(context) if isinstance(context,str) and len(context)<=500 else None

def relevant_text(text):
    return any(re.search(pattern, text, re.I) for pattern in RULES.values())

def exact(value):
    return " ".join(str(value or "").casefold().split())

def plausible_code(value):
    # Reject generic/short tokens, phone-like values and URLs.
    return (isinstance(value, str) and 3 <= len(value) <= 100
            and bool(re.fullmatch(r"[\w./ -]+", value))
            and any(c.isdigit() for c in value)
            and not re.fullmatch(r"\d{2,4}[- ]\d{3}[- ]\d{3,4}", value))
