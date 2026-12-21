from berja import ai_settings

def test_private_settings(tmp_path,monkeypatch):
    monkeypatch.setenv("BERJA_SETTINGS_DIR",str(tmp_path))
    key="A"*39
    result=ai_settings.save(key,"gemini-2.5-flash",True)
    assert result=={"configured":True,"model":"gemini-2.5-flash","enabled":True}
    assert key not in str(result)
    assert ai_settings.config_path().stat().st_mode & 0o777 == 0o600
    ai_settings.save("","gemini-2.5-flash",False)
    assert ai_settings.load()["key"]==key
    ai_settings.save("","gemini-2.5-flash",False,True)
    assert not ai_settings.load()["key"]
