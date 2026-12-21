"""Conservative transactional approval. Uncertain candidates remain for review."""
import re
from berja.catalog import audit, write
from berja.import_policy import category_for, exact, plausible_code
from berja.importers import normalize_identifier

ACTOR="import:auto"
EQUIPMENT={"Горная и карьерная техника","Строительная спецтехника",
           "Буровые станки DTH","Буровые станки RC","Компрессорное оборудование"}

def eligibility(draft, category):
    p,raw=draft.payload,draft.raw
    name,brand,model,identifier=(p.get(k,"") for k in ("name","brand","model","identifier"))
    if not category or category_for(name)!=category:
        return "Категория не подтверждена."
    if not brand or len(brand)>200 or len(brand)<2 or re.search(r"https?://|@|\d{5,}",brand,re.I):
        return "Нет явного производителя."
    if raw.get("method") not in ("json-ld","gemini","table","html-card"):
        return "Нет структурированного первоисточника."
    if raw.get("method")=="html-card":
        if raw.get("spec_conflicts"):
            return "Характеристики списка и карточки различаются."
        if not raw.get("brand_evidence") or not raw.get("product_url"):
            return "Нет доказательства производителя или ссылки на карточку."
    kind=raw.get("identifier_kind","")
    has_code=kind in ("MPN","SKU") and plausible_code(identifier)
    # Only equipment's own model, never a part's compatible equipment.
    own_model=(category in EQUIPMENT and plausible_code(model) and
               bool(re.search(r"(?<!\w)"+re.escape(model)+r"(?!\w)",name,re.I)))
    if identifier and not has_code:
        return "Тип или значение артикула не подтверждены."
    if not has_code and not own_model:
        return "Нет надёжного артикула или собственной модели в названии."
    if raw.get("method")=="gemini":
        quote=raw.get("quote","")
        evidence=raw.get("text","")
        if not quote or len(quote)>600 or quote not in evidence or any(v and v not in quote for v in (name,brand,model,identifier)):
            return "Извлечение не подтверждено текстом."
        # Even with an exact quote, do not assume two unrelated fields belong to
        # one product. Require manufacturer adjacent to the name or explicitly labeled.
        if not (re.search(r"(?<!\w)"+re.escape(brand)+r"(?!\w)",name,re.I) or re.search(
                r"(?:brand|manufacturer|производитель|бренд|марка)\s*[:=]\s*"+re.escape(brand)+r"(?!\w)",quote,re.I)):
            return "Связь с производителем неоднозначна."
        # A model-only extraction must explicitly label the model.
        if not has_code and not re.search(r"(?:model|модель)\s*[:=]\s*"+re.escape(model)+r"(?!\w)",quote,re.I):
            return "Модель не обозначена явно."
    return ""

