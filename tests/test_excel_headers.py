from berja.importers import tabular

def test_multilingual_headers_and_specs():
    rows=[["Supplier catalogue"],["零件名称","P/N","品牌","型号","Pressure (bar)"],["DTH hammer","00123","SANDVIK","RH","25"]]
    d=list(tabular(rows,"Parts"))[-1]
    assert d.payload["identifier"]=="00123"
    assert d.payload["brand"]=="SANDVIK"
    assert d.payload["model"]=="RH"
    assert d.payload["description"]=="Pressure (bar): 25"

def test_unknown_columns_not_guessed():
    d=list(tabular([["unrecognized"],["123"]],"Parts"))[-1]
    assert d.payload=={}
