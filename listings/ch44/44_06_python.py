@pytest.mark.parametrize("raw", load_all("fixtures/malformed/*.txt"))
def test_parser_never_raises(raw):
    result = parse_model_output(raw)
    assert isinstance(result, (ParsedOk, ParseFailed))   # never an exception