def approve(conn, source, document_id, candidate_id, draft, category):
    """Return (product_id, reason). No existing product fields/price are overwritten."""
    p,raw=draft.payload,draft.raw
    reason=eligibility(draft,category)
    if reason: return None,reason
    # Require provenance attached by the worker, not returned by the model.
    if source["kind"]=="website" and not raw.get("url"):
        return None,"Нет ссылки на первоисточник."
    cat=conn.execute("SELECT id FROM categories WHERE parent_id IS NULL AND name=%s AND enabled FOR SHARE",(category,)).fetchone()
    if not cat: return None,"Категория выключена или отсутствует."
    name,brand,model,identifier=(p.get(k,"") for k in ("name","brand","model","identifier"))
    kind=raw.get("identifier_kind","")
    # Do not create model rows for spare parts; their model might be compatibility.
    model=model if category in EQUIPMENT and plausible_code(model) and re.search(
        r"(?<!\w)"+re.escape(model)+r"(?!\w)",name,re.I) else ""
    conn.execute("SELECT pg_advisory_xact_lock(98217344)")
    conn.execute("SELECT pg_advisory_xact_lock(98217343)")
    b=conn.execute("SELECT id FROM brands WHERE lower(name)=lower(%s)",(brand,)).fetchone()
    brand_id=b["id"] if b else None
    norm=normalize_identifier(identifier) if identifier else ""
    matches=[]
    if identifier and kind=="MPN" and brand_id:
        matches=conn.execute("""SELECT DISTINCT p.* FROM products p JOIN product_identifiers i ON i.product_id=p.id
            WHERE (i.manufacturer_id=%s OR (i.manufacturer_id IS NULL AND p.brand_id=%s)) AND i.kind IN ('MPN','OEM','other') AND i.normalized_value=%s""",(brand_id,brand_id,norm)).fetchall()
        known=conn.execute("""SELECT i.raw_value FROM product_identifiers i JOIN products p ON p.id=i.product_id WHERE (i.manufacturer_id=%s OR (i.manufacturer_id IS NULL AND p.brand_id=%s)) AND i.kind IN ('MPN','OEM','other')
            AND normalized_value=%s""",(brand_id,brand_id,norm)).fetchall()
        if any(exact(r["raw_value"])!=exact(identifier) for r in known):
            return None,"Коллизия нормализованного артикула."
    elif identifier and kind=="SKU":
        # Supplier SKU is not a global manufacturer identifier.
        matches=conn.execute("""SELECT DISTINCT p.* FROM products p JOIN supplier_offers o ON o.product_id=p.id
            WHERE o.supplier_id=%s AND lower(o.supplier_sku)=lower(%s)""",(source["supplier_id"],identifier)).fetchall()
    if model and brand_id:
        own=conn.execute("""SELECT p.* FROM products p JOIN equipment_models m ON m.id=p.model_id
            WHERE p.brand_id=%s AND lower(m.name)=lower(%s)""",(brand_id,model)).fetchall()
        matches.extend(own)
    # Exact name collisions without trustworthy identity are never merged.
    names=conn.execute("""SELECT * FROM products WHERE lower(name)=lower(%s)
        AND (brand_id IS NULL OR brand_id IS NOT DISTINCT FROM %s)""",(name,brand_id)).fetchall()
    unique={r["id"]:r for r in matches}
    if len(unique)>1 or any(r["id"] not in unique for r in names):
        return None,"Найдены неоднозначные или похожие товары."
    if unique:
        product=next(iter(unique.values()))
        # Catalogue card names may differ from an earlier CSV or another language.
        # A unique explicit manufacturer+own-model match with the same category is
        # stronger than display-name equality; leave the existing name untouched.
        same_card_model=False
        if raw.get("method")=="html-card" and model and product["model_id"]:
            matched_model=conn.execute("SELECT name FROM equipment_models WHERE id=%s AND brand_id=%s",
                (product["model_id"],brand_id)).fetchone()
            same_card_model=bool(matched_model and exact(matched_model["name"])==exact(model))
        if (product["brand_id"]!=brand_id or (exact(product["name"])!=exact(name) and not same_card_model)
                or product["category_id"]!=cat["id"] or not product["active"]):
            return None,"Совпадение идентификатора конфликтует с карточкой товара."
        if model and product["model_id"]:
            existing_model=conn.execute("SELECT name FROM equipment_models WHERE id=%s",(product["model_id"],)).fetchone()
            if not existing_model or exact(existing_model["name"])!=exact(model):
                return None,"Модель конфликтует с существующей карточкой."
        existing_specs=product["attributes"] or {}
        if any(k in existing_specs and exact(existing_specs[k])!=exact(v) for k,v in raw.get("specifications",{}).items()):
            return None,"Характеристики конфликтуют с существующей карточкой."
        product_id=product["id"]
        # Existing facts are immutable to auto-import. Add only previously absent,
        # source-backed attributes after all identity checks below.
        # Avoid adding an alternative manufacturer code without manual agreement.
        if identifier and kind=="MPN":
            existing=conn.execute("""SELECT normalized_value FROM product_identifiers
              WHERE product_id=%s AND kind IN ('MPN','OEM')""",(product_id,)).fetchall()
            if existing and any(r["normalized_value"]!=norm for r in existing):
                return None,"Новый артикул конфликтует с имеющимся."
    else:
        if not brand_id:
            brand_id=write(conn,"brands",{"name":brand},ACTOR)["id"]
        model_id=None
        if model:
            m=conn.execute("SELECT id FROM equipment_models WHERE brand_id=%s AND lower(name)=lower(%s)",(brand_id,model)).fetchone()
            model_id=m["id"] if m else write(conn,"equipment_models",{"brand_id":brand_id,"name":model},ACTOR)["id"]
        product=write(conn,"products",{"name":name,"category_id":cat["id"],"brand_id":brand_id,
            "model_id":model_id,"description":p.get("description",""),"attributes":raw.get("specifications",{})},ACTOR)
        product_id=product["id"]
    if unique and raw.get("method")=="html-card":
        extra={k:v for k,v in raw.get("specifications",{}).items() if k not in (product["attributes"] or {})}
        if extra:
            from berja.db import jsonb
            conn.execute("UPDATE products SET attributes=%s || attributes WHERE id=%s",(jsonb(extra),product_id))
            audit(conn,ACTOR,"update","products",product_id,{"fields":list(extra),"document_id":document_id})
    if identifier and kind=="MPN":
        conn.execute("""INSERT INTO product_identifiers(product_id,manufacturer_id,kind,raw_value,normalized_value,verified,document_id)
            VALUES(%s,%s,'MPN',%s,%s,false,%s) ON CONFLICT DO NOTHING""",(product_id,brand_id,identifier,norm,document_id))
    # A SKU stays scoped to its supplier. Never overwrite prices or source of a human-confirmed offer.
    sku=identifier if kind=="SKU" else ""
    conn.execute("""INSERT INTO supplier_offers(product_id,supplier_id,supplier_sku,document_id)
      VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(product_id,source["supplier_id"],sku,document_id))
    conn.execute("UPDATE import_candidates SET status='approved',product_id=%s,reviewed_at=now() WHERE id=%s",(product_id,candidate_id))
    audit(conn,ACTOR,"approved","import_candidates",candidate_id,{"product_id":product_id,"document_id":document_id})
    return product_id,""
