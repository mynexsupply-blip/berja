"""Deterministic multilingual tender vocabulary; no invented catalogue identities."""
import re
import unicodedata
from collections import defaultdict

GROUPS={
 "Горная и карьерная техника": ["mining equipment","haul truck","карьерный самосвал","kon texnikasi","矿山设备"],
 "Строительная спецтехника": ["excavator","bulldozer","wheel loader","экскаватор","бульдозер","погрузчик","ekskavator","挖掘机"],
 "Запасные части и комплектующие": ["spare parts","replacement parts","запчасти","запасные части","ehtiyot qismlar","备件"],
 "Буровые станки DTH": ["DTH drilling rig","down the hole drilling rig","буровой станок DTH","DTH burg'ilash qurilmasi","潜孔钻机"],
 "Буровые станки RC": ["RC drilling rig","reverse circulation drilling","буровой станок RC","бурение с обратной циркуляцией","反循环钻机"],
 "Буровой инструмент": ["DTH hammer","drill bit","drill rod","пневмоударник","буровая коронка","буровая штанга","burg'ilash asboblari","钻头"],
 "Компрессорное оборудование": ["air compressor","screw compressor","воздушный компрессор","винтовой компрессор","havo kompressori","空气压缩机"],
 "Гидравлика и пневматика": ["hydraulic pump","hydraulic cylinder","гидронасос","гидроцилиндр","gidravlik nasos","液压泵"],
 "Двигатели и трансмиссии": ["diesel engine","transmission","дизельный двигатель","трансмиссия","dizel dvigatel","柴油发动机"],
 "Расходные материалы": ["oil filter","fuel filter","масляный фильтр","топливный фильтр","moy filtri","滤清器"],
}
def norm(value):
    return " ".join(re.findall(r"[^\W_]+",unicodedata.normalize("NFKC",value).casefold(),re.UNICODE))
# Numeric part numbers may also be prices, quantities or unrelated IDs.
PART_CONTEXT=re.compile(r"\b(?:part numbers?|spare parts?|replacement parts?|oem|mpn|артикул\w*|каталожн\w+ номер\w*|запчаст\w*|запасн\w+ част\w*|номер детал\w*|ehtiyot qism\w*)\b")
class Matcher:
    def __init__(self,terms):
        self.terms=[]
        self.index=defaultdict(set)
        self.chinese=[]
        for term in terms:
            key=norm(term["term"])
            if not key: continue
            compact=""
            if term.get("kind") in ("knowledge_part","knowledge_model"):
                # A hyphenated code can also be printed contiguously. Do not match partial tokens.
                compact="".join(key.split())
            chinese=bool(re.search(r"[\u3400-\u9fff]",key))
            idx=len(self.terms)
            self.terms.append((term,key,compact,chinese,norm(term.get("brand") or "")))
            self.index[key.split()[0]].add(idx)
            if compact: self.index[compact].add(idx)
            if chinese: self.chinese.append(idx)
    def match(self,text):
        normalized=" "+norm(text)+" "
        tokens=set(normalized.split())
        part_context=bool(PART_CONTEXT.search(normalized))
        hits=[]
        candidates=set(self.chinese)
        for token in tokens:
            candidates.update(self.index.get(token,()))
        for idx in sorted(candidates):
            term,key,compact,chinese,brand=self.terms[idx]
            if ((" "+key+" " in normalized) or (chinese and key in normalized) or (compact and compact in tokens)):
                # Context changes the strength, not the evidence. No OEM confirmation inferred.
                if term.get("kind")=="knowledge_part" and compact.isdigit() and not part_context and not (brand and " "+brand+" " in normalized):
                    hits.append({**term,"weight":40,"reason":"numeric_without_context"})
                else:
                    hits.append(term)
        return sorted(hits,key=lambda x:-x["weight"])

def match(text,terms):
    return Matcher(terms).match(text)

def vocabulary(conn):
    rows=conn.execute("""SELECT DISTINCT 'product' AS kind,p.name AS term,70 AS weight
      FROM products p JOIN categories c ON c.id=p.category_id WHERE p.active AND c.enabled
      UNION SELECT DISTINCT 'brand',b.name,35 FROM brands b JOIN products p ON p.brand_id=b.id JOIN categories c ON c.id=p.category_id WHERE p.active AND c.enabled
      UNION SELECT DISTINCT 'model',m.name,85 FROM equipment_models m JOIN products p ON p.model_id=m.id JOIN categories c ON c.id=p.category_id WHERE p.active AND c.enabled
      UNION SELECT DISTINCT 'identifier',i.raw_value,100 FROM product_identifiers i JOIN products p ON p.id=i.product_id JOIN categories c ON c.id=p.category_id WHERE p.active AND c.enabled AND i.verified
      UNION SELECT DISTINCT 'brand',trim(a),35 FROM brands b JOIN products p ON p.brand_id=b.id JOIN categories c ON c.id=p.category_id CROSS JOIN LATERAL regexp_split_to_table(b.aliases,',') AS a WHERE p.active AND c.enabled
      ORDER BY weight DESC,term LIMIT 10000""").fetchall()
    enabled={r["name"] for r in conn.execute("SELECT name FROM categories WHERE enabled").fetchall()}
    result=[dict(r) for r in rows if len(norm(r["term"]))>=3]
    for group,terms in GROUPS.items():
        if group in enabled:
            result.extend({"kind":"category","term":t,"weight":55,"category":group} for t in terms)
    from berja.knowledge import search_terms
    result.extend(search_terms(conn,enabled))
    return result
