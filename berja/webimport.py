"""Single public HTTPS page, pinned DNS, no redirects, robots.txt respected."""
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
import http.client
import socket
import ssl
import ipaddress
import json
import time
import re

from berja.importers import Draft, ImportProblem, cell
from berja.diagnostics import DiagnosticProblem, network_problem

AGENT='BERJA-Catalog/0.1'
LIMIT=2*1024*1024

def public_url(url):
    try:
        u=urlsplit(url)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.port not in (443,None) or u.fragment:
            raise ValueError()
        if len(url)>2000 or any(ord(c)<33 for c in url) or '\\' in url:
            raise ValueError()
        return u
    except ValueError:
        raise ImportProblem('Нужен публичный HTTPS URL без логина, порта и фрагмента.')

def public_ips(hostname):
    ips=list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(hostname,443,type=socket.SOCK_STREAM)))
    if not ips or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in ips):
        raise DiagnosticProblem('Внутренние и специальные IP-адреса запрещены.',stage='website',code='UNSAFE_HOST',advice='Укажите публичный HTTPS-сайт.')
    return ips

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ip):
        super().__init__(host,443,timeout=10,context=ssl.create_default_context())
        self.ip=ip
    def connect(self):
        sock=socket.create_connection((self.ip,443),self.timeout)
        try:
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:
            sock.close()
            raise

def fetch(url, types, *, json_body=None):
    # POST is restricted to the two fixed, read-only public procurement lists.
    # No user-supplied host/path or write operation is accepted.
    if json_body is not None:
        etender = url == "https://apietender.uzex.uz/api/common/TradeList"
        xarid = url == "https://xarid-api-prequest.uzex.uz/api/Public/GetLots"
        if etender:
            allowed = (isinstance(json_body,dict) and set(json_body)=={"From","To","TypeId","System_Id"}
                       and all(type(v) is int for v in json_body.values())
                       and json_body["TypeId"] in (1,2) and json_body["System_Id"]==0
                       and 1<=json_body["From"]<=json_body["To"]<=800
                       and json_body["To"]-json_body["From"]<20)
        elif xarid:
            allowed = (isinstance(json_body,dict) and set(json_body)=={"from","to"}
                       and all(type(v) is int for v in json_body.values())
                       and 1<=json_body["from"]<=json_body["to"]<=1800
                       and json_body["to"]-json_body["from"]<300)
        else:
            allowed = False
        if not allowed:
            raise DiagnosticProblem("Недопустимый запрос публичного списка закупок.",stage="tender_source",code="BAD_LIST_REQUEST")
    u=public_url(url)
    try: ips=public_ips(u.hostname)
    except OSError as exc: raise network_problem(exc,"website") from None
    conn=PinnedHTTPS(u.hostname,ips[0])
    limit=10*1024*1024 if any(t in types for t in ("application/pdf","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","application/vnd.ms-excel","text/csv")) else LIMIT
    try:
        target=(u.path or '/')+('?' + u.query if u.query else '')
        headers={'User-Agent':AGENT,'Accept':', '.join(types),'Accept-Encoding':'identity'}
        if u.hostname=='xarid-api-prequest.uzex.uz':
            headers.update({
                'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Accept':'application/json, text/plain, */*',
                'Origin':'https://xarid.uzex.uz',
                'Referer':'https://xarid.uzex.uz/',
            })
        if json_body is None:
            conn.request('GET',target,headers=headers)
        else:
            conn.request('POST',target,body=json.dumps(json_body).encode('utf-8'),
                         headers={**headers,'Content-Type':'application/json'})
        response=conn.getresponse()
        if response.status==404 and 'text/plain' in types:
            return None
        if response.status!=200:
            status=response.status
            advice={401:"Требуется авторизация; закрытые источники не обходятся.",403:"Проверьте разрешение сайта; защита от роботов не обходится.",404:"Проверьте адрес или удалённую страницу.",429:"Сайт ограничил частоту запросов; повторите позже."}.get(status,"Укажите конечный публичный HTTPS-адрес без перенаправления." if 300<=status<400 else "Проверьте доступность сайта и повторите позже.")
            retry=response.getheader('Retry-After','')
            retry_after=int(retry) if status==429 and retry.isdigit() and len(retry)<=7 else None
            raise DiagnosticProblem(f'Сайт вернул HTTP {status}.',stage='website',code='HTTP_'+str(status),http_status=status,advice=advice,retry_after=retry_after)
        if response.getheader('Content-Encoding','identity')!='identity':
            raise DiagnosticProblem('Сайт вернул неподдерживаемое сжатие.',stage='website',code='CONTENT_ENCODING',advice='Нужен ответ без сжатия или отдельный адаптер.')
        if response.headers.get_content_type() not in types:
            raise DiagnosticProblem('Неподходящий формат ответа сайта.',stage='website',code='CONTENT_TYPE',advice='Проверьте, что ссылка ведёт к HTML или поддерживаемому файлу.')
        start=time.monotonic()
        parts=[]
        n=0
        while True:
            chunk=response.read1(65536)
            if not chunk: break
            n+=len(chunk)
            if n>limit:
                raise DiagnosticProblem(f'Ответ превышает лимит {limit//1048576} МБ.',stage='website',code='SIZE_LIMIT',advice='Разделите каталог или выберите отдельные страницы.')
            if time.monotonic()-start>25:
                raise DiagnosticProblem('Сайт слишком медленно передаёт данные.',stage='website',code='READ_TIMEOUT',advice='Повторите позже.')
            parts.append(chunk)
        return b''.join(parts)
    except OSError as exc:
        raise network_problem(exc,'website') from None
    except http.client.HTTPException:
        raise DiagnosticProblem("Некорректный HTTP-ответ сайта.",stage="website",code="HTTP_PROTOCOL",advice="Проверьте доступность сайта и повторите позже.") from None
    finally:
        conn.close()

