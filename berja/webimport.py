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
        raise ImportProblem('Внутренние и специальные IP-адреса запрещены.')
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

def fetch(url, types):
    u=public_url(url)
    ips=public_ips(u.hostname)
    conn=PinnedHTTPS(u.hostname,ips[0])
    try:
        target=(u.path or '/')+('?' + u.query if u.query else '')
        conn.request('GET',target,headers={'User-Agent':AGENT,'Accept':', '.join(types),'Accept-Encoding':'identity'})
        response=conn.getresponse()
        if response.status==404 and 'text/plain' in types:
            return None
        if response.status!=200:
            raise ImportProblem(f'Сайт вернул HTTP {response.status}. Перенаправления и вход не поддерживаются.')
        if response.getheader('Content-Encoding','identity')!='identity':
            raise ImportProblem('Сжатый HTTP ответ не поддерживается.')
        if response.headers.get_content_type() not in types:
            raise ImportProblem('Неподходящий формат ответа сайта.')
        start=time.monotonic()
        parts=[]
        n=0
        while True:
            chunk=response.read1(65536)
            if not chunk: break
            n+=len(chunk)
            if n>LIMIT or time.monotonic()-start>25:
                raise ImportProblem('Ответ сайта слишком большой или медленный.')
            parts.append(chunk)
        return b''.join(parts)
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
        if not text: raise ImportProblem('Страница без доступного текста. Нужен каталог или отдельный адаптер.')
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
