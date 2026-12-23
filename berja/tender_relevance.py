"""Deterministic ranking of the entire filtered saved tender set.

Raw matches are evidence, not an assertion of compatibility or a probability.
Feedback affects only the selected procedure, never discards stored lots or
globally modifies a supplier's catalogue.
"""
from heapq import nsmallest
from berja.search_dictionary import Matcher, norm, vocabulary
from berja.tender_taxonomy import OUT_OF_SCOPE_TERMS, PROCUREMENT_GROUPS, RENTAL_TERMS, SIDE_CUTTER_CONTEXT, SIDE_CUTTER_TERMS

PRIORITIES = ("high", "promising", "review", "no_match", "rejected")
INTERESTING = frozenset(("high", "promising", "review"))
GENERIC_CATEGORY = "Запасные части и комплектующие"
MAX_OFFSET = 10000


def _has_phrase(text, phrases):
    normalized = " " + norm(text) + " "
    return any(" " + norm(phrase) + " " in normalized for phrase in phrases)


def _nearby_side_cutter_context(text):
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

    cutters = spans(SIDE_CUTTER_TERMS)
    contexts = spans(SIDE_CUTTER_CONTEXT)
    return any(
        max(0, max(context_start - cutter_end - 1, cutter_start - context_end - 1)) <= 5
        for cutter_start, cutter_end in cutters
        for context_start, context_end in contexts
    )


def exclusion_reason(text):
    if _has_phrase(text, RENTAL_TERMS):
        return "excluded_rental"
    if _has_phrase(text, OUT_OF_SCOPE_TERMS):
        return "excluded_scope"
    if _has_phrase(text, SIDE_CUTTER_TERMS) and not _nearby_side_cutter_context(text):
        return "standalone_side_cutter"
    return ""


def classify(hits, decision=None, text=""):
    score = max((h["weight"] for h in hits), default=0)
    categories = sorted({h["category"] for h in hits if h.get("category")})
    specific = any(h["weight"] >= 55 and (
        h.get("kind") == "category" and h.get("category") != GENERIC_CATEGORY
        or h.get("kind") == "knowledge_term" and h.get("category") != GENERIC_CATEGORY
        and bool(h.get("category"))
    ) for h in hits)
    excluded = exclusion_reason(text)
    if decision == "unsuitable":
        priority, reason = "rejected", "manual_reject"
    elif decision == "suitable":
        priority, reason = "high", "manual_suitable"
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


def ranked_tenders(conn, *, offset, scope, q, include_disabled, source_id,
                   priority, category, sort, ai="all"):
    # All statements share one consistent read snapshot (dictionary + lots).
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    terms = vocabulary(conn)
    matcher = Matcher(terms)
    categories = sorted({r["name"] for r in conn.execute(
        "SELECT name FROM categories WHERE enabled").fetchall()} | set(PROCUREMENT_GROUPS))
    pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    counts = dict.fromkeys(PRIORITIES, 0)
    manually_suitable = 0
    scanned = 0
    total = 0

    def ranked_rows():
        nonlocal manually_suitable, scanned, total
        # Server cursor streams the matching population, not a chronological
        # 100-row page. Only the best requested offset+100 results stay in RAM.
        with conn.cursor(name="ranked_tender_candidates") as cur:
            cur.itersize = 500
            cur.execute("""SELECT t.id,t.title,t.description,t.deadline_on,t.published_on,t.updated_at,
                f.decision,f.note,f.updated_at AS feedback_at
                FROM tenders t JOIN tender_sources s ON s.id=t.source_id
                LEFT JOIN tender_feedback f ON f.tender_id=t.id
                WHERE s.in_scope AND EXISTS (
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
                match = classify(matcher.match(text),row["decision"],text)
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

    selected=nsmallest(offset+100,ranked_rows(),key=lambda item:item[0])[offset:]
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
