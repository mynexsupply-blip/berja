"""Deterministic multilingual tender vocabulary; no invented catalogue identities."""
import re
import unicodedata
from collections import defaultdict

APOSTROPHES=str.maketrans({c:"'" for c in "ʻʼ‘’`´"})
def norm(value):
    value=unicodedata.normalize("NFKC",value).casefold().translate(APOSTROPHES).replace("ё","е")
    return " ".join(re.findall(r"[^\W_]+",value,re.UNICODE))
# Numeric part numbers may also be prices, quantities or unrelated IDs.
PART_CONTEXT=re.compile(r"\b(?:part numbers?|spare parts?|replacement parts?|oem|mpn|артикул\w*|каталожн\w+ номер\w*|запчаст\w*|запасн\w+ част\w*|номер детал\w*|ehtiyot qism\w*)\b")
class Matcher:
    def __init__(self,terms):
        self.terms=[]
        self.index=defaultdict(set)
        self.compact_index=defaultdict(set)
        self.chinese=[]
        for term in terms:
            key=norm(term["term"])
            if not key: continue
            compact=""
            if term.get("kind") in ("knowledge_part","knowledge_model","identifier","model"):
                # A hyphenated code can also be printed contiguously. Do not match partial tokens.
                compact="".join(key.split())
            chinese=bool(re.search(r"[\u3400-\u9fff]",key))
            idx=len(self.terms)
            self.terms.append((term,key,compact,chinese,norm(term.get("brand") or "")))
            self.index[key.split()[0]].add(idx)
            if compact:
                self.index[compact].add(idx)
                self.compact_index[compact].add(idx)
            if chinese: self.chinese.append(idx)
    def match(self,text):
        normalized=" "+norm(text)+" "
        words=normalized.split()
        tokens=set(words)
        joined_codes=set()
        # The source may split an alphanumeric code (SAC 2200) whose catalogue
        # spelling has no separator. Only join at most three adjacent short
        # tokens and only if the result is a known mixed identifier/model.
        if self.compact_index:
            for i in range(len(words)-1):
                if len(words[i])>16: continue
                for size in (2,3):
                    chunk=words[i:i+size]
                    if len(chunk)!=size or any(len(x)>16 for x in chunk): continue
                    candidate="".join(chunk)
                    if (candidate in self.compact_index and any(c.isdigit() for c in candidate)
                            and any(c.isalpha() for c in candidate)):
                        joined_codes.add(candidate)
        part_context=bool(PART_CONTEXT.search(normalized))
        hits=[]
        candidates=set(self.chinese)
        for token in tokens:
            candidates.update(self.index.get(token,()))
        for code in joined_codes:
            candidates.update(self.compact_index[code])
        for idx in sorted(candidates):
            term,key,compact,chinese,brand=self.terms[idx]
            if ((" "+key+" " in normalized) or (chinese and key in normalized) or (compact and (compact in tokens or compact in joined_codes))):
                # Context changes the strength, not the evidence. No OEM confirmation inferred.
                if compact.isdigit():
                    # A number may be a price, quantity, year, etc. Even verified
                    # identifiers are not proof of a matching product in such context.
                    label=r"(?:price|total|amount|quantity|цена|сумма|итого|количество|narx|miqdor)"
                    unit=r"(?:uzs|usd|eur|сум|сўм|руб|шт|pcs|dona)"
                    code=re.escape(key)
                    if re.search(r" (?:"+label+r") "+code+r" | "+code+r" "+unit+r" ",normalized):
                        hits.append({**term,"weight":min(40,term["weight"]),"reason":"numeric_price_or_quantity"})
                        continue
                    if len(compact)<6 or not (part_context or (brand and " "+brand+" " in normalized)):
                        hits.append({**term,"weight":min(40,term["weight"]),"reason":"numeric_without_context"})
                        continue
                hits.append(term)
        return sorted(hits,key=lambda x:-x["weight"])

def match(text,terms):
    return Matcher(terms).match(text)

def vocabulary(conn):
    rows=conn.execute("""WITH active_products AS (
        SELECT p.*,c.name AS category,coalesce(b.name,'') AS brand
        FROM products p JOIN categories c ON c.id=p.category_id
        LEFT JOIN brands b ON b.id=p.brand_id WHERE p.active AND c.enabled
      )
      SELECT DISTINCT * FROM (
        SELECT 'product' AS kind,p.name AS term,70 AS weight,p.category,p.brand FROM active_products p
        UNION ALL SELECT 'brand',p.brand,35,p.category,p.brand FROM active_products p WHERE p.brand<>''
        UNION ALL SELECT 'model',m.name,85,p.category,p.brand FROM equipment_models m JOIN active_products p ON p.model_id=m.id
        UNION ALL SELECT 'model',trim(a),85,p.category,p.brand FROM equipment_models m JOIN active_products p ON p.model_id=m.id
            CROSS JOIN LATERAL regexp_split_to_table(m.aliases,',') AS a
        UNION ALL SELECT 'identifier',i.raw_value,100,p.category,coalesce(b.name,p.brand) FROM product_identifiers i
            JOIN active_products p ON p.id=i.product_id LEFT JOIN brands b ON b.id=i.manufacturer_id WHERE i.verified
        UNION ALL SELECT 'brand',trim(a),35,p.category,p.brand FROM brands b JOIN active_products p ON p.brand_id=b.id
            CROSS JOIN LATERAL regexp_split_to_table(b.aliases,',') AS a
      ) AS terms WHERE term<>'' ORDER BY weight DESC,term,category,brand LIMIT 10000""").fetchall()
    enabled={r["name"] for r in conn.execute("SELECT name FROM categories WHERE enabled").fetchall()}
    result=[dict(r) for r in rows if len(norm(r["term"]))>=3]
    # Search terms and category aliases are editable database rules.
    for rule in conn.execute("""SELECT group_name,term,category,weight FROM tender_search_rules
        WHERE enabled AND rule_type='include' ORDER BY id""").fetchall():
        if len(norm(rule["term"])) < 2:
            continue
        is_brand = rule["group_name"] == "Марки техники"
        result.append({"kind":"brand" if is_brand else "category" if rule["category"] else "knowledge_term",
                       "term":rule["term"],"weight":rule["weight"],
                       "category":rule["category"],"brand":rule["term"] if is_brand else ""})
    from berja.knowledge import search_terms
    result.extend(search_terms(conn,enabled))
    return result
