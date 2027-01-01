import base64
import hashlib
import hmac
import os
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form, Query
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError
from psycopg import errors

from berja.db import db,jsonb
from berja.catalog import TABLES,write,audit,Product
from berja.importers import MAX_BYTES,normalize_identifier,ImportProblem
from berja.webimport import public_url
from berja import ai_settings
from berja.import_policy import ImportPolicy, CATEGORIES, load_policy, save_policy

STATIC=Path(__file__).parent/'static'
app=FastAPI(title='BERJA',docs_url=None,redoc_url=None,openapi_url=None)

def session_signature(user,password,expires):
    return hmac.new(password.encode(),('berja-session-v1:'+user+':'+expires).encode(),hashlib.sha256).hexdigest()

def valid_session(request,user,password):
    try:
        expires,signature=request.cookies.get('berja_session','').split('.',1)
        return int(time.time())<int(expires)<=int(time.time())+28800 and hmac.compare_digest(signature,session_signature(user,password,expires))
    except (ValueError,TypeError):
        return False

@app.middleware('http')
async def protect(request: Request,call_next):
    if request.url.path not in ('/healthz','/login','/login.css','/login.js'):
        user=os.getenv('ADMIN_USER','admin')
        password=os.getenv('ADMIN_PASSWORD','')
        if len(password)<24:
            return PlainTextResponse('Настройте ADMIN_PASSWORD (минимум 24 символа).',503)
        try:
            scheme,token=request.headers.get('authorization','').split(' ',1)
            credentials=base64.b64decode(token,validate=True).decode('utf-8')
            ok=scheme.lower()=='basic' and hmac.compare_digest(credentials.encode(),(user+':'+password).encode())
        except (ValueError,UnicodeError):
            ok=False
        if not ok and not valid_session(request,user,password):
            if request.url.path=='/' and 'text/html' in request.headers.get('accept',''):
                return RedirectResponse('/login',status_code=303,headers={'Cache-Control':'no-store'})
            return PlainTextResponse('Вход в BERJA',401,headers={'WWW-Authenticate':'Basic realm="BERJA", charset="UTF-8"'})
        request.state.actor=user
        if request.method not in ('GET','HEAD','OPTIONS'):
            if request.headers.get('x-berja-request')!='1':
                return PlainTextResponse('Запрос отклонён.',403)
            try: size=int(request.headers.get('content-length','-1'))
            except ValueError: size=-1
            if not 0<=size<=MAX_BYTES+65536:
                return PlainTextResponse('Слишком большой запрос или отсутствует Content-Length.',413)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response

@app.exception_handler(errors.UniqueViolation)
async def duplicate(request,exc):
    return JSONResponse({'detail':'Такая запись уже существует.'},409)

@app.exception_handler(errors.ForeignKeyViolation)
async def reference(request,exc):
    return JSONResponse({'detail':'Связанная запись не найдена или используется. Проверьте выбранного поставщика, товар или категорию.'},409)

@app.exception_handler(errors.CheckViolation)
async def constraint(request,exc):
    return JSONResponse({'detail':'Проверьте значения полей.'},422)

@app.exception_handler(ValidationError)
async def invalid(request,exc):
    return JSONResponse({'detail':'Проверьте обязательные поля и формат данных.'},422)

@app.exception_handler(ValueError)
async def value_error(request,exc):
    return JSONResponse({'detail':str(exc) if isinstance(exc,ImportProblem) else 'Проверьте введённые данные.'},422)

@app.exception_handler(LookupError)
async def not_found(request,exc):
    return JSONResponse({'detail':'Запись не найдена.'},404)

@app.get('/healthz')
def health():
    with db() as conn:
        conn.execute('SELECT 1')
    return {'status':'ok'}

@app.get('/login')
def login_page(): return FileResponse(STATIC/'login.html')
@app.get('/login.css')
def login_style(): return FileResponse(STATIC/'login.css',media_type='text/css')
@app.get('/login.js')
def login_script(): return FileResponse(STATIC/'login.js',media_type='application/javascript')

@app.post('/login')
async def login(request:Request):
    if request.headers.get('x-berja-request')!='1':
        raise HTTPException(403,'Запрос отклонён.')
    try: size=int(request.headers.get('content-length','-1'))
    except ValueError: size=-1
    if not 0<size<=4096: raise HTTPException(413,'Недопустимый размер запроса.')
    user=os.getenv('ADMIN_USER','admin')
    password=os.getenv('ADMIN_PASSWORD','')
    if len(password)<24: raise HTTPException(503,'Вход пока не настроен.')
    try:
        data=await request.json()
        supplied=(data['username']+':'+data['password']).encode()
    except (ValueError,TypeError,KeyError,AttributeError):
        raise HTTPException(400,'Проверьте данные входа.')
    if not hmac.compare_digest(supplied,(user+':'+password).encode()):
        raise HTTPException(401,'Неверный логин или пароль.')
    expires=str(int(time.time())+28800)
    response=JSONResponse({'ok':True})
    response.set_cookie('berja_session',expires+'.'+session_signature(user,password,expires),max_age=28800,httponly=True,samesite='strict',secure=request.url.scheme=='https')
    return response

@app.get('/')
def home(): return FileResponse(STATIC/'index.html')
@app.get('/app.js')
def script(): return FileResponse(STATIC/'app.js',media_type='application/javascript')
@app.get('/style.css')
def style(): return FileResponse(STATIC/'style.css',media_type='text/css')

