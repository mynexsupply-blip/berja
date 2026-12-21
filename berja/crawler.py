"""Bounded same-origin catalog and public document discovery."""
from collections import deque
from html.parser import HTMLParser
from urllib.parse import urljoin, urldefrag, parse_qsl
from defusedxml import ElementTree
from urllib.robotparser import RobotFileParser
import re
import time
from berja.webimport import fetch, public_url, AGENT
from berja.importers import ImportProblem
from berja.diagnostics import DiagnosticProblem, network_problem, safe_url

MIME={
    "pdf":("application/pdf","application/octet-stream"),
    "xlsx":("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","application/octet-stream"),
    "xls":("application/vnd.ms-excel","application/octet-stream"),
    "csv":("text/csv","application/csv","application/octet-stream"),
}
def document_kind(url):
    try:
        ext=public_url(url).path.rsplit(".",1)[-1].lower()
        return ext if ext in MIME else ""
    except ImportProblem: return ""

def verify_document(kind,raw):
    if (kind=="pdf" and not raw[:1024].lstrip().startswith(b"%PDF")) or (kind=="xlsx" and not raw.startswith(b"PK")) or (kind=="xls" and not raw.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))):
        raise DiagnosticProblem("Ссылка на каталог вернула файл другого формата.",stage="document",code="FILE_SIGNATURE",advice="Проверьте ссылку на оригинальный каталог.")

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=[]
    def handle_starttag(self, tag, attrs):
        if tag=="a" and len(self.links)<2000:
            href=dict(attrs).get("href")
            if href: self.links.append(href)

CATALOG=r"product|catalog|equipment|machine|technic|model|brochure|katalog|texnika|продук|каталог|ассортимент"
def discover(base, raw, include_documents=False):
    parser=Links()
    parser.feed(raw.decode("utf-8","replace"))
    origin=public_url(base).hostname
    result=set()
    for href in parser.links:
        try:
            url=urldefrag(urljoin(base,href))[0]
            u=public_url(url)
            if u.hostname!=origin: continue
            # Only known non-sensitive category/pagination query parameters, no arbitrary URLs.
            if u.query:
                params=parse_qsl(u.query,keep_blank_values=False,max_num_fields=4)
                if not params or any(k not in ("page","p","category","offset") or not re.fullmatch(r"[A-Za-z0-9_-]{1,60}",v) for k,v in params): continue
                if not re.search(CATALOG,u.path,re.I): continue
            if document_kind(url):
                if include_documents and not u.query: result.add(url)
                continue
            if re.search(r"\.(zip|jpg|png|gif|svg|docx?|mp4|webp|css|js)$",u.path,re.I): continue
            if re.search(r"/(login|logout|cart|checkout|account|admin|api|search|privacy|contact|contacts|about|news|blog|career|careers|press|support|novosti|kontakty|leasing|projects)(/|$)",u.path,re.I): continue
            result.add(url)
        except (ValueError,ImportProblem): continue
    return sorted(result,key=lambda u:(not bool(re.search(CATALOG,u,re.I)),bool(document_kind(u)),u))

def sitemap_links(rp,origin,delay,note,deadline):
    """Discover catalogue paths from advertised XML sitemaps, not from guesses."""
    maps=deque(rp.site_maps() or [])
    visited=set()
    result=set()
    while maps and len(visited)<3 and time.monotonic()<deadline:
        url=maps.popleft()
        try:
            u=public_url(url)
            if u.hostname!=origin or u.query:
                # Scope is the source's exact hostname, no implicit cross-host trust.
                continue
            if url in visited or not rp.can_fetch(AGENT,url): continue
            visited.add(url)
            time.sleep(delay)
            data=fetch(url,("application/xml","text/xml"))
            tree=ElementTree.fromstring(data)
            root=tree.tag.rsplit("}",1)[-1]
            for node in list(tree)[:2000]:
                for child in node:
                    if child.tag.rsplit("}",1)[-1]!="loc" or not child.text: continue
                    loc=child.text.strip()
                    try: target=public_url(loc)
                    except ImportProblem: continue
                    if target.hostname!=origin or target.query: continue
                    if root=="sitemapindex":
                        if re.search(CATALOG,loc,re.I): maps.append(loc)
                    elif root=="urlset" and (document_kind(loc) or re.search(CATALOG,target.path,re.I)):
                        if not re.search(r"/(?:admin|api|login|account|cart)(/|$)",target.path,re.I):
                            result.add(loc)
        except Exception as exc:
            problem=exc if isinstance(exc,DiagnosticProblem) else DiagnosticProblem("Не удалось прочитать карту сайта.",stage="website",code="SITEMAP_ERROR",advice="Обход продолжится по публичным ссылкам.")
            note(url,problem,"warning")
    return sorted(result)[:100]

