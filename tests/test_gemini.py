from berja.importers import Draft
from berja.gemini import validate

def test_grounded_product():
    d=Draft("page",{"text":"SANY SY215 excavator"}, {})
    result=validate(d,[{"name":"excavator","brand":"SANY","model":"SY215","identifier":"invented","quote":"SANY SY215 excavator"}])
    assert result[0].payload=={"name":"excavator","brand":"SANY","model":"SY215"}

def test_reject_unseen_quote():
    d=Draft("page",{"text":"SANY"}, {})
    assert validate(d,[{"name":"excavator","quote":"excavator"}])==[d]
