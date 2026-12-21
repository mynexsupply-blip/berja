"""HTML product cards and details. No execution of page scripts or invented facts."""
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup, Tag
from berja.importers import Draft
from berja.import_policy import category_for, exact

MODEL=re.compile(r"(?=.{3,60}$)(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9][A-Za-z0-9 ._/-]*$")
PRODUCT_PATH=re.compile(r"/(?:products?|catalog(?:ue)?|equipment|models?|machinery|продукция)/[^/]+",re.I)
SPEC_SECTION=re.compile(r"^(?:технические характеристики|характеристики|technical specifications|specifications|specs|texnik xususiyatlar)$",re.I)
NON_SPEC=re.compile(r"цена|стоимость|сум|price|contact|телефон|заявк|лизинг|copyright|\bsku\b|\bmpn\b",re.I)
MODEL_LABEL=re.compile(r"^(?:модель|model|modeli)\s*[:=]?\s*(.*)$",re.I)

def text(node):
    return " ".join(node.get_text(" ",strip=True).split()) if node else ""

def same_product_link(base, href):
    try:
        u=urlsplit(urljoin(base,href))
        if u.scheme=="https" and u.hostname==urlsplit(base).hostname and not u.username and not u.password and u.port in (None,443) and not u.query:
            if PRODUCT_PATH.search(u.path) and not re.search(r"\.[a-z0-9]{2,5}$",u.path,re.I):
                return u._replace(fragment="").geturl()
    except ValueError: pass
    return ""

def spec_pairs(scope):
    specs={}
    # Read only two explicitly associated DOM cells. No inferred labels.
    for row in scope.find_all(["div","tr","dl"],limit=600):
        children=[c for c in row.children if isinstance(c,Tag)]
        if len(children)!=2 or children[0].name not in ("span","p","dt","th","td") or children[1].name not in ("span","p","dd","td"): continue
        key,value=map(text,children)
        if not key or not value or len(key)>100 or len(value)>250 or NON_SPEC.search(key) or not re.search(r"[A-Za-zА-Яа-яЁё]",key) or not re.search(r"\d",value): continue
        specs.setdefault(key,value)
        if len(specs)>=50: break
    return specs

def make_draft(url, product_url, model, type_name, brand, specs, description, proof, detail=False):
    name=" ".join(v for v in (type_name,brand,model) if v)
    payload={"name":name,"model":model,"description":description[:1000]}
    if brand: payload["brand"]=brand
    return Draft(("Карточка модели" if detail else "Список продукции")+" · "+model,
        {"method":"html-card","url":url,"product_url":product_url,"sources":[url],
         "specifications":specs,"product_type":type_name,"brand_evidence":proof,
         "detail":detail,"text":f"{type_name} | {model} | {proof}","identifier_kind":""},payload)