def crawl(start, max_pages=100):
    u=public_url(start)
    root="https://"+u.netloc
    try: policy=fetch(root+"/robots.txt",("text/plain",))
    except DiagnosticProblem as exc:
        raise DiagnosticProblem("Не удалось проверить robots.txt: "+str(exc),stage="website",code="ROBOTS_UNAVAILABLE",http_status=exc.http_status,advice="BERJA не обходит сайт, пока правила доступа недоступны.") from None
    rp=RobotFileParser()
    rp.parse((policy or b"").decode("utf-8","replace").splitlines())
    delay=max(1,rp.crawl_delay(AGENT) or rp.crawl_delay("*") or 0)
    rate=rp.request_rate(AGENT) or rp.request_rate("*")
    if rate: delay=max(delay,rate.seconds/max(rate.requests,1))
    if delay>30: raise DiagnosticProblem("Интервал robots.txt слишком велик.",stage="website",code="ROBOTS_DELAY",advice="Требуется отдельное расписание.")
    max_pages=max(1,min(100,max_pages))
    total_bytes=0
    queue=deque([(start,0)])
    queued={start}
    seen=set()
    pages=[]
    errors=[]
    doc_attempts=0
    deadline=time.monotonic()+600
    def note(url,problem,severity="error"):
        errors.append({**problem.event(),"url":safe_url(url),"severity":severity})
    while queue and len(seen)<max_pages and time.monotonic()<deadline:
        url,depth=queue.popleft()
        if url in seen: continue
        seen.add(url)
        if not rp.can_fetch(AGENT,url):
            problem=DiagnosticProblem("robots.txt запрещает получение URL.",stage="website",code="ROBOTS_BLOCKED",advice="BERJA не обходит ограничения сайта.")
            if url==start: raise problem
            note(url,problem,"warning")
            continue
        kind=document_kind(url)
        if kind:
            if doc_attempts>=10:
                note(url,DiagnosticProblem("Достигнут лимит 10 файлов за запуск.",stage="document",code="DOCUMENT_LIMIT",advice="Добавьте файл отдельным источником."),"warning")
                continue
            doc_attempts+=1
        time.sleep(delay)
        try:
            raw=fetch(url,MIME[kind] if kind else ("text/html","application/xhtml+xml"))
            if kind: verify_document(kind,raw)
        except (ImportProblem,OSError) as exc:
            problem=exc if isinstance(exc,DiagnosticProblem) else network_problem(exc,"website") if isinstance(exc,OSError) else DiagnosticProblem(str(exc),stage="website")
            if url==start: raise problem from None
            note(url,problem)
            # Stop on rate limit rather than continue hammering the source.
            if problem.http_status==429: return pages,errors,True
            continue
        total_bytes+=len(raw)
        if total_bytes>32*1024*1024:
            note(url,DiagnosticProblem("Снимок превышает суммарный лимит 32 МБ.",stage="website",code="SNAPSHOT_LIMIT",advice="Запустите отдельные разделы каталога."),"warning")
            return pages,errors,True
        pages.append((url,raw))
        if not kind and depth<3:
            links=discover(url,raw,include_documents=True)
            if url==start:
                links=list(dict.fromkeys(links+sitemap_links(rp,u.hostname,delay,note,deadline)))
                links.sort(key=lambda link:(not bool(re.search(CATALOG,link,re.I)),bool(document_kind(link)),link))
            for link in links[:200]:
                if link not in queued and len(queued)<500:
                    queued.add(link)
                    queue.append((link,depth+1))
    if queue:
        code="CRAWL_TIMEOUT" if time.monotonic()>=deadline else "PAGE_LIMIT"
        note(start,DiagnosticProblem("Обход остановлен: достигнут лимит времени или URL.",stage="website",code=code,advice="Запустите конкретный раздел отдельно."),"warning")
    return pages,errors,bool(queue)
