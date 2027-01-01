"""Deterministic ranking of the entire filtered saved tender set.

Raw matches are evidence, not an assertion of compatibility or a probability.
Feedback affects only the selected procedure, never discards stored lots or
globally modifies a supplier's catalogue.
"""
from heapq import nsmallest
import hashlib
import json
from berja.search_dictionary import Matcher, norm, vocabulary

PRIORITIES = ("high", "promising", "review", "no_match", "rejected")
INTERESTING = frozenset(("high", "promising", "review"))
GENERIC_CATEGORY = "Запасные части и комплектующие"
MAX_OFFSET = 10000


def _has_phrase(text, phrases):
    normalized = " " + norm(text) + " "
    return any(" " + norm(phrase) + " " in normalized for phrase in phrases)


def _nearby_context(text, subjects, contexts):
    words = norm(text).split()

    def spans(phrases):
        result = []
        for phrase in phrases:
            tokens = norm(phrase).split()
            if not tokens:
                continue
            for start in range(len(words) - len(tokens) + 1):
                if words[start:start + len(tokens)] == tokens:
                    result.append((start, start + len(tokens) - 1))
        return result

    left = spans(subjects)
    right = spans(contexts)
    return any(
        max(0, max(context_start - end - 1, start - context_end - 1)) <= 5
        for start, end in left
        for context_start, context_end in right
    )


def load_search_rules(conn):
    return [dict(row) for row in conn.execute("""SELECT id,rule_type,group_name,term,category,weight,
        language,reason_code FROM tender_search_rules WHERE enabled ORDER BY id""").fetchall()]


def exclusion_reason(text, rules=()):
    groups = {}
    for rule in rules:
        if rule["rule_type"] in ("exclude", "allow", "context"):
            groups.setdefault(rule["group_name"], {}).setdefault(rule["rule_type"], []).append(rule)

    normalized = " " + norm(text) + " "
    for group, parts in groups.items():
        exclusions = parts.get("exclude", [])
        matching = [rule for rule in exclusions if " " + norm(rule["term"]) + " " in normalized]
        if not matching:
            continue
        contexts = parts.get("context", [])
        if contexts and _nearby_context(text, [r["term"] for r in matching],
                                        [r["term"] for r in contexts]):
            continue
        if any(" " + norm(rule["term"]) + " " in normalized
               for rule in parts.get("allow", [])):
            continue
        return matching[0]["reason_code"] or "excluded_scope"
    return ""

def classify(hits, decision=None, text="", search_rules=(), ai_decision=None):
    score = max((h["weight"] for h in hits), default=0)
    categories = sorted({h["category"] for h in hits if h.get("category")})
    specific = any(h["weight"] >= 55 and (
        h.get("kind") == "category" and h.get("category") != GENERIC_CATEGORY
        or h.get("kind") == "knowledge_term" and h.get("category") != GENERIC_CATEGORY
        and bool(h.get("category"))
    ) for h in hits)
    excluded = exclusion_reason(text,search_rules)
    if decision == "unsuitable":
        priority, reason = "rejected", "manual_reject"
    elif decision == "suitable":
        priority, reason = "high", "manual_suitable"
    elif ai_decision == "relevant" and (excluded or score < 65 and not specific):
        priority, reason = "promising", "ai_relevant"
    elif excluded:
        priority, reason = "no_match", excluded
    elif score >= 80:
        priority, reason = "high", "strong_identity"
    elif score >= 65 or specific:
        priority, reason = "promising", "specific_match"
    elif score:
        priority, reason = "review", "ambiguous_match"
    else:
        priority, reason = "no_match", "no_match"
    # Repeated aliases or the same identifier from multiple records should not
    # fill up the evidence list or artificially inflate the maximum score.
    evidence = []
    seen = set()
    for hit in sorted(hits, key=lambda h: -h["weight"]):
        key = norm(hit["term"])
        if key and key not in seen:
            evidence.append(hit)
            seen.add(key)
        if len(evidence) == 10:
            break
    return {"score":score, "priority":priority, "reason":reason,
            "hits":evidence, "categories":categories}


def current_ai_decision(row):
    if row.get("ai_decision") != "relevant":
        return None
    payload={key:row.get(key,"") for key in ("title","description","buyer","buyer_region")}
    digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return "relevant" if digest==row.get("ai_input_hash") else None


