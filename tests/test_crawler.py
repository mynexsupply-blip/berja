from berja.crawler import discover, crawl

def test_discover_same_origin():
    raw=b'<a href="/products/a">A</a><a href="https://other.test/x">B</a><a href="/login">C</a><a href="/products/a#x">D</a><a href="/x.pdf">E</a>'
    assert discover("https://example.com/",raw)==["https://example.com/products/a"]

def test_crawl_limits_and_robots(monkeypatch):
    from berja import crawler
    calls=[]
    def fetch(url,types):
        calls.append(url)
        if url.endswith("robots.txt"): return b"User-agent: *\nDisallow: /private"
        return b'<a href="/products/a">A</a><a href="/private">P</a>'
    monkeypatch.setattr(crawler,"fetch",fetch)
    monkeypatch.setattr(crawler.time,"sleep",lambda _:None)
    pages,errors,truncated=crawl("https://example.com/",max_pages=3)
    assert len(pages)==2
    assert len(errors)==1 and errors[0]['code']=='ROBOTS_BLOCKED' and errors[0]['severity']=='warning'
    assert "https://example.com/private" not in calls
