from berja.search_dictionary import match

def test_boundaries():
    terms=[{"term":"CAT","weight":35},{"term":"DTH hammer","weight":55}]
    assert match("catalogue",terms)==[]
    assert match("Supply DTH-hammer",terms)==[terms[1]]