@app.get('/api/import-dashboard')
def import_dashboard(days:int=Query(7,ge=1,le=90)):
    with db() as conn:
        totals=conn.execute("""SELECT count(*) AS jobs,
            count(*) FILTER (WHERE status='failed') AS failed,
            count(*) FILTER (WHERE status='duplicate') AS unchanged,
            count(*) FILTER (WHERE scheduled) AS scheduled,
            coalesce(sum((report->>'approved')::bigint),0) AS approved,
            coalesce(sum((report->>'pending')::bigint),0) AS pending,
            coalesce(sum((report->>'ai_requests')::bigint),0) AS ai_requests,
            coalesce(sum((report->'ai_usage'->>'totalTokenCount')::bigint),0) AS tokens,
            coalesce(sum((report->>'ai_errors')::bigint),0) AS ai_errors
            FROM import_jobs WHERE created_at>=now()-make_interval(days=>%s)""",(days,)).fetchone()
        queue=conn.execute("""SELECT status,count(*) AS n FROM import_jobs
            WHERE status IN ('queued','processing') GROUP BY status""").fetchall()
        sources=conn.execute("""SELECT s.id,s.name,p.name AS supplier,s.auto_refresh,s.next_refresh_at,
            j.id AS job_id,j.status,j.finished_at,j.report->>'approved' AS approved,
            j.report->>'page_errors' AS page_errors,j.report->>'ai_errors' AS ai_errors
            FROM catalog_sources s JOIN suppliers p ON p.id=s.supplier_id
            LEFT JOIN LATERAL (SELECT * FROM import_jobs WHERE source_id=s.id ORDER BY id DESC LIMIT 1) j ON true
            ORDER BY (j.status='failed') DESC NULLS LAST,s.id DESC LIMIT 100""").fetchall()
        return {"days":days,"totals":totals,"queue":queue,"sources":sources}

@app.get('/api/knowledge')
def knowledge_list(q:str=Query('',max_length=200),kind:Literal['all','manufacturer','supplier','series','model','part','term']='all',offset:int=Query(0,ge=0)):
    pattern='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    with db() as conn:
        where="""WHERE (%s='all' OR kind=%s) AND (name ILIKE %s OR code ILIKE %s OR brand ILIKE %s OR aliases::text ILIKE %s OR description ILIKE %s)"""
        args=(kind,kind,*([pattern]*5))
        total=conn.execute("SELECT count(*) AS n FROM knowledge_entries "+where,args).fetchone()['n']
        rows=conn.execute("SELECT * FROM knowledge_entries "+where+" ORDER BY CASE kind WHEN 'manufacturer' THEN 0 WHEN 'supplier' THEN 1 WHEN 'series' THEN 2 WHEN 'model' THEN 3 WHEN 'term' THEN 4 ELSE 5 END,brand,code,id LIMIT 100 OFFSET %s",(*args,offset)).fetchall()
        counts=conn.execute("SELECT kind,count(*) AS n,count(*) FILTER (WHERE enabled) AS enabled FROM knowledge_entries GROUP BY kind").fetchall()
    return {'total':total,'rows':rows,'counts':counts}

@app.post('/api/knowledge/import')
def knowledge_import(request:Request,file:UploadFile=File(...)):
    from berja.knowledge import Pack,apply_pack
    raw=file.file.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES: raise HTTPException(413,'Пакет больше 20 МБ.')
    try: pack=Pack.model_validate_json(raw)
    except ValidationError as exc:
        loc=exc.errors(include_input=False,include_url=False,include_context=False)[0].get('loc',())
        position=loc[1]+1 if len(loc)>1 and loc[0]=='entries' and isinstance(loc[1],int) else None
        raise HTTPException(422,'Некорректный пакет базы знаний'+(f' (запись №{position})' if position else '')+'. Ожидается BERJA JSON v1.') from None
    with db() as conn:
        report=apply_pack(conn,pack)
        audit(conn,request.state.actor,'import','knowledge_entries',0,report)
    return report

class KnowledgeToggle(BaseModel):
    enabled:bool

@app.put('/api/knowledge/{id}/enabled')
def knowledge_toggle(id:int,data:KnowledgeToggle,request:Request):
    with db() as conn:
        row=conn.execute("UPDATE knowledge_entries SET enabled=%s,updated_at=now() WHERE id=%s RETURNING id,enabled",(data.enabled,id)).fetchone()
        if not row: raise HTTPException(404,'Запись не найдена.')
        audit(conn,request.state.actor,'toggle','knowledge_entries',id,{'enabled':data.enabled})
        return row

@app.get('/api/search-dictionary')
def search_dictionary(q:str=Query('',max_length=200),offset:int=Query(0,ge=0)):
    from berja.search_dictionary import vocabulary,norm
    with db() as conn: terms=vocabulary(conn)
    if q: terms=[t for t in terms if norm(q) in norm(t["term"])]
    return {"total":len(terms),"rows":terms[offset:offset+100]}

class TenderPreview(BaseModel):
    text:str=Field(min_length=1,max_length=20000)

@app.post('/api/search-dictionary/preview')
def dictionary_preview(data:TenderPreview):
    from berja.search_dictionary import vocabulary,match
    from berja.tender_relevance import load_search_rules,exclusion_reason
    with db() as conn:
        hits=match(data.text,vocabulary(conn))
        excluded=exclusion_reason(data.text,load_search_rules(conn))
    return {"hits":hits[:100],"score":max((h["weight"] for h in hits),default=0),
            "exclusion_reason":excluded}

class TenderSearchRuleInput(BaseModel):
    rule_type:Literal['include','exclude','allow','context']
    group_name:str=Field(min_length=1,max_length=150)
    term:str=Field(min_length=2,max_length=500)
    category:str=Field(default='',max_length=200)
    weight:int=Field(default=65,ge=0,le=100)
    language:Literal['ru','uz_lat','uz_cyrl','en','brand','und']='und'
    reason_code:str=Field(default='',max_length=80)
    enabled:bool=True


@app.get('/api/tender-search-rules')
def tender_search_rules(q:str=Query('',max_length=200),offset:int=Query(0,ge=0)):
    pattern='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    with db() as conn:
        total=conn.execute("""SELECT count(*) AS n FROM tender_search_rules
            WHERE term ILIKE %s OR group_name ILIKE %s OR category ILIKE %s""",(pattern,pattern,pattern)).fetchone()['n']
        rows=conn.execute("""SELECT * FROM tender_search_rules
            WHERE term ILIKE %s OR group_name ILIKE %s OR category ILIKE %s
            ORDER BY group_name,rule_type,term,id LIMIT 100 OFFSET %s""",
            (pattern,pattern,pattern,offset)).fetchall()
    return {'total':total,'rows':rows}