def extract_cards(url, raw):
    soup=BeautifulSoup(raw,"html.parser")
    host=urlsplit(url).hostname
    # The real SANY site explicitly identifies brand in the image alt and OpenGraph title.
    sany=host in ("sanyasia.uz","www.sanyasia.uz") and bool(re.search(r"\bSANY\b",text(soup.title),re.I))
    root=soup.find("main") or soup
    found=[]
    if sany and PRODUCT_PATH.search(urlsplit(url).path):
        h=root.find("h1")
        model=text(h)
        og=soup.find("meta",property="og:title")
        proof=str(og.get("content","")) if og else ""
        type_name=text(h.find_previous_sibling("span")) if h else ""
        # Corroborate title, model, manufacturer and type on the same detail page.
        if MODEL.fullmatch(model) and category_for(type_name) and re.search(r"\bSANY\b",proof,re.I) and model in proof and type_name in proof:
            specs={}
            for heading in root.find_all(["h2","h3"]):
                if SPEC_SECTION.fullmatch(text(heading)) and heading.parent:
                    specs.update(spec_pairs(heading.parent))
            if h.parent:
                specs={**specs,**{k:v for k,v in spec_pairs(h.parent).items() if k not in specs}}
            desc=text(h.find_next_sibling("p"))
            found.append(make_draft(url,url,model,type_name,"SANY",specs,desc,proof,True))
            return found
    for a in root.find_all("a",href=True,limit=1500):
        if a.find_parent(["nav","footer","header","aside"]): continue
        product_url=same_product_link(url,a["href"])
        if not product_url: continue
        heading=a.find(["h2","h3","h4"])
        if not heading: continue
        title=text(heading)
        model=title
        # If the title contains prose, accept an explicitly marked model or one
        # unambiguous alphanumeric code in a product-type title.
        if not MODEL.fullmatch(model):
            mark=a.find(attrs={"itemprop":"model"})
            if mark:
                model=str(mark.get("content") or text(mark))
            else:
                codes=re.findall(r"(?<![\w.-])(?=[A-Za-z0-9.-]*[A-Za-z])(?=[A-Za-z0-9.-]*\d)[A-Za-z0-9][A-Za-z0-9.-]{2,59}(?![\w.-])",title)
                model=codes[0] if len(codes)==1 and category_for(title) else ""
        if not MODEL.fullmatch(model): continue
        type_name=next((text(s) for s in a.find_all("span",limit=20) if len(text(s))<=100 and category_for(text(s)) and not re.search(r"\d",text(s))),"")
        if not type_name:
            rest=title.replace(model,"").strip(" -–—|")
            type_name=rest if category_for(rest) else next((text(s) for s in a.find_all("p",limit=5) if len(text(s))<=120 and category_for(text(s))),"")
        if not type_name: continue
        brand=""
        proof=""
        img=a.find("img",alt=True)
        alt=str(img["alt"]) if img else ""
        # Never assign a distributor's brand to all products of a generic multi-brand site.
        if sany and re.match(r"^SANY\s+"+re.escape(model)+r"\s+"+re.escape(type_name)+r"(?:\s|$)",alt,re.I):
            brand="SANY";proof=alt[:250]
        else:
            b=a.find(attrs={"itemprop":"brand"})
            if b:
                bn=b.find(attrs={"itemprop":"name"})
                brand=str((bn or b).get("content") or text(bn or b))[:200];proof=brand
            if not brand:
                label=next((text(s) for s in a.find_all(["span","p"],limit=50) if re.match(r"^(?:brand|бренд|производитель)\s*:",text(s),re.I)),"")
                if label: brand=label.split(":",1)[1].strip()[:200];proof=label
        if heading.parent:
            desc=text(heading.find_next_sibling("p"))
        else: desc=""
        specs=spec_pairs(a)
        if sany and brand=="SANY":
            # This template's summary is explicitly power | mass. Confirm the units
            # before assigning labels, and preserve the original strings.
            for row in a.find_all("div",limit=100):
                cells=[c for c in row.children if isinstance(c,Tag)]
                if len(cells)==3 and all(c.name=="span" for c in cells) and text(cells[1])=="|":
                    power,mass=text(cells[0]),text(cells[2])
                    if re.fullmatch(r"[~≈\d., ]+\s*(?:кВт|л\.с\.|kW|hp)",power,re.I) and re.fullmatch(r"[~≈\d., ]+\s*(?:кг|тн\.?|т|kg|t)",mass,re.I):
                        specs.setdefault("Мощность",power);specs.setdefault("Масса",mass)
        found.append(make_draft(url,product_url,model,type_name,brand,specs,desc,proof))
    return found

def merge_cards(old,new):
    """Merge list and detail evidence only for the same explicit model and target URL."""
    a,b=old.raw,new.raw
    if exact(old.payload.get("brand"))!=exact(new.payload.get("brand")) or exact(a["product_type"])!=exact(b["product_type"]):
        return None
    prefer=new if b["detail"] else old
    specs=dict(a["specifications"])
    conflicts=dict(a.get("spec_conflicts",{}))
    for k,v in b["specifications"].items():
        if k in specs and exact(specs[k])!=exact(v):
            conflicts[k]=[specs[k],v]
        else: specs[k]=v
    return Draft(prefer.locator,{**prefer.raw,"specifications":specs,
        "spec_conflicts":conflicts,"sources":list(dict.fromkeys(a["sources"]+b["sources"]))},prefer.payload)

def advertised_count(raw):
    soup=BeautifulSoup(raw,"html.parser")
    match=re.search(r"Найдено\s*:\s*(\d{1,5})\s*модел",text(soup.find("main") or soup),re.I)
    return int(match.group(1)) if match else None
