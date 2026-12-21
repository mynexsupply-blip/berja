from unittest.mock import patch
import pytest
from berja import gemini

def test_fallback_only_once():
    config={"key":"test","model":"gemini-2.5-flash"}
    metrics={}
    missing=gemini.GeminiProblem("missing",code="MODEL_NOT_FOUND")
    with patch("berja.gemini._generate_once",side_effect=[missing,[]]) as run, patch("berja.ai_settings.models",return_value={"ok":True,"models":["gemini-3.5-flash-lite","gemini-9-flash-preview","gemini-2.5-flash"]}):
        assert gemini.generate(config,"test",metrics)==[]
        assert run.call_count==2
        assert run.call_args.args[0]["model"]=="gemini-3.5-flash-lite"
        assert config["model"]=="gemini-2.5-flash"
        assert metrics["model_fallbacks"]==1

@pytest.mark.parametrize("code",["RESOURCE_EXHAUSTED","UNAUTHORIZED","PERMISSION_DENIED"])
def test_no_fallback_for_quota_or_auth(code):
    with patch("berja.gemini._generate_once",side_effect=gemini.GeminiProblem("error",code=code)), patch("berja.gemini.fallback_model") as fallback:
        with pytest.raises(gemini.GeminiProblem):
            gemini.generate({"key":"test","model":"gemini-2.5-flash"},"test")
        fallback.assert_not_called()