@app.post('/api/tender-search-rules',status_code=201)
def create_tender_search_rule(data:TenderSearchRuleInput,request:Request):
    values=data.model_dump()
    values['group_name']=values['group_name'].strip()
    values['term']=values['term'].strip()
    values['category']=values['category'].strip()
    values['reason_code']=values['reason_code'].strip()
    if not values['group_name'] or not values['term']:
        raise HTTPException(422,'Укажите группу и поисковый термин.')
    if values['rule_type']=='include' and values['weight']<1:
        raise HTTPException(422,'Для поискового термина задайте вес от 1 до 100.')
    if values['rule_type']=='exclude' and not values['reason_code']:
        values['reason_code']='excluded_scope'
    with db() as conn:
        row=conn.execute("""INSERT INTO tender_search_rules
            (rule_type,group_name,term,category,weight,language,reason_code,enabled)
            VALUES(%(rule_type)s,%(group_name)s,%(term)s,%(category)s,%(weight)s,%(language)s,%(reason_code)s,%(enabled)s)
            RETURNING *""",values).fetchone()
        conn.execute("UPDATE tender_ai_policy SET updated_at=now() WHERE id=1")
        audit(conn,request.state.actor,'create','tender_search_rules',row['id'],{'rule_type':row['rule_type'],'group_name':row['group_name']})
        return row


@app.put('/api/tender-search-rules/{id}')
def update_tender_search_rule(id:int,data:TenderSearchRuleInput,request:Request):
    values=data.model_dump()
    values['group_name']=values['group_name'].strip()
    values['term']=values['term'].strip()
    values['category']=values['category'].strip()
    values['reason_code']=values['reason_code'].strip()
    if not values['group_name'] or not values['term']:
        raise HTTPException(422,'Укажите группу и поисковый термин.')
    if values['rule_type']=='include' and values['weight']<1:
        raise HTTPException(422,'Для поискового термина задайте вес от 1 до 100.')
    if values['rule_type']=='exclude' and not values['reason_code']:
        values['reason_code']='excluded_scope'
    with db() as conn:
        row=conn.execute("""UPDATE tender_search_rules SET rule_type=%(rule_type)s,group_name=%(group_name)s,
            term=%(term)s,category=%(category)s,weight=%(weight)s,language=%(language)s,
            reason_code=%(reason_code)s,enabled=%(enabled)s,updated_at=now() WHERE id=%(id)s RETURNING *""",
            {**values,'id':id}).fetchone()
        if not row: raise HTTPException(404,'Правило не найдено.')
        conn.execute("UPDATE tender_ai_policy SET updated_at=now() WHERE id=1")
        audit(conn,request.state.actor,'update','tender_search_rules',id,{'rule_type':row['rule_type'],'enabled':row['enabled']})
        return row


@app.delete('/api/tender-search-rules/{id}')
def delete_tender_search_rule(id:int,request:Request):
    with db() as conn:
        row=conn.execute("DELETE FROM tender_search_rules WHERE id=%s RETURNING id,rule_type,group_name",(id,)).fetchone()
        if not row: raise HTTPException(404,'Правило не найдено.')
        conn.execute("UPDATE tender_ai_policy SET updated_at=now() WHERE id=1")
        audit(conn,request.state.actor,'delete','tender_search_rules',id,{'rule_type':row['rule_type'],'group_name':row['group_name']})
    return {'deleted':row['id']}


class TenderAIPolicy(BaseModel):
    enabled:bool=False
    minimum_match_weight:int=Field(default=45,ge=1,le=100)
    auto_scan_enabled:bool=False
    daily_attempt_limit:int=Field(default=400,ge=1,le=500)
    instruction:str=Field(min_length=20,max_length=10000)

@app.get('/api/settings/tender-ai')
def get_tender_ai_policy():
    with db() as conn:
        row=conn.execute("SELECT enabled,minimum_match_weight,instruction,updated_at,pause_until,last_error_code,last_error_details,auto_scan_enabled,daily_attempt_limit FROM tender_ai_policy WHERE id=1").fetchone()
        usage=conn.execute("""SELECT coalesce((SELECT attempts FROM tender_ai_daily_usage
            WHERE quota_day=(now() AT TIME ZONE 'America/Los_Angeles')::date),0) AS attempts,
            (SELECT count(*) FROM tender_ai_jobs WHERE status='queued') AS queued""").fetchone()
        row.update(daily_attempts=usage["attempts"],queued=usage["queued"])
    return row

@app.post('/api/settings/tender-ai/resume')
def resume_tender_ai(request:Request):
    with db() as conn:
        conn.execute("UPDATE tender_ai_policy SET pause_until=NULL,last_error_code='',last_error_details='{}' WHERE id=1")
        audit(conn,request.state.actor,"resume_ai_queue","tender_ai_policy",1,{})
    return {"status":"resumed"}

@app.put('/api/settings/tender-ai')
def update_tender_ai_policy(data:TenderAIPolicy,request:Request):
    if data.enabled:
        try: configured=ai_settings.load()
        except (ValueError,OSError): raise HTTPException(503,"Не удалось прочитать настройки Gemini.")
        if not configured.get("key"):
            raise HTTPException(409,"Сначала настройте API-ключ Gemini.")
    instruction=data.instruction.strip()
    if len(instruction)<20: raise HTTPException(422,"Введите подробные правила оценки.")
    with db() as conn:
        row=conn.execute("""UPDATE tender_ai_policy SET enabled=%s,minimum_match_weight=%s,
            instruction=%s,updated_at=CASE WHEN minimum_match_weight IS DISTINCT FROM %s
                OR instruction IS DISTINCT FROM %s THEN now() ELSE updated_at END,
            updated_by=%s,auto_scan_enabled=%s,daily_attempt_limit=%s WHERE id=1
            RETURNING enabled,minimum_match_weight,instruction,updated_at,auto_scan_enabled,daily_attempt_limit""",
            (data.enabled,data.minimum_match_weight,instruction,data.minimum_match_weight,instruction,request.state.actor,
             data.auto_scan_enabled,data.daily_attempt_limit)).fetchone()
        audit(conn,request.state.actor,"update","tender_ai_policy",1,
              {"enabled":data.enabled,"minimum_match_weight":data.minimum_match_weight,
               "auto_scan_enabled":data.auto_scan_enabled,"daily_attempt_limit":data.daily_attempt_limit})
        return row

class TenderAIBatch(BaseModel):
    model_config = {"extra":"forbid"}
    scope:Literal['all','open','deadline']='all'
    q:str=Field('',max_length=200)
    include_disabled:bool=False
    source_id:int|None=Field(None,gt=0)
    priority:Literal['all','relevant','high','promising','review','no_match','rejected','liked']='relevant'
    category:str=Field('',max_length=200)
    sort:Literal['priority','newest','deadline']='priority'
    limit:int=Field(500,ge=1,le=500)

