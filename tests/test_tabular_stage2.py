from berja.importers import tabular

def test_preamble_and_repeated_header():
    rows=[["Прайс-лист"],[],["Артикул","Наименование","Цена"],["001-2","Фильтр","100"],["Артикул","Наименование","Цена"],["003","Насос","200"]]
    drafts=list(tabular(rows,"Лист"))
    assert drafts[0].payload=={}
    assert drafts[1].payload=={"identifier":"001-2","name":"Фильтр","price":"100"}
    assert drafts[2].locator=="Лист, строка 6"

def test_unknown_layout_preserves_rows():
    drafts=list(tabular([["ABC","XYZ"],["123","456"]],"Лист"))
    assert len(drafts)==2
    assert all(not d.payload for d in drafts)

def test_english_part_number():
    drafts=list(tabular([["Part No.","Item Description"],["0001","Pump"]],"Sheet"))
    assert drafts[0].payload=={"identifier":"0001","name":"Pump"}