class Page(HTMLParser):
    VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    OMIT={"script","style","nav","header","footer","aside","noscript","form","address","template"}
    BLOCK_NOISE=re.compile(r"(?<![a-z])(?:navigation|navbar|menu|footer|breadcrumb|cookie-banner|social-links|contact-info|advertisement)(?![a-z])",re.I)
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.capture=False
        self.stack=[]
        self.scripts=[]
        self.text=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="script":
            self.capture=(attrs.get("type") or "").lower()=="application/ld+json"
            if self.capture: self.scripts.append("")
        hidden=(bool(self.stack and self.stack[-1][1]) or tag in self.OMIT
                or attrs.get("aria-hidden")=="true" or "hidden" in attrs
                or bool(self.BLOCK_NOISE.search(" ".join((attrs.get("class") or "",attrs.get("id") or "")))))
        if tag not in self.VOID: self.stack.append((tag,hidden))
    def handle_endtag(self,tag):
        if tag=="script": self.capture=False
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:]
                break
    def handle_data(self,data):
        if self.capture: self.scripts[-1]+=data
        elif not (self.stack and self.stack[-1][1]) and data.strip(): self.text.append(data.strip())

def walk(data,depth=0):
    if depth>35: return
    if isinstance(data,list):
        for value in data: yield from walk(value,depth+1)
    elif isinstance(data,dict):
        kind=data.get('@type',[])
        if kind=='Product' or isinstance(kind,list) and 'Product' in kind:
            yield data
        for value in data.values():
            if isinstance(value,(list,dict)): yield from walk(value,depth+1)

def page_drafts(raw):
    p=Page()
    p.feed(raw.decode('utf-8','replace'))
    count=0
    for script in p.scripts:
        try: data=json.loads(script)
        except (ValueError,RecursionError): continue
        for d in walk(data):
            brand=d.get('brand') or ''
            if isinstance(brand,dict): brand=brand.get('name','')
            payload={k:cell(v) for k,v in {'name':d.get('name'),'brand':brand,'model':d.get('model'),'identifier':d.get('mpn') or d.get('sku'),'description':d.get('description')}.items() if isinstance(v,(str,int,float))}
            if payload.get('name'):
                count+=1
                kind = 'MPN' if d.get('mpn') else 'SKU' if d.get('sku') else ''
                specs = {}
                properties = d.get('additionalProperty', [])
                if isinstance(properties, list):
                    for prop in properties[:30]:
                        if isinstance(prop, dict) and isinstance(prop.get('name'), str) and isinstance(prop.get('value'), (str,int,float)):
                            specs[cell(prop['name'])[:100]] = cell(prop['value'])[:250]
                yield Draft(f'JSON-LD Product {count}',{**payload,"method":"json-ld","identifier_kind":kind,"specifications":specs,"category_hint":cell(d.get("category")) if isinstance(d.get("category"),str) else ""},payload)
    if not count:
        text=' '.join(p.text)
        if not text: raise DiagnosticProblem('Страница без доступного HTML-текста.',stage='parse',code='NO_TEXT',advice='Возможно, каталог загружается JavaScript. Нужен публичный API, файл или адаптер.')
        for i in range(0,len(text),3600):
            yield Draft(f'HTML фрагмент {i//3600+1}',{'text':text[i:i+4000]},{})

def website_bytes(url):
    u=public_url(url)
    root='https://'+u.netloc
    policy=fetch(root+'/robots.txt',('text/plain',))
    if policy is not None:
        rp=RobotFileParser()
        rp.parse(policy.decode('utf-8','replace').splitlines())
        if not rp.can_fetch(AGENT,url): raise ImportProblem('robots.txt запрещает получение страницы.')
        delay=rp.crawl_delay(AGENT) or rp.crawl_delay('*') or 0
        rate=rp.request_rate(AGENT) or rp.request_rate('*')
        if rate: delay=max(delay,rate.seconds/max(rate.requests,1))
        if delay>30: raise ImportProblem('Интервал robots.txt требует отдельного расписания.')
        time.sleep(max(1,delay))
    return fetch(url,('text/html','application/xhtml+xml'))