@app.post('/api/tenders/ai-evaluate-batch',status_code=202)
def queue_tender_ai_batch(data:TenderAIBatch,request:Request):
    from berja.tender_relevance import ranked_tenders
    from berja.tender_ai import queue
    with db() as conn:
        # One ranking snapshot, shared filters, then durable queue writes in the
        # same transaction. This explicit manual action includes excluded lots.
        result=ranked_tenders(conn,offset=0,ai="unrated",read_only=False,ids_only=True,
            page_size=data.limit,**data.model_dump(exclude={"limit"}))
        policy=conn.execute("SELECT enabled FROM tender_ai_policy WHERE id=1 FOR SHARE").fetchone()
        if not policy or not policy["enabled"]:
            raise HTTPException(409,"Сначала включите AI-оценку в настройках.")
        queued=0
        for ident in result["ids"]:
            row=conn.execute("""SELECT t.id FROM tenders t JOIN tender_sources s ON s.id=t.source_id
                WHERE t.id=%s AND s.in_scope
                AND EXISTS (SELECT 1 FROM tender_source_memberships m
                    JOIN tender_sources v ON v.id=m.source_id
                    WHERE m.tender_id=t.id AND v.in_scope AND (%s OR v.search_enabled)
                    AND (%s::bigint IS NULL OR m.source_id=%s))
                AND NOT EXISTS (SELECT 1 FROM tender_ai_evaluations e WHERE e.tender_id=t.id)
                FOR UPDATE OF t""",(ident,data.include_disabled,data.source_id,data.source_id)).fetchone()
            if row and queue(conn,ident):
                queued+=1
        audit(conn,request.state.actor,"queue_ai_batch","tender_ai_policy",1,
              {"filters":data.model_dump(),"matched":result["total"],"selected":len(result["ids"]),"queued":queued})
    return {"queued":queued,"matched":result["total"],"selected":len(result["ids"]),
            "skipped":len(result["ids"])-queued,"limit":data.limit}

@app.post('/api/tenders/{id}/ai-evaluate',status_code=202)
def queue_tender_ai_evaluation(id:int,request:Request):
    with db() as conn:
        row=conn.execute("""SELECT t.id,p.enabled FROM tenders t JOIN tender_sources s ON s.id=t.source_id
            CROSS JOIN tender_ai_policy p WHERE t.id=%s AND s.in_scope AND p.id=1 FOR UPDATE OF t""",(id,)).fetchone()
        if not row: raise HTTPException(404,"Закупка не найдена.")
        if not row["enabled"]: raise HTTPException(409,"Сначала включите AI-оценку в настройках.")
        from berja.tender_eligibility import actionable
        current=conn.execute("SELECT notice_status,deadline_on FROM tenders WHERE id=%s",(id,)).fetchone()
        if not actionable(current):
            raise HTTPException(409,"Лот закрыт, отменён или срок подачи уже истёк.")
        from berja.tender_ai import queue
        queue(conn,id)
        audit(conn,request.state.actor,"queue_ai_review","tenders",id,{})
    return {"tender_id":id,"status":"queued"}

@app.get('/api/tender-sources')
def tender_sources():
    from berja.source_registry import source_profile
    with db() as conn:
        rows=conn.execute("""SELECT s.*, (SELECT count(*) FROM tender_source_memberships m WHERE m.source_id=s.id) AS tender_count,
            j.id AS job_id,j.status AS job_status,j.finished_at,j.error,j.report
            FROM tender_sources s LEFT JOIN LATERAL (
              SELECT * FROM tender_jobs WHERE source_id=s.id ORDER BY id DESC LIMIT 1
            ) j ON true WHERE s.in_scope ORDER BY region,name""").fetchall()
    return [{**row,**source_profile(row)} for row in rows]

class TenderSchedule(BaseModel):
    enabled:bool

@app.put('/api/tender-sources/{source_id}/search')
def tender_search_switch(source_id:int,data:TenderSchedule,request:Request):
    """Independent master switch; existing tenders are never deleted."""
    with db() as conn:
        source=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope FOR UPDATE",(source_id,)).fetchone()
        if not source: raise HTTPException(404,'Площадка не найдена.')
        row=conn.execute("""UPDATE tender_sources SET search_enabled=%s,
            next_run_at=CASE WHEN NOT %s THEN NULL
                WHEN enabled AND NOT search_enabled THEN now()
                ELSE next_run_at END
            WHERE id=%s RETURNING *""",(data.enabled,data.enabled,source_id)).fetchone()
        if not data.enabled:
            conn.execute("""UPDATE tender_jobs SET status='cancelled',finished_at=now(),
                error='SEARCH_DISABLED: Поиск площадки отключён.'
                WHERE source_id=%s AND status IN ('queued','processing')""",(source_id,))
        audit(conn,request.state.actor,'search_switch','tender_sources',source_id,{'enabled':data.enabled})
        return row

@app.put('/api/tender-sources/{source_id}/schedule')
def tender_schedule(source_id:int,data:TenderSchedule,request:Request):
    from berja.tender_collection import ADAPTERS
    with db() as conn:
        source=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope FOR UPDATE",(source_id,)).fetchone()
        if not source: raise HTTPException(404,'Площадка не найдена.')
        if source['adapter'] not in ADAPTERS: raise HTTPException(409,'Адаптер площадки ещё не реализован.')
        if data.enabled and not source['search_enabled']: raise HTTPException(409,'Сначала включите поиск площадки.')
        # Re-saving unchanged settings must not move the next run.
        row=conn.execute("""UPDATE tender_sources SET enabled=%s,
            next_run_at=CASE WHEN NOT %s THEN NULL WHEN NOT enabled OR next_run_at IS NULL THEN now()
              ELSE next_run_at END WHERE id=%s RETURNING *""",
            (data.enabled,data.enabled,source_id)).fetchone()
        audit(conn,request.state.actor,'schedule','tender_sources',source_id,{'enabled':data.enabled})
        return row