def ranked_tenders(conn, *, offset, scope, q, include_disabled, source_id,
                   priority, category, sort, ai="all", page_size=100, read_only=True, ids_only=False):
    # All statements share one consistent read snapshot (dictionary + lots).
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" + (" READ ONLY" if read_only else " READ WRITE"))
    terms = vocabulary(conn)
    matcher = Matcher(terms)
    search_rules = load_search_rules(conn)
    categories = sorted({r["name"] for r in conn.execute(
        "SELECT name FROM categories WHERE enabled").fetchall()} |
        {r["category"] for r in search_rules if r["rule_type"]=="include" and r["category"]})
    pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    counts = dict.fromkeys(PRIORITIES, 0)
    manually_suitable = 0
    scanned = 0
    total = 0

    def ranked_rows():
        nonlocal manually_suitable, scanned, total
        # Server cursor streams the matching population, not a chronological
        # 100-row page. Only the bounded requested selection stays in RAM.
        with conn.cursor(name="ranked_tender_candidates") as cur:
            cur.itersize = 500
            cur.execute("""SELECT t.id,t.title,t.description,t.deadline_on,t.published_on,t.updated_at,
                f.decision,f.note,f.updated_at AS feedback_at,
                t.buyer,t.buyer_region,ae.input_hash AS ai_input_hash,
                CASE WHEN ae.evaluated_at>=p.updated_at
                    THEN ae.decision ELSE NULL END AS ai_decision
                FROM tenders t JOIN tender_sources s ON s.id=t.source_id
                CROSS JOIN tender_ai_policy p
                LEFT JOIN tender_feedback f ON f.tender_id=t.id
                LEFT JOIN tender_ai_evaluations ae ON ae.tender_id=t.id
                WHERE p.id=1 AND s.in_scope
                AND lower(coalesce(t.notice_status,'')) IN ('','published','revised')
                AND (t.deadline_on IS NULL OR t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date)
                AND EXISTS (
                    SELECT 1 FROM tender_source_memberships m JOIN tender_sources visible ON visible.id=m.source_id
                    WHERE m.tender_id=t.id AND visible.in_scope AND (%s OR visible.search_enabled)
                    AND (%s::bigint IS NULL OR m.source_id=%s))
                AND (%s='all'
                    OR (%s='deadline' AND lower(t.notice_status) IN ('','published','revised')
                        AND t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date)
                    OR (%s='open' AND lower(t.notice_status) IN ('published','revised')
                        AND t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date))
                AND (t.title ILIKE %s OR t.description ILIKE %s OR t.buyer ILIKE %s
                    OR t.reference_no ILIKE %s OR t.external_id ILIKE %s)
                AND (%s='all' OR (%s='unrated' AND NOT EXISTS (
                    SELECT 1 FROM tender_ai_evaluations af WHERE af.tender_id=t.id))
                    OR (%s IN ('relevant','irrelevant','review') AND EXISTS (
                    SELECT 1 FROM tender_ai_evaluations af WHERE af.tender_id=t.id AND af.decision=%s)))
                ORDER BY t.published_on DESC NULLS LAST,t.updated_at DESC,t.id DESC""",
                (include_disabled,source_id,source_id,scope,scope,scope,*([pattern]*5),ai,ai,ai,ai))
            for sequence, row in enumerate(cur):
                scanned += 1
                text = row["title"]+" "+row["description"]
                match = classify(matcher.match(text),row["decision"],text,search_rules,ai_decision=current_ai_decision(row))
                if category and category not in match["categories"]:
                    continue
                tier=match["priority"]
                counts[tier] += 1
                if row["decision"] == "suitable":
                    manually_suitable += 1
                if priority == "relevant":
                    include=tier in INTERESTING
                elif priority == "liked":
                    include=row["decision"] == "suitable"
                else:
                    include=priority == "all" or tier == priority
                if not include:
                    continue
                total += 1
                if sort == "priority":
                    key=(PRIORITIES.index(tier),-match["score"],sequence)
                elif sort == "deadline":
                    deadline=row["deadline_on"]
                    key=(deadline is None,deadline.toordinal() if deadline else 0,sequence)
                else:
                    key=(sequence,)
                yield key, row["id"], {**match,"feedback":row["decision"],
                    "feedback_note":row["note"] or "","feedback_at":row["feedback_at"]}

    selected=nsmallest(offset+page_size,ranked_rows(),key=lambda item:item[0])[offset:]
    if ids_only:
        return {"ids":[item[1] for item in selected],"total":total}
    ids=[item[1] for item in selected]
    rows={}
    if ids:
        full=conn.execute("""SELECT t.*,s.name AS source,
            ae.decision AS ai_decision,ae.confidence AS ai_confidence,ae.categories AS ai_categories,
            ae.rationale AS ai_rationale,ae.evidence AS ai_evidence,ae.evaluated_at AS ai_evaluated_at,
            aj.status AS ai_status,aj.error_code AS ai_error_code,p.enabled AS ai_enabled,p.updated_at AS ai_policy_updated_at
            FROM tenders t JOIN tender_sources s ON s.id=t.source_id
            CROSS JOIN tender_ai_policy p
            LEFT JOIN tender_ai_evaluations ae ON ae.tender_id=t.id
            LEFT JOIN tender_ai_jobs aj ON aj.tender_id=t.id WHERE p.id=1 AND t.id=ANY(%s)""",(ids,)).fetchall()
        rows={r["id"]:r for r in full}
    return {"rows":[{**rows[i],**result} for _,i,result in selected],
            "total": total,"scanned":scanned,"counts":counts,"liked":manually_suitable,
            "categories":categories,"max_offset":MAX_OFFSET}

