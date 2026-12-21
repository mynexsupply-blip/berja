from unittest.mock import patch
from berja.auto_import import eligibility
from berja.import_policy import ImportPolicy, category_for, CATEGORIES
from berja.importers import Draft
from berja.webimport import page_drafts
from berja.worker import web_drafts
from berja.gemini import GeminiProblem, validate

def test_default_policy():
    policy=ImportPolicy()
    assert policy.mode=="auto"
    assert policy.max_pages==100
    assert set(policy.categories)==set(CATEGORIES)
    assert category_for("DTH drilling rig X100")=="Буровые станки DTH"
    assert category_for("RC drilling rig X200")=="Буровые станки RC"
    assert category_for("DTH drill bit")=="Буровой инструмент"
    assert category_for("Hydraulic cylinder")=="Гидравлика и пневматика"
    assert category_for("Hydraulic excavator")=="Строительная спецтехника"
    assert category_for("Excavator hydraulic pump")=="Гидравлика и пневматика"
    assert category_for("Compressor filter")=="Расходные материалы"
    assert category_for("About us — excavator supplier") is None
    assert category_for("Excavator rental service") is None

def test_navigation_not_sent():
    raw=b"<header>Brand</header><nav>Excavator</nav><main>Our company</main><footer>Hydraulic pump</footer>"
    assert list(page_drafts(raw))[0].raw["text"]=="Our company"

def test_ai_failure_not_a_candidate():
    report=dict.fromkeys(("filtered","ai_skipped","ai_requests","ai_errors","duplicates"),0)
    with patch("berja.worker.enabled",return_value=True),patch("berja.worker.enrich",side_effect=GeminiProblem("API error")):
        assert list(web_drafts([("https://example.org",b"<main>Excavator M100</main>")],ImportPolicy(),report))==[]
    assert report["ai_errors"]==1

def test_auto_requires_label_model_and_brand():
    text="Brand: Demo. Demo M100 excavator. Model: M100."
    d=Draft("page",{"text":text},{})
    item={"name":"Demo M100 excavator","brand":"Demo","model":"M100","quote":text}
    valid=validate(d,[item])[0]
    assert eligibility(valid,category_for(item["name"]))==""
    assert eligibility(Draft("x",{"method":"json-ld"},{"name":"Hydraulic pump","brand":"Demo","model":"M100"}),"Гидравлика и пневматика")
    assert eligibility(Draft("x",{"method":"json-ld","identifier_kind":"MPN"},{"name":"Hydraulic pump","identifier":"A123"}),"Гидравлика и пневматика")

def test_model_only_context_is_reviewable_not_auto():
    text="Model: M100. Excavator. Brand: Demo."
    d=Draft("page",{"text":text},{})
    out=validate(d,[{"name":"M100","model":"M100","brand":"Demo","quote":text}])
    assert len(out)==1
    assert eligibility(out[0],"Строительная спецтехника")
