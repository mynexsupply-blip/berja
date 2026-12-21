"""Private runtime settings shared by web and worker via a VPS-only volume."""
import json
import os
import re
import tempfile
from pathlib import Path
import urllib.request
import urllib.error

def config_path():
    return Path(os.getenv("BERJA_SETTINGS_DIR","/var/lib/berja-settings"))/"gemini.json"

def load():
    try:
        return json.loads(config_path().read_text())
    except FileNotFoundError:
        return {"key":os.getenv("GEMINI_API_KEY",""),"model":os.getenv("GEMINI_MODEL","gemini-2.5-flash"),"enabled":os.getenv("GEMINI_PUBLIC_WEB_ENABLED","0")=="1"}

def public(config):
    return {"configured":bool(config["key"]),"model":config["model"],"enabled":config["enabled"]}

def save(key,model,enabled,clear=False):
    if not re.fullmatch(r"gemini-[a-zA-Z0-9.-]{1,100}",model):
        raise ValueError("Некорректное название модели Gemini.")
    if key and (not key.isascii() or any(ord(c)<33 or ord(c)>126 for c in key)):
        raise ValueError("Ключ содержит пробелы или недопустимые символы.")
    config={"key":"" if clear else key or load()["key"],"model":model,"enabled":enabled and not clear}
    if config["enabled"] and not config["key"]:
        raise ValueError("Введите API-ключ.")
    path=config_path()
    fd,name=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(config,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name): os.unlink(name)
    return public(config)

def check():
    try: config=load()
    except (ValueError,OSError):
        return {"ok":False,"code":"SETTINGS_ERROR","message":"Не удалось прочитать настройки Gemini.","advice":"Проверьте файл настроек на сервере."}
    if not config["key"]: return {"ok":False,"message":"Сначала сохраните API-ключ."}
    model=config["model"]
    if not re.fullmatch(r"gemini-[a-zA-Z0-9.-]{1,100}",model):
        return {"ok":False,"message":"Некорректная модель."}
    req=urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/"+model,headers={"x-goog-api-key":config["key"]})
    try:
        with urllib.request.urlopen(req,timeout=10) as response:
            data=json.loads(response.read(65536))
        ok="generateContent" in data.get("supportedGenerationMethods",[])
        return {"ok":ok,"message":"Ключ и модель доступны." if ok else "Модель не поддерживает генерацию."}
    except urllib.error.HTTPError as exc:
        from berja.gemini import http_problem
        return {"ok":False,**http_problem(exc).event()}
    except Exception as exc:
        from berja.diagnostics import network_problem
        return {"ok":False,**network_problem(exc,"gemini").event()}

def models(key=""):
    key=key.strip() or load()["key"]
    if not key or not key.isascii() or any(ord(c)<33 or ord(c)>126 for c in key):
        return {"ok":False,"message":"Введите корректный API-ключ без пробелов.","models":[]}
    from urllib.parse import urlencode
    names=set()
    token=""
    try:
        for _ in range(10):
            query=urlencode({"pageSize":100,**({"pageToken":token} if token else {})})
            req=urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?"+query,headers={"x-goog-api-key":key})
            with urllib.request.urlopen(req,timeout=10) as response:
                data=json.loads(response.read(1048576))
            for item in data.get("models",[]):
                name=item.get("name","").removeprefix("models/")
                if re.fullmatch(r"gemini-[a-zA-Z0-9.-]{1,100}",name) and "generateContent" in item.get("supportedGenerationMethods",[]):
                    names.add(name)
            token=data.get("nextPageToken","")
            if not token: break
        return {"ok":bool(names),"models":sorted(names),"message":"Модели получены." if names else "Нет доступных моделей генерации."}
    except urllib.error.HTTPError as exc:
        from berja.gemini import http_problem
        return {"ok":False,"models":[],**http_problem(exc).event()}
    except Exception as exc:
        from berja.diagnostics import network_problem
        return {"ok":False,"models":[],**network_problem(exc,"gemini").event()}