@app.post('/api/tender-sources/{source_id}/run',status_code=201)
def tender_run(source_id:int,request:Request):
    from berja.tender_collection import ADAPTERS,queue
    with db() as conn:
        source=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope FOR UPDATE",(source_id,)).fetchone()
        if not source: raise HTTPException(404,'Площадка не найдена.')
        if not source['search_enabled']: raise HTTPException(409,'Поиск этой площадки отключён.')
        if source['adapter'] not in ADAPTERS: raise HTTPException(409,'Адаптер площадки ещё не реализован.')
        job=queue(conn,source_id)
        if not job: raise HTTPException(409,'Сбор уже находится в очереди или выполняется.')
        if source['enabled']:
            conn.execute("UPDATE tender_sources SET next_run_at=now()+interval '24 hours' WHERE id=%s",(source_id,))
        audit(conn,request.state.actor,'queue','tender_sources',source_id,{'job_id':job['id']})
        return job

@app.get('/api/tender-import-template')
def tender_import_template():
    from berja.tender_file import template
    return Response(template(),media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition':'attachment; filename="berja-tenders.csv"'})

@app.post('/api/tender-sources/{source_id}/import',status_code=201)
def tender_file_import(source_id:int,request:Request,file:UploadFile=File(...)):
    from berja.tender_file import MAX_FILE,parse_file,save_file
    with db() as conn:
        source=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope",(source_id,)).fetchone()
    if not source: raise HTTPException(404,'Площадка не найдена.')
    if not source['search_enabled']: raise HTTPException(409,'Сначала включите поиск площадки.')
    data=file.file.read(MAX_FILE+1)
    records,report=parse_file(file.filename or '',data,source['url'])
    with db() as conn:
        locked=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope FOR UPDATE",(source_id,)).fetchone()
        if not locked or not locked['search_enabled'] or locked['url']!=source['url']:
            raise HTTPException(409,'Площадка изменена или отключена. Повторите импорт.')
        if conn.execute("SELECT 1 FROM tender_jobs WHERE source_id=%s AND status IN ('queued','processing')",(source_id,)).fetchone():
            raise HTTPException(409,'Дождитесь завершения активного сбора этой площадки.')
        save_file(conn,source_id,records,report)
        status='failed' if not (report['inserted'] or report['updated'] or report['unchanged']) else 'partial' if report['partial'] else 'complete'
        error='Нет сохранённых записей. Проверьте строки и ссылки.' if status=='failed' else ''
        job=conn.execute("""INSERT INTO tender_jobs(source_id,status,scheduled,started_at,finished_at,report,error)
                        VALUES(%s,%s,false,now(),now(),%s,%s) RETURNING id""",
                        (source_id,status,jsonb(report),error)).fetchone()
        audit(conn,request.state.actor,'import_file','tender_sources',source_id,
              {'job_id':job['id'],'inserted':report['inserted'],'updated':report['updated'],'invalid':report['invalid']})
    return {'id':job['id'],'status':status,'report':report,'error':error}

@app.get('/api/tender-jobs')
def tender_jobs():
    with db() as conn:
        return conn.execute("""SELECT j.*,s.name AS source FROM tender_jobs j
            JOIN tender_sources s ON s.id=j.source_id WHERE s.in_scope ORDER BY j.id DESC LIMIT 50""").fetchall()

class TenderInput(BaseModel):
    source_id:int=Field(gt=0)
    external_id:str=Field(min_length=1,max_length=250)
    title:str=Field(min_length=1,max_length=1000)
    description:str=Field(default='',max_length=20000)
    url:str=Field(min_length=1,max_length=2000)
    buyer:str=Field(default='',max_length=500)

@app.post('/api/tenders')
def tender_upsert(data:TenderInput,request:Request):
    from berja.tender_file import source_link
    with db() as conn:
        source=conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope FOR UPDATE",(data.source_id,)).fetchone()
        if not source:
            raise HTTPException(404,'Площадка не найдена.')
        try:
            source_link(data.url,source['url'])
        except ValueError:
            raise HTTPException(422,'Ссылка не относится к выбранной площадке.') from None
        row=conn.execute("""INSERT INTO tenders(source_id,external_id,title,description,url,buyer)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(source_id,external_id) DO UPDATE SET
            title=excluded.title,description=excluded.description,url=excluded.url,buyer=excluded.buyer,updated_at=now()
            RETURNING id""",(data.source_id,data.external_id,data.title,data.description,data.url,data.buyer)).fetchone()
        audit(conn,request.state.actor,'upsert','tenders',row['id'],{})
        return row

@app.get('/api/tenders')
def tender_list(offset:int=Query(0,ge=0),scope:Literal['all','open','deadline']='all',q:str=Query('',max_length=200),include_disabled:bool=False,source_id:int|None=Query(None,gt=0)):
    from berja.search_dictionary import vocabulary,Matcher
    pattern='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    with db() as conn:
        rows=conn.execute("""SELECT t.*,s.name AS source FROM tenders t JOIN tender_sources s ON s.id=t.source_id
            WHERE s.in_scope AND EXISTS (
                SELECT 1 FROM tender_source_memberships m JOIN tender_sources visible ON visible.id=m.source_id
                WHERE m.tender_id=t.id AND visible.in_scope AND (%s OR visible.search_enabled)
                AND (%s::bigint IS NULL OR m.source_id=%s))
            AND (%s='all'
                OR (%s='deadline' AND lower(t.notice_status) IN ('','published','revised') AND t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date)
                OR (%s='open' AND lower(t.notice_status) IN ('published','revised')
                    AND t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date))
            AND (t.title ILIKE %s OR t.description ILIKE %s OR t.buyer ILIKE %s OR t.reference_no ILIKE %s OR t.external_id ILIKE %s)
            ORDER BY t.published_on DESC NULLS LAST,t.updated_at DESC,t.id DESC LIMIT 100 OFFSET %s""",
            (include_disabled,source_id,source_id,scope,scope,scope,pattern,pattern,pattern,pattern,pattern,offset)).fetchall()
        terms=vocabulary(conn)
    matcher=Matcher(terms)
    for row in rows:
        hits=matcher.match(row['title']+' '+row['description'])
        row['score']=max((h['weight'] for h in hits),default=0)
        row['hits']=hits[:10]
    return rows

@app.get('/api/tenders/ranked')
def tender_ranked(
    offset:int=Query(0,ge=0,le=10000),
    scope:Literal['all','open','deadline']='all',
    q:str=Query('',max_length=200),
    include_disabled:bool=False,
    source_id:int|None=Query(None,gt=0),
    priority:Literal['all','relevant','high','promising','review','no_match','rejected','liked']='relevant',
    category:str=Query('',max_length=200),
    sort:Literal['priority','newest','deadline']='priority',
    ai:Literal['all','relevant','irrelevant','review','unrated']='all',
):
    from berja.tender_relevance import ranked_tenders
    with db() as conn:
        return ranked_tenders(conn,offset=offset,scope=scope,q=q,include_disabled=include_disabled,
            source_id=source_id,priority=priority,category=category,sort=sort,ai=ai)

class TenderFeedback(BaseModel):
    decision:Literal['suitable','unsuitable','clear']
    note:str=Field('',max_length=1000)

@app.put('/api/tenders/{id}/feedback')
def tender_feedback(id:int,data:TenderFeedback,request:Request):
    with db() as conn:
        if not conn.execute("SELECT 1 FROM tenders t JOIN tender_sources s ON s.id=t.source_id WHERE t.id=%s AND s.in_scope FOR UPDATE OF t",(id,)).fetchone():
            raise HTTPException(404,'Закупка не найдена.')
        if data.decision=='clear':
            conn.execute("DELETE FROM tender_feedback WHERE tender_id=%s",(id,))
            decision=None
        else:
            conn.execute("""INSERT INTO tender_feedback(tender_id,decision,note,actor) VALUES(%s,%s,%s,%s)
                ON CONFLICT(tender_id) DO UPDATE SET decision=excluded.decision,
                note=excluded.note,actor=excluded.actor,updated_at=now()""",
                (id,data.decision,data.note.strip(),request.state.actor))
            decision=data.decision
        audit(conn,request.state.actor,'feedback','tenders',id,{'decision':decision})
    return {'tender_id':id,'decision':decision}

@app.get('/api/summary')
def summary():
    with db() as conn:
        counts={t:conn.execute(f'SELECT count(*) AS n FROM {t}').fetchone()['n'] for t in (*TABLES,'catalog_sources')}
        counts['pending']=conn.execute("SELECT count(*) AS n FROM import_candidates WHERE status='pending'").fetchone()['n']
        counts['running']=conn.execute("SELECT count(*) AS n FROM import_jobs WHERE status IN ('queued','processing')").fetchone()['n']
    return counts

def check_table(table):
    if table not in TABLES: raise HTTPException(404,'Нет такого справочника.')
    return table

@app.get('/api/catalog/{table}')
def listing(table:str,q:str=Query('',max_length=200),offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200)):
    table=check_table(table)
    column={'product_identifiers':'raw_value','supplier_offers':'supplier_sku'}.get(table,'name')
    with db() as conn:
        condition=f"WHERE {column} ILIKE %s"
        pattern='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        args=[pattern]
        normalized=normalize_identifier(q)
        if table=='products' and q:
            condition="""WHERE name ILIKE %s
               OR EXISTS(SELECT 1 FROM brands b WHERE b.id=products.brand_id AND (b.name ILIKE %s OR b.aliases ILIKE %s))
               OR EXISTS(SELECT 1 FROM equipment_models m WHERE m.id=products.model_id AND (m.name ILIKE %s OR m.aliases ILIKE %s))
               OR EXISTS(SELECT 1 FROM product_identifiers i WHERE i.product_id=products.id AND (i.raw_value ILIKE %s OR (%s<>'' AND i.normalized_value LIKE %s)))"""
            args=[pattern]*6+[normalized,'%'+normalized+'%']
        elif table=='product_identifiers' and normalized:
            condition+=" OR normalized_value LIKE %s"
            args.append('%'+normalized+'%')
        rows=conn.execute(f"SELECT * FROM {table} {condition} ORDER BY id DESC LIMIT %s OFFSET %s",(*args,limit,offset)).fetchall()
        total=conn.execute(f"SELECT count(*) AS n FROM {table} {condition}",args).fetchone()['n']
    return {'rows':rows,'total':total}

