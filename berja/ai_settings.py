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
        raise ValueError("invalid model")
    if key and not re.fullmatch(r"[A-Za-z0-9_-]{20,200}",key):
        raise ValueError("invalid key")
    config={"key":"" if clear else key or load()["key"],"model":model,"enabled":enabled and not clear}
    if config["enabled"] and not config["key"]:
        raise ValueError("missing key")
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
    config=load()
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
        return {"ok":False,"message":"Google API вернул HTTP "+str(exc.code)+". Проверьте ключ, модель и доступ."}
    except Exception:
        return {"ok":False,"message":"Не удалось связаться с Google API."}
