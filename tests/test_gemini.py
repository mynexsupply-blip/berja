from berja.importers import Draft
from berja.gemini import validate

def test_grounded_product():
    d=Draft("page",{"text":"SANY SY215 excavator"}, {})
    result=validate(d,[{"name":"excavator","brand":"SANY","model":"SY215","quote":"SANY SY215 excavator"}])
    assert result[0].payload=={"name":"excavator","brand":"SANY","model":"SY215"}

def test_reject_unseen_quote():
    d=Draft("page",{"text":"SANY"}, {})
    assert validate(d,[{"name":"excavator","quote":"excavator"}])==[]

def test_hallucinated_identifier_rejected():
    d=Draft("page",{"text":"Brand: Demo. Demo M100 excavator. Model: M100"}, {})
    assert validate(d,[{"name":"Demo M100 excavator","brand":"Demo","model":"M100","identifier":"X123","quote":d.raw["text"]}])==[]

def test_grounded_specs_and_kind():
    d=Draft("page",{"text":"Demo hydraulic pump. Brand: Demo. MPN: P-100. Power: 20 kW."}, {})
    result=validate(d,[{"name":"Demo hydraulic pump","brand":"Demo","identifier":"P-100","identifier_kind":"MPN",
        "quote":d.raw["text"],"specifications":{"Power":"20 kW","Invented":"5"}}])
    assert result[0].raw["identifier_kind"]=="MPN"
    assert result[0].raw["specifications"]=={"Power":"20 kW"}
