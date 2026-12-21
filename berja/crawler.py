"""Bounded same-origin catalog discovery, using the existing pinned HTTPS transport."""
from collections import deque
from html.parser import HTMLParser
from urllib.parse import urljoin, urldefrag, urlsplit
from urllib.robotparser import RobotFileParser
import re
import time
from berja.webimport import fetch, public_url, AGENT
from berja.importers import ImportProblem

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=[]
    def handle_starttag(self, tag, attrs):
        if tag=="a" and len(self.links)<2000:
            href=dict(attrs).get("href")
            if href: self.links.append(href)

def discover(base, raw):
    parser=Links()
    parser.feed(raw.decode("utf-8","replace"))
    origin=public_url(base).hostname
    result=set()
    for href in parser.links:
        try:
            url=urldefrag(urljoin(base,href))[0]
            u=public_url(url)
            if u.hostname!=origin or u.query: continue
            if re.search(r"\.(pdf|zip|jpg|png|gif|svg|xlsx?|docx?|mp4|webp|css|js)$",u.path,re.I): continue
            if re.search(r"/(login|logout|cart|checkout|account|admin|search|privacy|contact|contacts|about|news|blog|career|careers|press|support|novosti|kontakty)(/|$)",u.path,re.I): continue
            result.add(url)
        except (ValueError,ImportProblem): continue
    return sorted(result,key=lambda u:(not bool(re.search(r"product|catalog|equipment|machine|technic|katalog|texnika|продук|каталог",u,re.I)),u))

def crawl(start, max_pages=100):
    u=public_url(start)
    root="https://"+u.netloc
    policy=fetch(root+"/robots.txt",("text/plain",))
    rp=RobotFileParser()
    rp.parse((policy or b"").decode("utf-8","replace").splitlines())
    delay=max(1,rp.crawl_delay(AGENT) or rp.crawl_delay("*") or 0)
    rate=rp.request_rate(AGENT) or rp.request_rate("*")
    if rate: delay=max(delay,rate.seconds/max(rate.requests,1))
    if delay>30: raise ImportProblem("Интервал robots.txt требует отдельного расписания.")
    max_pages=max(1,min(100,max_pages))
    total_bytes=0
    queue=deque([(start,0)])
    seen=set()
    pages=[]
    errors=[]
    deadline=time.monotonic()+600
    while queue and len(seen)<max_pages and time.monotonic()<deadline:
        url,depth=queue.popleft()
        if url in seen: continue
        seen.add(url)
        if not rp.can_fetch(AGENT,url):
            if url==start: raise ImportProblem("robots.txt запрещает получение страницы.")
            continue
        time.sleep(delay)
        try: raw=fetch(url,("text/html","application/xhtml+xml"))
        except (ImportProblem,OSError) as exc:
            if url==start: raise
            errors.append({"url":url,"error":type(exc).__name__})
            continue
        total_bytes+=len(raw)
        if total_bytes>32*1024*1024:
            return pages,errors,True
        pages.append((url,raw))
        if depth<3:
            for link in discover(url,raw)[:100]:
                if link not in seen and len(queue)<500: queue.append((link,depth+1))
    return pages,errors,bool(queue)