@app.get('/api/catalog/{table}/{id}')
def read_record(table:str,id:int):
    table=check_table(table)
    with db() as conn:
        row=conn.execute(f'SELECT * FROM {table} WHERE id=%s',(id,)).fetchone()
    if not row: raise HTTPException(404,'Запись не найдена.')
    return row

@app.post('/api/catalog/{table}',status_code=201)
def create(table:str,data:dict,request:Request):
    table=check_table(table)
    with db() as conn:
        return write(conn,table,data,request.state.actor)

@app.put('/api/catalog/{table}/{id}')
def update(table:str,id:int,data:dict,request:Request):
    table=check_table(table)
    with db() as conn:
        return write(conn,table,data,request.state.actor,id=id)

class Source(BaseModel):
    supplier_id:int=Field(gt=0)
    name:str=Field(min_length=1,max_length=250)
    url:str=Field(max_length=2000)

@app.get('/api/sources')
def sources(offset:int=Query(0,ge=0)):
    with db() as conn:
        return conn.execute("""SELECT s.*,p.name AS supplier, j.status AS last_status,j.error AS last_error,j.id AS job_id
           FROM catalog_sources s JOIN suppliers p ON p.id=s.supplier_id
           LEFT JOIN LATERAL (SELECT * FROM import_jobs WHERE source_id=s.id ORDER BY id DESC LIMIT 1) j ON true
           ORDER BY s.id DESC LIMIT 100 OFFSET %s""",(offset,)).fetchall()

@app.post('/api/sources/website',status_code=201)
def new_website(data:Source,request:Request):
    public_url(data.url)
    with db() as conn:
        source=conn.execute("INSERT INTO catalog_sources(supplier_id,name,kind,url) VALUES(%s,%s,'website',%s) RETURNING *",(data.supplier_id,data.name.strip(),data.url)).fetchone()
        audit(conn,request.state.actor,'create','catalog_sources',source['id'],{'kind':'website'})
        return source

@app.post('/api/sources/{id}/schedule')
def source_schedule(id:int,request:Request,enabled:bool):
    with db() as conn:
        s=conn.execute("""UPDATE catalog_sources SET auto_refresh=%s,
            next_refresh_at=CASE WHEN %s THEN now()+interval '24 hours' ELSE NULL END
            WHERE id=%s AND kind='website' RETURNING *""",(enabled,enabled,id)).fetchone()
        if not s: raise HTTPException(404,'Источник сайта не найден.')
        audit(conn,request.state.actor,'schedule','catalog_sources',id,{'enabled':enabled})
        return s

