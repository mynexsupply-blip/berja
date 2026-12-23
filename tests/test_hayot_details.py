from datetime import timezone
import pytest
from berja.hayot_details import parse_detail
from berja.diagnostics import DiagnosticProblem

ROW={"url":"https://xt-xarid.uz/procedure/123/core","description":"Гидромотор — 4 шт"}
HTML='''<link rel="canonical" href="https://xt-xarid.uz/procedure/123/core">
<label for="name">Наименование:</label><input id="name" value="Гидромотор">
<label for="desc">Описание:</label><textarea id="desc">Гидромотор 1МН 250/160К</textarea>'''

def test_explicit_model_preserves_summary():
    out=parse_detail(HTML,ROW)
    assert out["description"].startswith(ROW["description"])
    assert "Описание: Гидромотор 1МН 250/160К" in out["description"]
    assert out["detail_checked_at"].tzinfo==timezone.utc

@pytest.mark.parametrize("raw",[
    '<div id="app"></div>',
    HTML.replace("/123/core","/456/core"),
    HTML.replace("Гидромотор 1МН 250/160К","{{product.description}}"),
])
def test_incomplete_or_mismatched_detail_is_not_evidence(raw):
    with pytest.raises(DiagnosticProblem):
        parse_detail(raw,ROW)
