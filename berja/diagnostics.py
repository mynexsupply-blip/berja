"""Bounded, secret-safe diagnostics for an import report."""
from urllib.parse import urlsplit, urlunsplit
import socket
import ssl
from berja.importers import ImportProblem

class DiagnosticProblem(ImportProblem):
    def __init__(self, message, *, stage="import", code="IMPORT_ERROR", advice="", http_status=None,
                 retry_after=None, fatal=False, details=None):
        super().__init__(message)
        self.stage=stage
        self.code=code
        self.advice=advice
        self.http_status=http_status
        self.retry_after=retry_after
        self.fatal=fatal
        self.details=details or {}

    def event(self):
        out={"stage":self.stage,"code":self.code,"message":str(self),"advice":self.advice}
        if self.http_status is not None: out["http_status"]=self.http_status
        if self.retry_after is not None: out["retry_after_seconds"]=self.retry_after
        if self.details: out["details"]=self.details
        return out

def safe_url(url):
    # Do not store tokenized query strings in diagnostic events.
    try:
        u=urlsplit(url)
        if u.scheme=="https" and u.hostname and not u.username and not u.password:
            return urlunsplit(("https",u.hostname,u.path[:1000],"",""))
    except (ValueError,TypeError): pass
    return ""

def event(report, problem, url="", locator="", severity="error"):
    events=report.setdefault("events",[])
    if len(events)>=500:
        report["events_omitted"]=report.get("events_omitted",0)+1
        return
    data=problem.event() if isinstance(problem,DiagnosticProblem) else {
        "stage":"import","code":"IMPORT_ERROR","message":str(problem) if isinstance(problem,ImportProblem) else "Ошибка обработки: "+type(problem).__name__,
        "advice":"Проверьте источник и повторите обработку."}
    events.append({**data,"severity":severity,"url":safe_url(url),"locator":locator[:250]})

def network_problem(exc, stage):
    reason=getattr(exc,"reason",exc)
    if isinstance(reason,ssl.SSLError):
        code,message,advice="TLS_ERROR","Ошибка TLS-сертификата или защищённого соединения.","Проверьте сертификат, время сервера и доверенные CA."
    elif isinstance(reason,socket.gaierror):
        code,message,advice="DNS_ERROR","Не удалось разрешить имя хоста.","Проверьте DNS и доступ VPS к интернету."
    elif isinstance(reason,TimeoutError):
        code,message,advice="TIMEOUT","Истекло время ожидания ответа.","Повторите позже; проверьте доступность и скорость соединения."
    else:
        code,message,advice="NETWORK_ERROR","Не удалось установить соединение.","Проверьте сеть VPS, DNS и доступ к сервису."
    return DiagnosticProblem(message,stage=stage,code=code,advice=advice)