@app.post('/api/sources/{id}/run')
def queue_site(id:int,request:Request):
    with db() as conn:
        s=conn.execute("SELECT * FROM catalog_sources WHERE id=%s FOR UPDATE",(id,)).fetchone()
        if not s or s['kind']!='website': raise HTTPException(404,'Источник сайта не найден.')
        if conn.execute("SELECT 1 FROM import_jobs WHERE source_id=%s AND status IN ('queued','processing')",(id,)).fetchone():
            raise HTTPException(409,'Источник уже в очереди.')
        job=conn.execute("INSERT INTO import_jobs(source_id) VALUES(%s) RETURNING id",(id,)).fetchone()
        audit(conn,request.state.actor,'queue','catalog_sources',id,{'job_id':job['id']})
        return job

@app.post('/api/import/upload',status_code=201)
def upload(request:Request,supplier_id:int=Form(...,gt=0),name:str=Form(...,min_length=1,max_length=250),file:UploadFile=File(...),source_id:int|None=Form(None)):
    filename=Path((file.filename or '').replace('\\','/')).name[:250]
    kind=filename.rsplit('.',1)[-1].lower()
    if kind not in ('xlsx','xls','csv','pdf'): raise HTTPException(422,'Поддерживаются XLSX, XLS, CSV, PDF.')
    data=file.file.read(MAX_BYTES+1)
    if not data or len(data)>MAX_BYTES: raise HTTPException(413,'Файл пустой или больше 20 МБ.')
    sha=hashlib.sha256(data).hexdigest()
    with db() as conn:
        if source_id:
            source=conn.execute("SELECT * FROM catalog_sources WHERE id=%s FOR UPDATE",(source_id,)).fetchone()
            if not source or source['supplier_id']!=supplier_id or source['kind']!=kind:
                raise HTTPException(422,'Выберите источник этого поставщика и формата.')
        else:
            source=conn.execute("INSERT INTO catalog_sources(supplier_id,name,kind) VALUES(%s,%s,%s) RETURNING *",(supplier_id,name.strip(),kind)).fetchone()
        document=conn.execute("""INSERT INTO documents(source_id,filename,checksum,contents) VALUES(%s,%s,%s,%s)
              ON CONFLICT(source_id,checksum) DO NOTHING RETURNING id""",(source['id'],filename,sha,data)).fetchone()
        if not document:
            raise HTTPException(409,'Этот файл уже загружен в данный каталог.')
        job=conn.execute("INSERT INTO import_jobs(source_id,document_id) VALUES(%s,%s) RETURNING id",(source['id'],document['id'])).fetchone()
        audit(conn,request.state.actor,'upload','catalog_sources',source['id'],{'job_id':job['id'],'document_id':document['id']})
        return {'id':job['id'],'source_id':source['id']}

@app.get('/api/jobs')
def jobs(offset:int=Query(0,ge=0)):
    with db() as conn:
        return conn.execute("""SELECT j.id,j.source_id,j.document_id,j.status,j.error,j.scheduled,j.created_at,j.started_at,j.finished_at,
          j.report - 'events' - 'page_results' AS report,s.name AS source,s.kind,d.filename,
          (SELECT count(*) FROM import_candidates c WHERE c.job_id=j.id) AS candidates
          FROM import_jobs j JOIN catalog_sources s ON s.id=j.source_id
          LEFT JOIN documents d ON d.id=j.document_id ORDER BY j.id DESC LIMIT 100 OFFSET %s""",(offset,)).fetchall()

@app.get('/api/jobs/{id}/results')
def import_results(id:int,offset:int=Query(0,ge=0)):
    with db() as conn:
        job=conn.execute("""SELECT j.*,s.name AS source,s.kind,s.url AS source_url,d.filename
            FROM import_jobs j JOIN catalog_sources s ON s.id=j.source_id
            LEFT JOIN documents d ON d.id=j.document_id WHERE j.id=%s""",(id,)).fetchone()
        if not job: raise HTTPException(404,"Импорт не найден.")
        rows=conn.execute("""SELECT c.id,c.status,c.product_id,c.payload,c.locator,
            c.raw->>'method' AS method,c.raw->>'url' AS url,c.raw->>'product_url' AS product_url,
            c.raw->'sources' AS sources,c.raw->>'category' AS category,
            c.raw->'specifications' AS specifications,c.raw->>'review_reason' AS review_reason,
            c.raw->>'notice' AS notice,p.name AS product_name
            FROM import_candidates c LEFT JOIN products p ON p.id=c.product_id
            WHERE c.job_id=%s ORDER BY c.id LIMIT 100 OFFSET %s""",(id,offset)).fetchall()
        counts={r["status"]:r["n"] for r in conn.execute(
            "SELECT status,count(*) AS n FROM import_candidates WHERE job_id=%s GROUP BY status",(id,)).fetchall()}
        return {"job":job,"rows":rows,"counts":counts,"total":sum(counts.values())}

@app.post('/api/jobs/{id}/retry')
def retry(id:int,request:Request):
    with db() as conn:
        row=conn.execute("UPDATE import_jobs SET status='queued',error='',started_at=NULL,finished_at=NULL WHERE id=%s AND status='failed' RETURNING id",(id,)).fetchone()
        if not row: raise HTTPException(409,'Повтор доступен для неудачных импортов.')
        audit(conn,request.state.actor,'retry','import_jobs',id,{})
        return row

@app.get('/api/candidates')
def candidates(job_id:int|None=None,status:Literal['pending','approved','rejected']='pending',offset:int=Query(0,ge=0)):
    with db() as conn:
        return conn.execute("""SELECT c.*,j.document_id,s.name AS source,s.supplier_id FROM import_candidates c
          JOIN import_jobs j ON j.id=c.job_id JOIN catalog_sources s ON s.id=j.source_id
          WHERE c.status=%s AND (%s::bigint IS NULL OR c.job_id=%s) ORDER BY c.id LIMIT 100 OFFSET %s""",(status,job_id,job_id,offset)).fetchall()

class Review(BaseModel):
    decision:Literal['approve','reject']
    existing_product_id:int|None=Field(None,gt=0)
    product:Product|None=None
    identifier:str=Field('',max_length=250)
    identifier_kind:Literal['OEM','MPN','SKU','other']='other'
    price:float|None=Field(None,ge=0,le=99999999999999)
    currency:str=Field('',max_length=8)

@app.post('/api/candidates/{id}/review')
def review(id:int,data:Review,request:Request):
    actor=request.state.actor
    with db() as conn:
        row=conn.execute("""SELECT c.*,j.document_id,s.supplier_id FROM import_candidates c
          JOIN import_jobs j ON j.id=c.job_id JOIN catalog_sources s ON s.id=j.source_id
          WHERE c.id=%s FOR UPDATE OF c""",(id,)).fetchone()
        if not row: raise HTTPException(404,'Кандидат не найден.')
        # Serialize approval within one job so the last reviewer completes it.
        conn.execute("SELECT id FROM import_jobs WHERE id=%s FOR UPDATE",(row['job_id'],))
        if row['status']!='pending': raise HTTPException(409,'Кандидат уже проверен.')
        product_id=None
        if data.decision=='approve':
            if bool(data.existing_product_id)==bool(data.product):
                raise HTTPException(422,'Выберите существующий или создайте новый товар.')
            if data.existing_product_id:
                product=conn.execute("SELECT * FROM products WHERE id=%s",(data.existing_product_id,)).fetchone()
                if not product: raise HTTPException(404,'Товар не найден.')
            else:
                p=data.product.model_dump()
                # Reject exact existing identity, allow explicit linking.
                conn.execute("SELECT pg_advisory_xact_lock(98217344)")
                if conn.execute("""SELECT id FROM products WHERE lower(name)=lower(%s)
                     AND brand_id IS NOT DISTINCT FROM %s AND model_id IS NOT DISTINCT FROM %s LIMIT 1""",
                     (p['name'],p['brand_id'],p['model_id'])).fetchone():
                    raise HTTPException(409,'Похожая товарная запись уже существует. Используйте привязку к товару.')
                product=write(conn,'products',p,actor)
            product_id=product['id']
            if data.identifier.strip():
                norm=normalize_identifier(data.identifier)
                if not norm: raise HTTPException(422,'Неверный артикул.')
                conn.execute("""INSERT INTO product_identifiers(product_id,manufacturer_id,kind,raw_value,normalized_value,verified,document_id)
                     VALUES(%s,%s,%s,%s,%s,false,%s) ON CONFLICT DO NOTHING""",
                    (product_id,product['brand_id'],data.identifier_kind,data.identifier,norm,row['document_id']))
            sku=data.identifier if data.identifier_kind=='SKU' else ''
            conn.execute("""INSERT INTO supplier_offers(product_id,supplier_id,supplier_sku,document_id,price,currency)
              VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(product_id,supplier_id,supplier_sku) DO UPDATE
              SET document_id=excluded.document_id,price=coalesce(excluded.price,supplier_offers.price),
              currency=CASE WHEN excluded.currency='' THEN supplier_offers.currency ELSE excluded.currency END""",
              (product_id,row['supplier_id'],sku,row['document_id'],data.price,data.currency))
        status='approved' if product_id else 'rejected'
        conn.execute("UPDATE import_candidates SET status=%s,product_id=%s,reviewed_at=now() WHERE id=%s",(status,product_id,id))
        audit(conn,actor,status,'import_candidates',id,{'product_id':product_id,'document_id':row['document_id']})
        conn.execute("""UPDATE import_jobs SET status='complete' WHERE id=%s
           AND NOT EXISTS(SELECT 1 FROM import_candidates WHERE job_id=%s AND status='pending')""",(row['job_id'],row['job_id']))
    return {'status':status,'product_id':product_id}

class GeminiSettings(BaseModel):
    key: str = Field(default="",max_length=200)
    model: str = Field(max_length=110)
    enabled: bool = False
    clear: bool = False

@app.get('/api/settings/gemini')
def gemini_settings():
    return ai_settings.public(ai_settings.load())

@app.put('/api/settings/gemini')
def update_gemini(data:GeminiSettings):
    try:
        return ai_settings.save(data.key,data.model,data.enabled,data.clear)
    except ValueError as exc:
        raise HTTPException(422,str(exc))

@app.post('/api/settings/gemini/check')
def check_gemini():
    return ai_settings.check()

@app.post('/api/settings/gemini/generate-check')
def test_gemini_generation():
    from berja.gemini import check_generation
    return check_generation()

class GeminiModelRequest(BaseModel):
    key: str = Field(default="",max_length=200)

@app.post('/api/settings/gemini/models')
def gemini_models(data:GeminiModelRequest):
    return ai_settings.models(data.key)

# Settings live in PostgreSQL; no API keys or supplier content in Git.
@app.get('/api/settings/import')
def get_import_policy():
    with db() as conn:
        return {**load_policy(conn).model_dump(),"available_categories":CATEGORIES}

@app.put('/api/settings/import')
def update_import_policy(data:ImportPolicy,request:Request):
    with db() as conn:
        save_policy(conn,data)
        audit(conn,request.state.actor,"update","import_policy",1,{"mode":data.mode,"max_pages":data.max_pages})
        return {**data.model_dump(),"available_categories":CATEGORIES}

@app.post('/api/jobs/{id}/reprocess')
def reprocess_site(id:int,request:Request):
    with db() as conn:
        prior=conn.execute("""SELECT j.*,s.kind FROM import_jobs j JOIN catalog_sources s ON s.id=j.source_id
            WHERE j.id=%s FOR UPDATE OF s""",(id,)).fetchone()
        if not prior or prior["kind"]!="website" or not prior["document_id"] or prior["status"] not in ("review","complete","duplicate","failed"):
            raise HTTPException(409,"Нужен сохранённый снимок сайта.")
        if conn.execute("SELECT 1 FROM import_jobs WHERE source_id=%s AND status IN ('queued','processing')",(prior["source_id"],)).fetchone():
            raise HTTPException(409,"Источник уже в очереди.")
        new=conn.execute("INSERT INTO import_jobs(source_id,document_id) VALUES(%s,%s) RETURNING id",
            (prior["source_id"],prior["document_id"])).fetchone()
        audit(conn,request.state.actor,"reprocess","import_jobs",new["id"],{"prior_job":id})
        return new

