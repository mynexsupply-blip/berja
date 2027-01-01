"use strict";
const $=s=>document.querySelector(s), workspace=$("#workspace"), dialog=$("#dialog");
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined&&text!==null)n.textContent=text;if(cls)n.className=cls;return n};
const add=(parent,...nodes)=>{parent.append(...nodes.filter(Boolean));return parent};
const button=(label,fn,cls)=>{let b=el("button",label,cls);b.type="button";b.onclick=fn;return b};
const field=(key,label,type="text",opts={})=>({key,label,type,...opts});
const ref=(key,label,table,required=false)=>field(key,label,"ref",{table,required});
const schema={
 suppliers:{title:"Поставщики",singular:"Поставщик",sub:"Компании, производители и торговые партнёры",fields:[field("name","Название","text",{required:true}),field("country","Страна"),field("website","Сайт","url"),field("active","Активен","checkbox",{default:true})],cols:["name","country","website","active"]},
 brands:{title:"Бренды",singular:"Бренд",sub:"Марки и варианты написания",fields:[field("name","Название","text",{required:true}),field("aliases","Синонимы через запятую","textarea")],cols:["name","aliases"]},
 categories:{title:"Категории",singular:"Категория",sub:"Дерево товарных направлений и приоритеты",fields:[field("name","Название","text",{required:true}),ref("parent_id","Родительская категория","categories"),field("priority","Приоритет 0–100","number",{default:50,min:0,max:100}),field("enabled","Участвует в поиске","checkbox",{default:true})],cols:["name","parent_id","priority","enabled"]},
 equipment_models:{title:"Модели",singular:"Модель",sub:"Модели и серии, связанные с производителем",fields:[ref("brand_id","Бренд","brands",true),field("name","Модель","text",{required:true}),field("aliases","Синонимы через запятую","textarea")],cols:["name","brand_id","aliases"]},
 products:{title:"Товары",singular:"Товар",sub:"Единая номенклатура независимо от поставщиков",fields:[field("name","Название","text",{required:true}),ref("category_id","Категория","categories",true),ref("brand_id","Бренд","brands"),ref("model_id","Модель","equipment_models"),field("description","Описание","textarea"),field("attributes","Характеристики (JSON)","json",{default:{}}),field("active","Активен","checkbox",{default:true})],cols:["name","category_id","brand_id","model_id","active"]},
 product_identifiers:{title:"Артикулы",singular:"Артикул",sub:"Оригинальные номера, коды и подтверждение",fields:[ref("product_id","Товар","products",true),ref("manufacturer_id","Производитель","brands"),field("kind","Тип","select",{choices:["OEM","MPN","SKU","other"],default:"other"}),field("raw_value","Артикул","text",{required:true}),field("verified","Подтверждён","checkbox")],cols:["raw_value","normalized_value","product_id","kind","verified"]},
 supplier_offers:{title:"Предложения",singular:"Предложение",sub:"Поставщики товаров и закрытые закупочные цены",fields:[ref("product_id","Товар","products",true),ref("supplier_id","Поставщик","suppliers",true),field("supplier_sku","Код поставщика"),field("price","Цена","number",{min:0,step:"0.0001"}),field("currency","Валюта")],cols:["product_id","supplier_id","supplier_sku","price","currency"]}
};
const names={normalized_value:"Нормализованный код"};
const sections=[["overview","◫","Обзор"],["products","▣","Товары"],["categories","☷","Категории"],["brands","◇","Бренды"],["equipment_models","▤","Модели"],["product_identifiers","#","Артикулы"],["suppliers","⊞","Поставщики"],["supplier_offers","₽","Предложения"],["sources","↧","Каталоги / импорт"],["review","✓","На проверке"],["knowledge","≡","База знаний"],["dictionary","⌕","Поисковый словарь"],["tenders","▤","Тендеры"],["platforms","⇄","Площадки"],["ai","⚙","Настройки AI"]];
let current="",generation=0,offset=0,query="",refCache={};
function notify(message){const t=$("#toast");t.textContent=message;t.style.display="block";clearTimeout(notify.timer);notify.timer=setTimeout(()=>t.style.display="none",5000)}
async function api(path,options={}){
 const headers={"X-Berja-Request":"1",...options.headers};
 if(options.body&&!(options.body instanceof FormData)){headers["Content-Type"]="application/json";options.body=JSON.stringify(options.body)}
 const r=await fetch("/api/"+path,{...options,headers});
 if(!r.ok){let message="Ошибка "+r.status;try{const d=await r.json();message=typeof d.detail==="string"?d.detail:"Проверьте заполнение полей"}catch{}throw Error(message)}
 return r.json();
}
function heading(title,sub,action){const h=el("div",null,"heading");add(h,add(el("div"),el("h1",title),el("p",sub,"muted")),action);workspace.append(h)}
function tag(text,kind){return el("span",text,"tag "+(kind||""))}
function statusTag(status){const s={queued:["В очереди","warn"],processing:["Обработка","warn"],review:["На проверке","warn"],failed:["Ошибка","bad"],duplicate:["Без изменений",""],complete:["Готово","good"],pending:["На проверке","warn"],approved:["Принято","good"],rejected:["Отклонено",""]}[status]||[status||"Не запускался",""];return tag(...s)}
function table(headers,rows){const wrapper=el("div",null,"tablewrap"),t=el("table"),head=el("tr"),body=el("tbody");headers.forEach(x=>head.append(el("th",x)));for(const row of rows){const tr=el("tr");for(const value of row){let td=el("td");if(value instanceof Node)td.append(value);else td.textContent=value??"—";tr.append(td)}body.append(tr)}return add(wrapper,add(t,add(el("thead"),head),body))}
function pageControls(container,len,total=null,maxOffset=Infinity){const bar=el("div",null,"pager"),info=el("span",total===null?"Строки "+(len?offset+1:0)+"–"+(offset+len):(offset+len)+" из "+total,"muted"),row=el("div",null,"row");const prev=button("←",()=>{offset=Math.max(0,offset-100);render()});prev.disabled=offset===0;const next=button("→",()=>{offset+=100;render()});next.disabled=offset+100>maxOffset||(total===null?len<100:offset+len>=total);add(container,add(bar,info,add(row,prev,next)))}
async function options(table){if(!refCache[table])refCache[table]=(await api("catalog/"+table+"?limit=200")).rows;return refCache[table]}
async function inputFor(f,value){
 const label=el("label",f.label,["textarea","json","file"].includes(f.type)?"wide":"");let node;
 if(f.type==="select"){node=el("select");for(const c of f.choices){let o=el("option",typeof c==="string"?c:c.label);o.value=typeof c==="string"?c:c.value;node.append(o)}}
 else if(["textarea","json"].includes(f.type))node=el("textarea");
 else{node=el("input");node.type=f.type==="ref"?"number":f.type}
 node.name=f.key;node.required=!!f.required;
 if(f.type==="checkbox"){node.checked=!!value}
 else if(f.type==="select"){if(value!==undefined&&value!==null)node.value=value;else node.selectedIndex=0;}
 else if(f.type!=="file"){node.value=f.type==="json"?JSON.stringify(value??{},null,2):value??""}
 if(f.min!==undefined)node.min=f.min;if(f.max!==undefined)node.max=f.max;if(f.step)node.step=f.step;
 if(f.type==="file")node.accept=".xlsx,.xls,.csv,.pdf";
 if(f.type==="ref"){
   node=el("select");node.name=f.key;node.required=!!f.required;
   const empty=el("option",f.required?"Выберите из справочника":"Не указано");empty.value="";node.append(empty);
   const search=el("input");search.type="search";search.placeholder="Поиск по названию или коду";search.setAttribute("aria-label","Поиск: "+f.label);
   let selected=value, seq=0;
   async function load(q=""){
     const ticket=++seq;
     const rows=(await api("catalog/"+f.table+"?limit=200&q="+encodeURIComponent(q))).rows;
     if(ticket!==seq)return;
     const keep=node.value||selected;
     if(keep&&!rows.some(r=>String(r.id)===String(keep))){
       try{rows.unshift(await api("catalog/"+f.table+"/"+keep))}catch{}
     }
     if(ticket!==seq)return;
     node.replaceChildren(empty);
     for(const r of rows){const o=el("option",r.name||r.raw_value||("#"+r.id));o.value=r.id;node.append(o)}
     node.value=keep||"";
   }
   node.onchange=()=>{selected=node.value};
   let timer;search.oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>load(search.value).catch(e=>notify(e.message)),250)};
   label.append(search);await load();
   if(f.table==="suppliers"){
     const create=button("+ Новый поставщик",async()=>{
       const name=window.prompt("Название нового поставщика");
       if(!name||!name.trim())return;
       try{const row=await api("catalog/suppliers",{method:"POST",body:{name:name.trim(),active:true}});selected=row.id;node.value="";search.value="";refCache={};await load();notify("Поставщик создан")}catch(e){notify(e.message)}
     });
     label.append(create);
   }
 }
 label.append(node);return label;
}
async function edit({title,fields,values={},action,label="Сохранить",intro}){
 if(dialog.open)dialog.close();$("#dialogTitle").textContent=title;$("#formError").textContent="";$("#submit").textContent=label;
 const fbox=$("#fields");fbox.replaceChildren();if(intro)fbox.append(intro);const grid=el("div",null,"formgrid");fbox.append(grid);
 for(const f of fields)grid.append(await inputFor(f,values[f.key]??f.default));
 $("#editor").onsubmit=async e=>{e.preventDefault();const submit=$("#submit");submit.disabled=true;$("#formError").textContent="";
   try{const data={};for(const f of fields){const n=e.target.elements[f.key];let v=n.value;if(f.type==="checkbox")v=n.checked;else if(["number","ref"].includes(f.type))v=v===""?null:Number(v);else if(f.type==="json")v=JSON.parse(v||"{}");else if(f.type==="file")v=n.files[0];data[f.key]=v}
     await action(data);dialog.close();notify("Сохранено");refCache={};await render();
   }catch(err){$("#formError").textContent=err.message}finally{submit.disabled=false}
 };
 dialog.showModal();
}
$("#close").onclick=$("#cancel").onclick=()=>dialog.close();
function catalogEdit(key,row){let s=schema[key];return edit({title:row?"Изменить запись · "+row.id:"Добавить · "+s.singular,fields:s.fields,values:row||{},action:data=>api("catalog/"+key+(row?"/"+row.id:""),{method:row?"PUT":"POST",body:data})})}
async function catalog(key,token){const s=schema[key],data=await api("catalog/"+key+"?q="+encodeURIComponent(query)+"&offset="+offset);if(token!==generation)return;
 heading(s.title,s.sub,button("+ Добавить",()=>catalogEdit(key),"primary"));const box=el("section",null,"surface"),bar=el("div",null,"surface-title"),search=el("input");search.placeholder="Поиск по названию или коду";search.value=query;
 const run=()=>{query=search.value;offset=0;render()};search.onkeydown=e=>{if(e.key==="Enter")run()};add(bar,search,button("Найти",run),el("span","Записей: "+data.total,"muted"));box.append(bar);
 const byKey=Object.fromEntries(s.fields.map(f=>[f.key,f]));let lookups={};
 for(const k of s.cols){if(byKey[k]?.type==="ref"){const t=byKey[k].table;lookups[k]=Object.fromEntries((await options(t)).map(r=>[r.id,r.name||r.raw_value]))}}
 if(token!==generation)return;
 const rows=data.rows.map(r=>[r.id,...s.cols.map(k=>typeof r[k]==="boolean"?tag(r[k]?"Да":"Нет",r[k]?"good":""):lookups[k]&&r[k]?lookups[k][r[k]]||"#"+r[k]:r[k]??"—"),button("Изменить",()=>catalogEdit(key,r))]);
 if(rows.length)box.append(table(["ID",...s.cols.map(k=>byKey[k]?.label||names[k]||k),""],rows));else box.append(el("div","Пока нет записей. Добавьте первую.","empty"));pageControls(box,rows.length,data.total);workspace.append(box);
}
async function overview(token){const [d,imports]=await Promise.all([api("summary"),api("import-dashboard")]);if(token!==generation)return;heading("Обзор каталога","Управляйте ассортиментом и готовьте данные для поиска закупок",button("+ Добавить каталог",()=>sourceEdit(false),"primary"));
 const metrics=el("div",null,"metrics");for(const [k,label] of [["products","Товаров"],["suppliers","Поставщиков"],["catalog_sources","Каталогов"],["pending","На проверке"]]){const n=el("div",null,"metric");add(n,el("span",label,"muted"),el("strong",d[k]),el("a","Открыть →","muted"));n.onclick=()=>location.hash=k==="catalog_sources"?"sources":k==="pending"?"review":k;metrics.append(n)}workspace.append(metrics);
 const card=el("section",null,"card");add(card,el("h2","Первые шаги"),el("p","Добавьте поставщика, загрузите каталог или укажите адрес товарной страницы. Затем проверьте извлечённые записи в разделе «На проверке».","muted"),add(el("div",null,"row"),button("Поставщики",()=>location.hash="suppliers"),button("Загрузить файл",()=>sourceEdit(false),"primary"),button("Добавить сайт",()=>sourceEdit(true))));workspace.append(card);
 const counts=el("section",null,"card");add(counts,el("h2","Состояние справочников"),table(["Справочник","Записей"],Object.entries(schema).map(([k,s])=>[s.title,d[k]])),el("p","Импорты в очереди или обработке: "+d.running,"muted"));workspace.append(counts);
 const t=imports.totals, panel=el("section",null,"card");
 add(panel,el("h2","Центр управления импортом · 7 дней"),el("p","Показатели запусков за период, не уникальные товары. Токены — по сохранённым ответам Gemini.","muted"));
 const im=el("div",null,"metrics");
 for(const [k,label] of [["jobs","Запусков"],["failed","Ошибок"],["unchanged","Без изменений"],["scheduled","Автозапусков"],["approved","Утверждений"],["pending","На проверку"],["ai_requests","AI-запросов"],["tokens","Токенов"],["ai_errors","Ошибок AI"]])im.append(add(el("div",null,"metric"),el("span",label,"muted"),el("strong",String(t[k]??0))));
 add(panel,im,el("p","Текущая очередь: "+(imports.queue.map(q=>q.status+": "+q.n).join(" · ")||"пуста"),"muted"),button("Обновить показатели",render));
 panel.append(table(["Каталог","Поставщик","Последний запуск","Утверждено","Ошибки страниц / AI","Следующий автозапуск"],imports.sources.map(s=>[s.name,s.supplier,statusTag(s.status),s.approved??"—",(s.page_errors??"—")+" / "+(s.ai_errors??"—"),s.auto_refresh&&s.next_refresh_at?new Date(s.next_refresh_at).toLocaleString("ru-RU"):"—"])));
 add(panel,el("p","Показано до 100 источников, ошибки первыми.","muted"),button("Каталоги и история",()=>location.hash="sources"));workspace.append(panel)
}
async function sourceEdit(site,source=null){const f=[ref("supplier_id","Поставщик","suppliers",true),field("name","Название каталога","text",{required:true}),site?field("url","HTTPS адрес сайта или каталога","url",{required:true}):field("file","Файл каталога","file",{required:true})];return edit({title:site?"Добавить сайт":"Загрузка каталога",fields:f,values:source||{},label:site?"Добавить источник":"Загрузить",action:async d=>{if(site){const s=await api("sources/website",{method:"POST",body:d});await api("sources/"+s.id+"/run",{method:"POST",body:{}})}else{const form=new FormData();for(const [k,v] of Object.entries(d))form.append(k,v);if(source)form.append("source_id",source.id);await api("import/upload",{method:"POST",body:form})}location.hash="sources"}})}
async function sources(token){const [rows,jobs]=await Promise.all([api("sources?offset="+offset),api("jobs?offset="+offset)]);if(token!==generation)return;
 heading("Каталоги и импорт","Источники данных, версии файлов и журнал обработки",add(el("div",null,"row"),button("+ Сайт",()=>sourceEdit(true)),button("+ Excel / PDF",()=>sourceEdit(false),"primary")));
 workspace.append(el("div","Excel, CSV и PDF загружаются в закрытую базу. Сайты анализируются по правилам интеллектуального импорта. Проверенные товары добавляются автоматически в режиме auto; спорные — на проверку.","notice"));
 const card=el("section",null,"surface");card.append(add(el("div",null,"surface-title"),el("h2","Источники"),el("span",null,"spacer"),button("Обновить",render)));
 if(rows.length)card.append(table(["ID","Каталог","Поставщик","Формат","Состояние","Автообновление","Действия"],rows.map(r=>[r.id,r.name,r.supplier,r.kind.toUpperCase(),statusTag(r.last_status),r.kind==="website"?add(el("div"),el("div",r.auto_refresh?"Каждые 24 ч · "+(r.next_refresh_at?new Date(r.next_refresh_at).toLocaleString("ru-RU"):"—"):"Выключено"),button(r.auto_refresh?"Выключить":"Включить",async()=>{try{await api("sources/"+r.id+"/schedule?enabled="+(!r.auto_refresh),{method:"POST"});render()}catch(e){notify(e.message)}})):"—",r.kind==="website"?button("Собрать",async()=>{try{await api("sources/"+r.id+"/run",{method:"POST",body:{}});notify("Добавлено в очередь");render()}catch(e){notify(e.message)}}):button("Новая версия",()=>sourceEdit(false,r))])));else card.append(el("div","Добавьте первый источник.","empty"));workspace.append(card,el("h2","История импортов"));
 const hist=el("section",null,"surface");if(jobs.length)hist.append(table(["ID","Источник","Состояние","Результат","Действия"],jobs.map(j=>[j.id,j.source+(j.scheduled?" · Авто":""),jobStatus(j),jobReport(j),jobActions(j)])));else hist.append(el("div","Импортов пока нет.","empty"));pageControls(hist,Math.max(rows.length,jobs.length));workspace.append(hist)
}
let filter="pending";
async function reviewEdit(r){
 const p=r.payload||{},intro=add(el("div",null,"notice"),el("strong",r.source+" · "+r.locator),el("pre",JSON.stringify(r.raw,null,2),"evidence"));
 const fields=[field("mode","Действие","select",{choices:[{value:"new",label:"Создать товар"},{value:"existing",label:"Привязать к существующему"}]}),ref("existing_product_id","ID существующего товара","products"),...schema.products.fields.map(f=>({...f,required:false})),field("identifier","Артикул"),field("identifier_kind","Тип артикула","select",{choices:["other","OEM","MPN","SKU"]}),field("price","Подтверждённая цена","number",{min:0,step:"0.0001"}),field("currency","Валюта")];
 const values={name:p.name||"",description:p.description||"",attributes:r.raw.specifications||{},identifier:p.identifier||"",identifier_kind:r.raw.identifier_kind||"other",currency:p.currency||"",mode:"new"};
 return edit({title:"Проверка товарной записи",fields,values,intro,label:"Утвердить",action:async d=>{let product=null;if(d.mode==="new"){product={};for(const f of schema.products.fields)product[f.key]=d[f.key];if(!product.name||!product.category_id)throw Error("Укажите название и категорию.");}else if(!d.existing_product_id)throw Error("Выберите товар для привязки.");await api("candidates/"+r.id+"/review",{method:"POST",body:{decision:"approve",existing_product_id:d.mode==="existing"?d.existing_product_id:null,product,identifier:d.identifier,identifier_kind:d.identifier_kind,price:d.price,currency:d.currency}})}})
}
async function review(token){const job=location.hash.split("/")[1],rows=await api("candidates?status="+filter+"&offset="+offset+(job?"&job_id="+encodeURIComponent(job):""));if(token!==generation)return;
 heading("На проверке","Подтвердите товары, артикулы и связи с поставщиками",button("Обновить",render));const tabs=el("div",null,"tabs");
 for(const [k,l] of [["pending","Ожидают проверки"],["approved","Утверждены"],["rejected","Отклонены"]])tabs.append(button(l,()=>{filter=k;offset=0;render()},filter===k?"selected":""));if(job)tabs.append(button("Все импорты",()=>location.hash="review"));workspace.append(tabs);
 if(!rows.length)workspace.append(el("div","В этой группе нет кандидатов.","empty"));
 const cards=el("div",null,"cards");for(const r of rows){let p=r.payload||{},c=el("article",null,"card");add(c,add(el("div",null,"row"),statusTag(r.status),el("span","№ "+r.id,"muted")),el("h2",p.name||"Требуется извлечение товара"),el("p",r.source+" · "+r.locator,"muted"),el("p",[p.brand,p.model,p.identifier].filter(Boolean).join(" · ")),r.raw.category?tag(r.raw.category,"good"):null,r.raw.review_reason?el("p",r.raw.review_reason,"muted"):null,sourceLink(r.raw.url),el("pre",JSON.stringify(r.raw,null,2),"evidence"));if(r.status==="pending")add(c,add(el("div",null,"row"),button("Проверить / утвердить",()=>reviewEdit(r),"primary"),button("Отклонить",async()=>{try{if(confirm("Отклонить эту запись?")){await api("candidates/"+r.id+"/review",{method:"POST",body:{decision:"reject"}});render()}}catch(e){notify(e.message)}},"danger")));cards.append(c)}workspace.append(cards);const bottom=el("div",null,"surface");pageControls(bottom,rows.length);workspace.append(bottom);
}
const nav=$("#nav");for(const [key,icon,label] of sections){if(key==="products"||key==="suppliers"||key==="sources")nav.append(el("div",key==="products"?"Номенклатура":key==="suppliers"?"Партнёры":"Обогащение","navlabel"));const a=el("a");a.href="#"+key;a.dataset.key=key;add(a,el("i",icon),el("span",label));nav.append(a)}
async function render(){const key=location.hash.slice(1).split("/")[0]||"overview",token=++generation;if(current!==key){current=key;offset=0;query=""}workspace.classList.toggle("workspace-wide",key==="tenders"||key==="platforms");refCache={};document.querySelectorAll("nav a").forEach(a=>a.classList.toggle("selected",a.dataset.key===key));$("#side").classList.remove("open");workspace.replaceChildren();try{if(schema[key])await catalog(key,token);else if(key==="sources")await sources(token);else if(key==="review")await review(token);else if(key==="knowledge")await knowledgeView(token);else if(key==="dictionary")await dictionaryView(token);else if(key==="tenders")await tenderView(token);else if(key==="platforms")await platformsView(token);else if(key==="ai")await aiSettings(token);else if(key==="results")await importResults(token);else await overview(token)}catch(e){if(token===generation)workspace.append(el("div",e.message,"notice"))}}
$("#menu").onclick=()=>$("#side").classList.toggle("open");window.addEventListener("hashchange",()=>{offset=0;render()});window.addEventListener("unhandledrejection",e=>{notify(e.reason.message);e.preventDefault()});render();

async function aiSettings(token){
 const data=await api("settings/gemini");const policy=await api("settings/import");const tenderPolicy=await api("settings/tender-ai");if(token!==generation)return;
 heading("Интеллектуальный импорт","Управление ассортиментом, фильтрацией и подключением Gemini");
 const card=el("section",null,"surface ai-panel"),form=el("form",null,"ai-form"),status=el("p",data.configured?"Ключ сохранён · соединение ещё не проверено":"API-ключ не задан","muted");
 const key=el("input");key.type="password";key.autocomplete="new-password";key.placeholder=data.configured?"Оставьте пустым, чтобы сохранить текущий ключ":"Введите API-ключ";
 const model=el("input");model.value=data.model;model.required=true;model.setAttribute("list","gemini-models");const choices=el("datalist");choices.id="gemini-models";
 const enabled=el("input");enabled.type="checkbox";enabled.checked=data.enabled;
 const link=el("a","Получить API-ключ в Google AI Studio");link.href="https://aistudio.google.com/apikey";link.target="_blank";link.rel="noopener noreferrer";
 const message=el("p",null,"notice");message.setAttribute("role","status");
 const save=el("button","Сохранить настройки","primary");save.type="submit";
 const check=button("Проверить подключение",async()=>{check.disabled=true;try{const r=await api("settings/gemini/check",{method:"POST",body:{}});status.textContent=r.ok?"Ключ и сохранённая модель доступны":"Ошибка подключения";message.textContent=diagnosticText(r)}catch(e){message.textContent=e.message}finally{check.disabled=false}});
 const generationCheck=button("Тест генерации JSON",async()=>{generationCheck.disabled=true;message.textContent="Проверяем реальный запрос к сохранённой модели…";try{const r=await api("settings/gemini/generate-check",{method:"POST",body:{}});status.textContent=r.ok?"Генерация подтверждена · "+r.model:"Ошибка генерации";message.textContent=diagnosticText(r)+(r.usage?.totalTokenCount?" · Токенов: "+r.usage.totalTokenCount:"")}catch(e){message.textContent=e.message}finally{generationCheck.disabled=false}});
 const quotaLink=el("a","Квоты и лимиты Google AI Studio");quotaLink.href="https://aistudio.google.com/rate-limit";quotaLink.target="_blank";quotaLink.rel="noopener noreferrer";
 const reveal=button("Показать",()=>{key.type=key.type==="password"?"text":"password";reveal.textContent=key.type==="password"?"Показать":"Скрыть"});
 const models=button("Загрузить модели / проверить ключ",async()=>{models.disabled=true;try{const r=await api("settings/gemini/models",{method:"POST",body:{key:key.value.trim()}});choices.replaceChildren();for(const name of r.models){const o=el("option");o.value=name;choices.append(o)}const ranked=(r.models||[]).map(name=>({name,m:/^gemini-(\d+)(?:\.(\d+))?-flash(-lite)?$/.exec(name)})).filter(x=>x.m).sort((a,b)=>Number(b.m[1])-Number(a.m[1])||Number(b.m[2]||0)-Number(a.m[2]||0)||Number(Boolean(b.m[3]))-Number(Boolean(a.m[3])));if(r.ok&&!r.models.includes(model.value)&&ranked.length)model.value=ranked[0].name;message.textContent=diagnosticText(r)+(ranked.length?" · Рекомендуемая: "+ranked[0].name:"")+(r.ok?" · Доступно моделей: "+r.models.length:"");status.textContent=r.ok?"Ключ принят · список моделей получен":"Не удалось получить модели"}catch(e){message.textContent=e.message}finally{models.disabled=false}});
 const clear=button("Удалить ключ",async()=>{if(!confirm("Удалить сохранённый ключ и отключить Gemini?"))return;try{await api("settings/gemini",{method:"PUT",body:{key:"",model:model.value,enabled:false,clear:true}});render()}catch(e){message.textContent=e.message}});
 form.onsubmit=async e=>{e.preventDefault();save.disabled=true;try{await api("settings/gemini",{method:"PUT",body:{key:key.value.trim(),model:model.value.trim(),enabled:enabled.checked}});key.value="";notify("Настройки сохранены");render()}catch(e){message.textContent=e.message}finally{save.disabled=false}};
 add(form,add(el("label"),el("span","API-ключ"),add(el("div",null,"ai-key"),key,reveal)),link,add(el("label"),el("span","Модель Gemini"),model,choices),models,el("p","При недоступности сохранённой модели во время импорта BERJA может один раз попробовать стабильную резервную Flash / Flash-Lite. При исчерпании квоты переключения нет.","muted"),add(el("label",null,"ai-toggle"),enabled,el("span","Разрешить анализ публичных сайтов поставщиков")),el("p","Частные Excel и PDF не отправляются. Публичные PDF сайта могут анализироваться Gemini. Проверка доступности модели не выполняет генерацию; тест JSON выполняет один небольшой реальный запрос.","muted"),add(el("div",null,"row"),save,check,generationCheck,clear),quotaLink,message);
 add(card,el("h2","Google Gemini"),status,form);workspace.append(importPolicyPanel(policy),card);
 const tenderCard=el("section",null,"surface ai-panel");
 const tenderForm=el("form",null,"ai-form");
 const tenderEnabled=el("input");tenderEnabled.type="checkbox";tenderEnabled.checked=tenderPolicy.enabled;
 const minimum=el("input");minimum.type="number";minimum.min="1";minimum.max="100";minimum.value=tenderPolicy.minimum_match_weight;
 const background=el("input");background.type="checkbox";background.checked=Boolean(tenderPolicy.auto_scan_enabled);
 const dailyBudget=el("input");dailyBudget.type="number";dailyBudget.min="1";dailyBudget.max="500";dailyBudget.value=tenderPolicy.daily_attempt_limit||400;
 const instruction=el("textarea");instruction.value=tenderPolicy.instruction;instruction.rows=12;instruction.maxLength=10000;
 const saveTender=el("button","Сохранить правила оценки","primary");saveTender.type="submit";
 const tenderStatus=el("p",tenderPolicy.enabled?(tenderPolicy.auto_scan_enabled?"Автооценка кандидатов и фоновая проверка включены.":"Автооценка словарных кандидатов включена."):"Автооценка выключена.","muted");
 tenderForm.onsubmit=async e=>{e.preventDefault();saveTender.disabled=true;try{await api("settings/tender-ai",{method:"PUT",body:{enabled:tenderEnabled.checked,minimum_match_weight:Number(minimum.value),instruction:instruction.value,auto_scan_enabled:background.checked,daily_attempt_limit:Number(dailyBudget.value)}});notify("Правила оценки сохранены");render()}catch(err){notify(err.message)}finally{saveTender.disabled=false}};
 add(tenderForm,add(el("label",null,"ai-toggle"),tenderEnabled,el("span","Включить Gemini как второй этап оценки тендеров")),add(el("label"),el("span","Минимальный вес словарного совпадения"),minimum),add(el("label",null,"ai-toggle"),background,el("span","Автоматически проверять остальные активные закупки, включая «Без совпадений»")),add(el("label"),el("span","Бюджет обработок в сутки (по времени квот Google)"),dailyBudget),add(el("label"),el("span","Техническое задание и правила оценки"),instruction),el("p","Словарные кандидаты и ручные задания проверяются первыми. Фоновая проверка добавляет остальные неоценённые лоты включённых площадок. Подтверждённо подходящие Gemini лоты поднимаются в «Перспективные»; ручные решения главнее AI. Неизменившиеся лоты не пересылаются повторно; исходные закупки не удаляются. Ответы показываются отдельно от вашей ручной оценки.","muted"),saveTender,tenderStatus);
 if(tenderPolicy.last_error_code){
   const until=tenderPolicy.pause_until?new Date(tenderPolicy.pause_until).toLocaleString("ru-RU"):"повторного запуска";
   const pause=el("p",tenderPolicy.last_error_code==="DAILY_BUDGET"?`Дневной бюджет BERJA исчерпан. Очередь сохранена; продолжение после ${until}.`:`Очередь Gemini: ${tenderPolicy.last_error_code}. Пауза до ${until}. Проверьте квоты проекта в Google AI Studio.`,"notice");
   const resume=button("Возобновить очередь",async()=>{resume.disabled=true;try{await api("settings/tender-ai/resume",{method:"POST",body:{}});notify("Пауза снята; следующий запрос проверит доступность Gemini");render()}catch(e){notify(e.message)}finally{resume.disabled=false}});
   const quota=tenderPolicy.last_error_details||{};
   if(quota.quotaId||quota.quotaMetric||quota.quotaValue!==undefined)pause.append(el("small",`Квота: ${quota.quotaId||quota.quotaMetric||"не указана"} · Лимит: ${quota.quotaValue??"не указан"}`,"muted"));
   tenderForm.append(pause,resume);
 }
 tenderForm.append(el("p",`Обработок сегодня: ${tenderPolicy.daily_attempts||0} / ${tenderPolicy.daily_attempt_limit||400} · В очереди: ${tenderPolicy.queued||0}. Повторы и кеш учитываются консервативно. Бюджет не учитывает другие приложения и импорт поставщиков в том же проекте Google.`,"muted"));
 tenderForm.append(el("p","Очередь оценок отправляет не чаще одного задания каждые 15 секунд. При квоте делает паузу; до трёх попыток на задание. Суточная или нулевая квота требует проверки Google AI Studio.","muted"));
 add(tenderCard,el("h2","AI-оценка закупок"),tenderForm);workspace.append(tenderCard);
}

function sourceLink(url){
 if(!url)return null;
 try{const u=new URL(url);if(u.protocol!=="https:"||u.username||u.password)return null;const a=el("a","Открыть первоисточник","source-link");a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";return a}catch{return null}
}
function jobReport(j){
 const r=j.report||{}, box=el("div",null,"job-report");
 if(!r.version){box.textContent=j.candidates+" кандидатов";return box}
 add(box,add(el("div",null,"row"),tag("Авто: "+r.approved,"good"),tag("На проверку: "+r.pending,r.pending?"warn":""),tag("Отсеяно: "+r.filtered),tag("Дубли: "+r.duplicates)));
 if(r.pages)add(box,el("p","Страниц: "+r.pages+" · AI-запросов: "+r.ai_requests,"muted"));
 if(r.ai_skipped||r.ai_errors||r.page_errors||r.parse_errors||r.limit_reached||r.candidate_limit)add(box,el("p",[
 r.ai_skipped?"Без AI: "+r.ai_skipped:null,r.ai_errors?"Ошибки AI: "+r.ai_errors:null,r.page_errors?"Ошибки страниц: "+r.page_errors:null,r.parse_errors?"Ошибки разбора: "+r.parse_errors:null,
 r.limit_reached||r.candidate_limit?"Достигнут лимит обхода/кандидатов":null].filter(Boolean).join(" · "),"import-warning"));
 if(r.duplicate_of)add(box,el("p","Снимок уже обработан в импорте №"+r.duplicate_of,"muted"));
 return box;
}
function jobActions(j){
 const box=el("div",null,"row");
 add(box,button("Результаты импорта",()=>{location.hash="results/"+j.id},"primary"));
 if(j.status==="failed")add(box,el("span",j.error,"break"),button("Повторить",async()=>{try{await api("jobs/"+j.id+"/retry",{method:"POST",body:{}});render()}catch(e){notify(e.message)}}));
 if(j.status==="review")add(box,button("Проверить",()=>{filter="pending";location.hash="review/"+j.id}));
 if(j.report?.approved)add(box,button("Утверждены",()=>{filter="approved";location.hash="review/"+j.id}));
 if(j.kind==="website"&&j.document_id&&["review","complete","duplicate","failed"].includes(j.status))add(box,button("Обработать снимок",async()=>{try{await api("jobs/"+j.id+"/reprocess",{method:"POST",body:{}});notify("Снимок добавлен в очередь");render()}catch(e){notify(e.message)}}));
 return box;
}
function importPolicyPanel(data){
 const card=el("section",null,"surface ai-panel policy-panel"), form=el("form",null,"ai-form");
 const metrics=el("div",null,"policy-summary");
 const mode=el("select");for(const [value,label] of [["auto","Автоматический (auto)"],["manual","Ручное подтверждение"]]){const o=el("option",label);o.value=value;mode.append(o)}mode.value=data.mode;
 const pages=el("input");pages.type="number";pages.min=1;pages.max=100;pages.required=true;pages.value=data.max_pages;
 add(metrics,add(el("label"),el("span","Режим утверждения"),mode),add(el("label"),el("span","Лимит страниц на сайт"),pages));
 const categories=el("div",null,"policy-categories"),checks=[];
 for(const name of data.available_categories){const check=el("input");check.type="checkbox";check.checked=data.categories.includes(name);checks.push([name,check]);add(categories,add(el("label",null,"policy-category"),check,el("span",name)))}
 const prompt=el("textarea");prompt.value=data.instruction;prompt.maxLength=4000;prompt.required=true;prompt.rows=6;
 const status=el("p",null,"notice");status.setAttribute("role","status");
 const save=el("button","Сохранить правила","primary");save.type="submit";
 form.onsubmit=async e=>{e.preventDefault();const selected=checks.filter(([,c])=>c.checked).map(([name])=>name);if(!selected.length){status.textContent="Выберите хотя бы одну категорию.";return}save.disabled=true;try{await api("settings/import",{method:"PUT",body:{mode:mode.value,max_pages:Number(pages.value),categories:selected,instruction:prompt.value}});status.textContent="Правила сохранены. Применяются к следующим запускам импорта.";notify("Настройки сохранены")}catch(e){status.textContent=e.message}finally{save.disabled=false}};
 add(form,metrics,el("h3","Товарные направления"),categories,add(el("label"),el("span","Инструкция AI"),prompt),el("div","Защита включена: первоисточник обязателен, неподтверждённые данные и конфликты не утверждаются, цены не перезаписываются. Частные загруженные Excel и PDF не отправляются в Gemini.","notice"),save,status);
 add(card,add(el("div",null,"policy-heading"),el("h2","Правила импорта"),tag("Проверка источников","good")),el("p","Настройте, какие товары BERJA должен извлекать и добавлять в справочник.","muted"),form);
 return card;
}

function jobStatus(j){
 const r=j.report||{};
 if(j.status==="complete"&&(r.ai_skipped||r.ai_errors||r.page_errors||r.parse_errors||r.limit_reached||r.candidate_limit))return tag("Частично обработан","warn");
 if(j.status==="complete" && j.report?.version>=2 && !j.candidates)return tag("Нет новых товаров","warn");
 return statusTag(j.status);
}

function diagnosticText(r){
 return [r.code,r.http_status?"HTTP "+r.http_status:null,r.message,r.advice,r.retry_after_seconds!=null?"Повтор через "+r.retry_after_seconds+" с":null,
 r.details?Object.entries(r.details).map(([k,v])=>k+": "+v).join(" · "):null].filter(Boolean).join(" · ")
}
function resultMetric(label,value,kind=""){
 return add(el("div",null,"result-metric "+kind),el("span",label,"muted"),el("strong",String(value??0)))
}
function resultSection(title,content){
 return add(el("section",null,"surface result-section"),add(el("div",null,"surface-title"),el("h2",title)),content)
}
function resultLink(url,label){
 const a=sourceLink(url);if(a&&label)a.textContent=label;return a
}
async function importResults(token){
 const id=location.hash.split("/")[1];
 if(!/^\d+$/.test(id||""))throw Error("Выберите импорт в истории.");
 const data=await api("jobs/"+id+"/results?offset="+offset);
 if(token!==generation)return;
 const j=data.job,r=j.report||{},counts=data.counts||{};
 add(workspace,add(el("div",null,"row result-breadcrumb"),button("← История импортов",()=>location.hash="sources"),jobStatus({...j,candidates:data.total})));
 heading("Результаты импорта №"+id,j.source,button("Обновить",render));
 if(j.source_url){const a=resultLink(j.source_url,j.source_url);if(a)workspace.append(a)}
 const metrics=el("div",null,"result-metrics");
 for(const [label,value,kind] of [["Страниц HTML",r.pages],["Файлов",r.documents_found??r.documents],["Извлечено напрямую",r.found_direct],["Извлечено Gemini",r.found_ai],["Утверждено",counts.approved,"positive"],["На проверке",counts.pending,"warning"],["Отсеяно",r.filtered],["Дубликаты",r.duplicates]])metrics.append(resultMetric(label,value,kind));
 workspace.append(metrics);
 if(r.duplicate_of)workspace.append(add(el("div",null,"notice"),el("span","Снимок уже был обработан."),button("Открыть предыдущий результат",()=>location.hash="results/"+r.duplicate_of)));
 if(!r.version||r.version<2)workspace.append(el("div","Для старых импортов подробные причины ошибок не записывались. Обработайте сохранённый снимок новой версией, чтобы получить диагностику.","notice"));
 const events=r.events||[];
 if(j.error||events.length||r.ai_skipped){
    const stack=el("div",null,"diagnostics-list");
    if(j.error)stack.append(el("div",j.error,"notice"));
    for(const e of events){
      const item=el("article",null,"diagnostic-card "+(e.severity==="warning"?"warning":"error"));
      add(item,add(el("div",null,"row"),tag(e.stage==="gemini"?"Gemini":e.stage==="document"?"Документ":e.stage==="parse"?"Парсер":"Сайт / импорт",e.severity==="warning"?"warn":"bad"),tag(e.code),e.http_status?tag("HTTP "+e.http_status):null),
       el("strong",e.message),e.advice?el("p",e.advice,"muted"):null,e.retry_after_seconds!=null?el("p","Рекомендация Google: повтор через "+e.retry_after_seconds+" с","muted"):null,
       e.details?el("p",Object.entries(e.details).map(([k,v])=>k+": "+v).join(" · "),"break muted"):null,
       e.url?resultLink(e.url,e.url):null,e.locator?el("p",e.locator,"muted"):null);
      stack.append(item)
    }
    if(r.events_omitted)stack.append(el("p","Дополнительных событий: "+r.events_omitted,"muted"));
    workspace.append(resultSection("Ошибки и предупреждения",stack))
 }
 const actions=el("div",null,"row result-actions");
 if(j.kind==="website"&&j.document_id&&["review","complete","duplicate","failed"].includes(j.status))add(actions,button("Обработать сохранённый снимок",async()=>{try{const n=await api("jobs/"+id+"/reprocess",{method:"POST",body:{}});location.hash="results/"+n.id}catch(e){notify(e.message)}},"primary"));
 if(counts.pending)add(actions,button("Перейти к проверке",()=>{filter="pending";location.hash="review/"+id}));
 if(counts.approved)add(actions,button("Утверждённые записи",()=>{filter="approved";location.hash="review/"+id}));
 workspace.append(actions);
 const products=el("div",null,"result-products");
 if(!data.rows.length)products.append(el("div",j.status==="processing"||j.status==="queued"?"Обработка ещё не завершена. Обновите отчёт.":"В данном импорте нет новых товарных записей. Проверьте диагностику и причины фильтрации.","empty"));
 for(const row of data.rows){
    const p=row.payload||{},spec=row.specifications||{},box=el("article",null,"result-product");
    add(box,add(el("div",null,"row"),statusTag(row.status),row.method?tag({"html-card":"HTML-карточка","json-ld":"JSON-LD","gemini":"Gemini","table":"Таблица"}[row.method]||row.method):null,row.category?tag(row.category):null),
      el("h3",p.name||row.product_name||"Нераспознанная запись"),
      el("p",[p.brand,p.model,p.identifier].filter(Boolean).join(" · "),"muted"),
      p.description?el("p",p.description,"break"):null,
      row.product_id?el("p","Товар в справочнике №"+row.product_id,"muted"):null,
      row.review_reason?el("p",row.review_reason,"import-warning"):null,
      row.notice?el("p",row.notice,"import-warning"):null,
      resultLink(row.product_url||row.url,"Карточка на сайте"));
    if(Object.keys(spec).length){const det=el("details",null,"result-specs");det.append(el("summary","Характеристики ("+Object.keys(spec).length+")"));for(const [k,v] of Object.entries(spec))det.append(add(el("div",null,"spec-row"),el("span",k,"muted"),el("strong",String(v))));box.append(det)}
    if(row.sources?.length>1){const det=el("details");det.append(el("summary","Первоисточники ("+row.sources.length+")"));for(const u of row.sources){const a=resultLink(u,u);if(a)det.append(a)}box.append(det)}
    products.append(box)
 }
 const productSection=resultSection("Извлечённая номенклатура · "+data.total,products);pageControls(productSection,data.rows.length,data.total);workspace.append(productSection);
 if(r.page_results?.length){const list=el("div",null,"result-pages");list.append(table(["Страница / файл","Карточки","Напрямую","Gemini","Отсеяно","Пропущено","Ошибки"],r.page_results.map(p=>[resultLink(p.url,p.url)||p.url,p.advertised_cards!=null?p.cards+" / "+p.advertised_cards:p.cards,p.direct,p.ai,p.filtered,p.skipped,p.errors])));workspace.append(resultSection("Обработанные страницы и документы",list))}
 const reasons=el("div",null,"diagnostics-list");
 for(const [k,v] of Object.entries(r.filter_reasons||{}))reasons.append(add(el("div",null,"spec-row"),el("span",k),tag(String(v))));
 if(r.gemini_model)reasons.append(el("p","Модель: "+r.gemini_model+" · AI-запросов: "+r.ai_requests+" / "+(r.ai_request_limit||100),"muted"));
 if(r.ai_usage?.totalTokenCount)reasons.append(el("p","Токены Gemini (по ответам API): "+r.ai_usage.totalTokenCount+"; запросы: "+r.ai_requests,"muted"));
 if(r.ai_usage?.proposals!=null)reasons.append(el("p","Предложено Gemini: "+r.ai_usage.proposals+" · Не подтвердилось при проверке: "+(r.ai_usage.rejected_proposals||0),"muted"));
 if(r.ai_requests||r.ai_skipped){const quota=el("a","Проверить реальные квоты проекта в Google AI Studio","source-link");quota.href="https://aistudio.google.com/rate-limit";quota.target="_blank";quota.rel="noopener noreferrer";reasons.append(quota)}
 if(reasons.childNodes.length)workspace.append(resultSection("Причины фильтрации и расход AI",reasons));
}

const knowledgeKinds={manufacturer:"Производители / марки",supplier:"Поставщики",series:"Серии",model:"Модели",part:"Артикулы",term:"Поисковые понятия"};
let knowledgeKind="all",knowledgeReport=null;
async function knowledgeView(token){
 const data=await api("knowledge?offset="+offset+"&kind="+knowledgeKind+"&q="+encodeURIComponent(query));if(token!==generation)return;
 heading("База знаний","Марки, техника и номера деталей из подтверждённых источников пользователя",button("Обновить",render));
 const counts=Object.fromEntries(data.counts.map(c=>[c.kind,c.n]));
 const metrics=el("div",null,"result-metrics");
 for(const k of ["manufacturer","model","part","term"])metrics.append(resultMetric(knowledgeKinds[k],counts[k]||0));
 workspace.append(metrics);
 const file=el("input");file.type="file";file.accept=".json,application/json";
 const upload=button("Импортировать пакет",async()=>{
   if(!file.files[0]){notify("Выберите файл BERJA JSON");return}
   upload.disabled=true;
   try{
     const form=new FormData();form.append("file",file.files[0]);
     knowledgeReport=await api("knowledge/import",{method:"POST",body:form});
     offset=0;query="";knowledgeKind="all";notify("База знаний обновлена");render()
   }catch(e){upload.disabled=false;notify(e.message)}
 },"primary");
 const importBox=add(el("section",null,"card"),el("h2","Импорт частного пакета BERJA"),el("p","Загрузите подготовленный JSON v1. Пакет хранится в PostgreSQL на вашем сервере, не отправляется в Gemini и не создаёт цен, остатков или подтверждённых связей OEM.","muted"),add(el("div",null,"row tender-filter"),file,upload));
 if(knowledgeReport){const r=knowledgeReport;importBox.append(el("p",`Получено: ${r.received} · Добавлено: ${r.inserted} · Обновлено: ${r.updated} · Без изменений: ${r.unchanged}`,"notice"))}
 workspace.append(importBox);
 const search=el("input");search.type="search";search.placeholder="Марка, модель, номер, название";search.value=query;
 const select=el("select");for(const [k,label] of [["all","Все записи"],...Object.entries(knowledgeKinds)]){const o=el("option",label);o.value=k;select.append(o)}select.value=knowledgeKind;
 const apply=()=>{query=search.value;knowledgeKind=select.value;offset=0;render()};select.onchange=apply;search.onkeydown=e=>{if(e.key==="Enter")apply()};
 const evidence=r=>{
   const det=el("details");det.append(el("summary","Источники ("+r.evidence.length+")"));
   for(const e of r.evidence)det.append(add(el("div",null,"knowledge-evidence"),el("strong",e.document),el("small",e.locator,"muted"),e.detail?el("p",e.detail,"evidence"):null));
   return det
 };
 const item=r=>{
   const node=add(el("div",null,"knowledge-title"),el("strong",r.name),r.code!==r.name?el("small",r.code,"muted"):null);
   if(r.aliases.length)node.append(el("small","Варианты: "+r.aliases.join(", "),"muted"));
   if(r.description)node.append(el("small",r.description,"muted"));
   if(r.website)node.append(resultLink(r.website,"Сайт из справочника"));
   return node
 };
 const toggle=r=>button(r.enabled?"Исключить":"Включить",async()=>{try{await api("knowledge/"+r.id+"/enabled",{method:"PUT",body:{enabled:!r.enabled}});render()}catch(e){notify(e.message)}});
 const lots=add(el("section",null,"surface result-section"),add(el("div",null,"surface-title"),el("h2","Записи"),search,select,button("Найти",apply)),
   data.rows.length?table(["Тип","Марка","Название / номер","Категория","Доказательства","Поиск"],data.rows.map(r=>[knowledgeKinds[r.kind]||r.kind,r.brand||"Не указана",item(r),r.category||"—",evidence(r),add(el("div",null,"tender-action"),tag(r.enabled?"Включено":"Исключено",r.enabled?"good":""),toggle(r))])):el("div","Нет записей по выбранному фильтру.","empty"));
 pageControls(lots,data.rows.length,data.total);workspace.append(lots);
}

let tenderRuleOffset=0,editingTenderRuleId=null;
async function dictionaryView(token){
 const [d,ruleData]=await Promise.all([
   api("search-dictionary?offset="+offset+"&q="+encodeURIComponent(query)),
   api("tender-search-rules?offset="+tenderRuleOffset+"&q="+encodeURIComponent(query))
 ]);if(token!==generation)return;
 heading("Поисковый словарь","Термины и правила из базы данных: меняйте охват без выпуска новой версии кода");
 const search=el("input");search.placeholder="Найти термин или правило";search.value=query;
 workspace.append(add(el("div",null,"row"),search,button("Поиск",()=>{query=search.value;offset=0;tenderRuleOffset=0;render()})));
 const sample=el("textarea");sample.placeholder="Вставьте текст тендера для проверки";const out=el("div");
 workspace.append(add(el("section",null,"card"),el("h2","Проверка словарного поиска"),sample,button("Проверить",async()=>{try{const r=await api("search-dictionary/preview",{method:"POST",body:{text:sample.value}});out.replaceChildren(el("p","Максимальный вес совпадения: "+r.score),r.exclusion_reason?el("p","Исключено: "+r.exclusion_reason,"import-warning"):el("p","Правило исключения не сработало.","muted"),table(["Термин","Тип","Вес","Группа"],r.hits.map(h=>[h.term,h.kind,h.weight,h.category||"—"])))}catch(e){notify(e.message)}}),out));
 workspace.append(table(["Термин","Тип","Вес","Группа"],d.rows.map(t=>[t.term,t.kind,t.weight,t.category||"—"])));
 pageControls(workspace,d.rows.length,d.total);

 const typeNames={include:"Искать",exclude:"Исключать",allow:"Разрешённое исключение",context:"Контекст рядом"};
 const form=el("form",null,"surface result-section");
 const editingRule=editingTenderRuleId?ruleData.rows.find(r=>r.id===editingTenderRuleId):null;
 const ruleType=el("select");for(const [v,label] of Object.entries(typeNames)){const o=el("option",label);o.value=v;ruleType.append(o)}
 if(editingRule)ruleType.value=editingRule.rule_type;
 const group=el("input");group.placeholder="Группа, например: Промышленные компрессоры";group.required=true;if(editingRule)group.value=editingRule.group_name;
 const term=el("input");term.placeholder="Фраза или вариант написания";term.required=true;if(editingRule)term.value=editingRule.term;
 const category=el("input");category.placeholder="Категория для поискового термина (необязательно)";if(editingRule)category.value=editingRule.category;
 const weight=el("input");weight.type="number";weight.min="0";weight.max="100";weight.value=editingRule?String(editingRule.weight):"65";
 const language=el("select");for(const [v,label] of [["ru","Русский"],["uz_lat","Узбекский, латиница"],["uz_cyrl","Узбекский, кириллица"],["en","Английский"],["brand","Марка"],["und","Не указано"]]){const o=el("option",label);o.value=v;language.append(o)}if(editingRule)language.value=editingRule.language;
 const reason=el("input");reason.placeholder="Код причины для исключения, например excluded_repair";if(editingRule)reason.value=editingRule.reason_code;
 const saveRule=el("button",editingRule?"Сохранить правило":"Добавить правило","primary");saveRule.type="submit";
 const cancelEdit=editingRule?button("Отмена",()=>{editingTenderRuleId=null;render()}):null;
 const instruction=el("p","«Разрешённое исключение» отменяет исключение в той же группе. «Контекст рядом» разрешает совпадение только если слова этой группы стоят рядом с исключённым термином. Например, ремонт компрессора можно разрешить внутри группы ремонт.","muted");
 form.onsubmit=async e=>{e.preventDefault();saveRule.disabled=true;try{
   await api("tender-search-rules"+(editingRule?"/"+editingRule.id:""),{method:editingRule?"PUT":"POST",body:{rule_type:ruleType.value,group_name:group.value.trim(),term:term.value.trim(),category:category.value.trim(),weight:Number(weight.value),language:language.value,reason_code:reason.value.trim(),enabled:editingRule?editingRule.enabled:true}});
   editingTenderRuleId=null;term.value="";notify(editingRule?"Правило словаря обновлено":"Правило словаря добавлено");render()
 }catch(err){notify(err.message)}finally{saveRule.disabled=false}};
 add(form,el("h2",editingRule?"Изменить правило словаря":"Добавить правило словаря"),add(el("div",null,"rank-selects"),ruleType,group,term,category,weight,language,reason),instruction,saveRule,cancelEdit);
 workspace.append(form);

 const typeName=r=>typeNames[r.rule_type]||r.rule_type;
 const rows=ruleData.rows.map(r=>{
   const edit=button("Изменить",()=>{editingTenderRuleId=r.id;render()});
   const state=button(r.enabled?"Выключить":"Включить",async()=>{
     try{await api("tender-search-rules/"+r.id,{method:"PUT",body:{...r,enabled:!r.enabled}});render()}catch(err){notify(err.message)}
   });
   const remove=button("Удалить",async()=>{if(!confirm("Удалить правило «"+r.term+"»?"))return;try{await api("tender-search-rules/"+r.id,{method:"DELETE",body:{}});render()}catch(err){notify(err.message)}},"feedback-clear");
   return [typeName(r),r.group_name,r.term,r.language,r.category||"—",r.weight,add(el("div",null,"tender-action"),tag(r.enabled?"Включено":"Выключено",r.enabled?"good":""),edit,state,remove)]
 });
 const ruleBox=add(el("section",null,"surface result-section"),el("h2","Правила отбора и исключения"),el("p","Группы, ключевые слова и исключения хранятся в базе данных. Изменения сразу влияют на словарный поиск; Gemini получит актуальные правила при следующей оценке лота.","muted"),
   rows.length?table(["Действие","Группа","Термин","Язык","Категория","Вес","Управление"],rows):el("p","Нет правил по фильтру.","empty"));
 const pager=add(el("div",null,"row"),el("span","Правил: "+ruleData.total,"muted"));
 if(tenderRuleOffset>0)pager.append(button("Назад",()=>{tenderRuleOffset=Math.max(0,tenderRuleOffset-100);render()}));
 if(tenderRuleOffset+ruleData.rows.length<ruleData.total)pager.append(button("Далее",()=>{tenderRuleOffset+=100;render()}));
 ruleBox.append(pager);workspace.append(ruleBox);
}
let tenderScope="all",tenderIncludeDisabled=false,tenderPriority="relevant",tenderCategory="",tenderSource="",tenderSort="priority",tenderAiFilter="all";
const priorityNames={high:"Высокий приоритет",promising:"Перспективные",review:"На анализ",no_match:"Без совпадений",rejected:"Не подходят"};
const priorityReasons={manual_reject:"Отмечено вами как неподходящее",manual_suitable:"Подтверждено вами",ai_relevant:"Gemini подтвердил соответствие профилю",strong_identity:"Модель / артикул из справочника",specific_match:"Совпадение по номенклатуре",ambiguous_match:"Бренд, общий термин или неоднозначный номер",no_match:"В справочнике пока нет совпадений",excluded_rental:"Аренда и техника под работы исключены по настройке поиска",excluded_scope:"Категория исключена по настройке поиска",excluded_repair:"Ремонт исключён; промышленный компрессор или поставка запчастей разрешены словарным исключением",standalone_side_cutter:"«Бокорезы» без контекста ковша, отвала или экскаватора"};
function tenderJobInfo(j){
 if(!j.job_status&&!j.status)return el("span","Не запускался","muted");
 const r=j.report||{},status=j.job_status||j.status,box=el("div",null,"tender-job");
 box.append(statusTag(status==="partial"?"partial":status));
 if(status==="partial")box.firstChild.textContent="Частично";
 if(status==="cancelled")box.firstChild.textContent="Отменён";
 if(j.finished_at)box.append(el("small",new Date(j.finished_at).toLocaleString("ru-RU"),"muted"));
 if(["complete","partial","failed"].includes(status))box.append(el("small",`Получено: ${r.received||0} · Новых: ${r.inserted||0} · Ошибок: ${r.invalid||0}`,"muted"));
 const details=el("details",null,"job-details");
 details.append(el("summary","Подробности сбора"));
 const body=el("div",null,"job-report-details");
 if(["complete","partial","failed"].includes(status))body.append(el("small",`${r.mode==="file"?"Из файла":"Страниц: "+(r.pages||0)} · Получено: ${r.received||0} · Новых: ${r.inserted||0} · Обновлено: ${r.updated||0} · Без изменений: ${r.unchanged||0} · Отсеяно: ${r.excluded||0}`,"muted"));
 if(r.missing_deadline||r.truncated_positions)body.append(el("small",`Без срока: ${r.missing_deadline||0} · Сокращённых перечней: ${r.truncated_positions||0}`,"muted"));
 if(r.invalid||r.duplicates)body.append(el("small",`Некорректных: ${r.invalid||0} · Повторов: ${r.duplicates||0}`,"muted"));
 const reasons={NO_ID:"Нет ID",NO_TITLE:"Нет названия",NO_STATUS_OR_TYPE:"Нет статуса или типа",BAD_RECORD:"Некорректная запись",BAD_SOURCE_URL:"Для части карточек TenderInfo не нашлась ссылка на первоисточник",BAD_DATE:"Некорректная дата",BAD_DATE_ORDER:"Срок раньше даты публикации",VALUE_TOO_LONG:"Слишком длинное значение",UNSAFE_NUMBER:"Неточный числовой ID",BAD_VALUE:"Недопустимое значение",FORMULA:"Формула вместо значения",DUPLICATE_CONFLICT:"Противоречащие строки с одним номером"};for(const [key,n] of Object.entries(r.invalid_reasons||{}))body.append(el("small",(reasons[key]||key)+": "+n,"muted"));
 if(r.conflicts)body.append(el("small","Не перезаписаны записи другого происхождения: "+r.conflicts,"tender-error"));
 if(r.invalid_rows?.length){
   const invalid=add(el("details"),el("summary","Ошибки строк ("+r.invalid_rows.length+")"));
   for(const entry of r.invalid_rows)invalid.append(el("small","Строка "+entry.row+": "+(reasons[entry.reason]||entry.reason),"muted"));
   body.append(invalid)
 }
 if(r.direct_channel)body.append(el("small","Прямой список Shaffof Xarid","muted"));
 if(r.promoted||r.shared_matched||r.unconfirmed)body.append(el("small","Связано карточек: "+((r.promoted||0)+(r.shared_matched||0))+" · Статус не подтверждён: "+(r.unconfirmed||0),"muted"));
 if(r.direct_failure)body.append(el("small","Прямой канал: "+r.direct_failure+" · резерв TenderInfo","muted"));
 if(r.tenderinfo_origin)body.append(el("small","Канал TenderInfo: "+r.tenderinfo_origin,"muted"));
 if(r.lists){
   const listInfo=add(el("details"),el("summary","Списки TenderInfo"));
   for(const [name,info] of Object.entries(r.lists))listInfo.append(el("small",name+": "+(info.status==="error"?info.code:info.status==="pending"?"Не прочитан":"Видно "+info.received+" из "+info.total),"muted"));
   body.append(listInfo)
 }
 if(r.tanlo_lists){
   const info=add(el("details"),el("summary","Открытые списки Tanlo"));
   for(const [name,st] of Object.entries(r.tanlo_lists))info.append(el("small",name+": "+(st.status==="error"?st.code:st.status==="pending"?"Не прочитан":"Видно "+st.received+" из "+st.total),"muted"));
   body.append(info)
 }
 if(r.etender_sections){
   const info=add(el("details"),el("summary","Разделы UZEX Etender"));
   for(const [key,st] of Object.entries(r.etender_sections))info.append(el("small",`${key==="tender"?"Тендеры":"Отборы"}: ${st.received||0} из ${st.total??"?"} · ${st.pages||0} стр. · ${{complete:"Обработан",partial:"Частично",limited:"Лимит",error:st.code||"Ошибка",pending:"Не завершён"}[st.status]||st.status}`,"muted"));
   body.append(info)
 }
 if(r.details_limit)body.append(el("small",`Уникальных карточек: ${r.unique_cards||0} · Подробностей за запуск: ${r.details_fetched||0} из ${r.details_limit} · ${r.etender_sections||r.tanlo_lists?"С подробностями":"Всего со ссылкой"}: ${r.details_available||0}`,"muted"));
 if(r.hayot_details_attempted!==undefined)body.append(el("small",`Подробности Hayot: ${r.hayot_details_fetched||0} из ${r.hayot_details_attempted||0} закупок · Позиций получено: ${r.hayot_items_fetched||0} · Запросов API: ${r.hayot_rpc_requests||0}`,"muted"));
 if(r.sections){
   const names={tender:"Тендеры",selection:"Отборы",request_proposals:"Запросы предложений",reduction:"Аукционы",local_reduction:"Местные аукционы"};
   const statuses={complete:"Обработан",partial:"Частично",limited:"Лимит страниц",error:"Ошибка",blocked:"Запрещён",pending:"Не завершён"};
   const sectionInfo=add(el("details"),el("summary","Разделы Hayot"));
   for(const [key,info] of Object.entries(r.sections)){
     const progress=r.pagination?.[key];
     const continuation=progress?(progress.cycle_complete?" · Достигнут конец списка":" · Продолжение: стр. "+progress.next_page):"";
     const visited=progress?.pages_read?.length?" · Страницы: "+progress.pages_read.join(", "):"";
     sectionInfo.append(el("small",`${names[key]||key}: ${statuses[info.status]||info.status} · ${info.pages||0} стр. · ${info.received||0} получено`+visited+continuation,"muted"));
   }
   body.append(sectionInfo)
 }
 if(j.error)body.append(el("small",j.error,status==="cancelled"?"muted":"tender-error"));
 for(const ev of (r.events||[]))body.append(el("small",[ev.code,ev.http_status?"HTTP "+ev.http_status:null,ev.retry_after_seconds!=null?"Повтор не ранее чем через "+ev.retry_after_seconds+" с":null,ev.message,ev.advice].filter(Boolean).join(" · "),ev.severity==="warning"||ev.code==="BAD_SOURCE_URL"?"muted":"tender-error"));
 if(body.childNodes.length){details.append(body);box.append(details)}
 return box
}
async function platformsView(token){
 const [sources,jobs]=await Promise.all([api("tender-sources"),api("tender-jobs")]);if(token!==generation)return;
 const usable=s=>Boolean(s.adapter)&&["ready","limited"].includes(s.integration_state);
 const workingSources=sources.filter(usable),selected=workingSources.filter(s=>s.search_enabled),active=workingSources.filter(s=>s.enabled&&s.search_enabled),running=sources.filter(s=>["queued","processing"].includes(s.job_status));
 heading("Площадки закупок","Подключение, поиск и расписание сбора закупок",add(el("div",null,"row"),button("К тендерам",()=>location.hash="tenders"),button("Обновить",render)));
 const platformBox=el("section",null,"surface result-section");
 const platformMetrics=add(el("div",null,"result-metrics platform-metrics"),resultMetric("Площадки в работе",workingSources.length),resultMetric("Ограниченные каналы",workingSources.filter(s=>s.integration_state==="limited").length),resultMetric("Поиск включён",selected.length),resultMetric("Автосбор",active.length),resultMetric("В очереди / сбор",running.length));
 const platformIntro=el("p","Площадки без рабочего адаптера или с подтверждённой сетевой проблемой скрыты. История и ранее собранные закупки сохраняются.","muted");
 platformBox.append(el("h2","Подключённые площадки"),platformMetrics,platformIntro);
  const searchSwitch=s=>{
   const control=el("button",null,"source-switch");
   control.type="button";control.setAttribute("role","switch");
   control.setAttribute("aria-label","Поиск: "+s.name);
   control.setAttribute("aria-checked",String(s.search_enabled));
   control.append(el("span",null,"source-switch-knob"));
   const desc=el("span",s.search_enabled?"Включён":"Выключен","source-switch-text");
   control.onclick=async()=>{control.disabled=true;try{
      await api("tender-sources/"+s.id+"/search",{method:"PUT",body:{enabled:!s.search_enabled}});
      notify(s.search_enabled?"Поиск отключён":"Поиск включён");render();
   }catch(e){control.disabled=false;notify(e.message)}};
   const node=add(el("div",null,"source-control"),add(el("div",null,"source-switch-row"),control,desc));
   return node
 };
 const actions=s=>{
   if(!s.adapter)return tag("Автосбор не подключён");
   const busy=["queued","processing"].includes(s.job_status),row=el("div",null,"tender-action");
   const run=button("Собрать сейчас",async()=>{run.disabled=true;try{await api("tender-sources/"+s.id+"/run",{method:"POST",body:{}});notify("Сбор поставлен в очередь");render()}catch(e){run.disabled=false;notify(e.message)}});run.disabled=busy||!s.search_enabled;
   const auto=button(s.enabled?"Отключить автосбор":"Каждые 24 часа",async()=>{auto.disabled=true;try{await api("tender-sources/"+s.id+"/schedule",{method:"PUT",body:{enabled:!s.enabled}});render()}catch(e){auto.disabled=false;notify(e.message)}});
   auto.disabled=!s.search_enabled&&!s.enabled;row.append(run,auto);if(!s.search_enabled)row.append(el("small","Поиск приостановлен","muted"));if(s.next_run_at)row.append(el("small","Следующий сбор: "+new Date(s.next_run_at).toLocaleString("ru-RU"),"muted"));
   return row
 };
 const sourceState={ready:"Адаптер готов",limited:"Ограниченный охват",needs_channel:"Нужен канал данных",access_issue:"Требуется проверка доступа",js_only:"Динамический сайт",permission:"Нужно разрешение",licensed:"Лицензируемый API"};
 const platformLabel=s=>add(el("div",null,"source-control"),resultLink(s.url,s.name)||el("span",s.name),s.official_successor_url?resultLink(s.official_successor_url,"Новый адрес оператора"):null,tag(sourceState[s.integration_state]||"Не проверено",s.integration_state==="ready"?"good":s.integration_state==="limited"?"warn":""),el("small",s.integration_note||"","muted"));
 const platformTable=table(["Площадка","Регион","Поиск","Автосбор","Закупок","Последний сбор","Действия"],workingSources.map(s=>[platformLabel(s),s.region,searchSwitch(s),tag(!s.search_enabled?(s.enabled?"Пауза":"Выключен"):s.enabled?"Включён":"Вручную",s.enabled&&s.search_enabled?"good":""),s.tender_count,tenderJobInfo(s),actions(s)]));
 if(platformTable)platformBox.append(platformTable);
 else platformBox.append(el("p","Нет подключённых площадок с доступным сбором.","empty"));
 workspace.append(platformBox);
 const history=el("section",null,"surface result-section");
 history.append(el("h2","История сборов"),jobs.length?table(["Площадка","Запуск","Результат"],jobs.map(j=>[j.source,j.report?.mode==="file"?"Файл":j.scheduled?"Автоматически":"Вручную",tenderJobInfo(j)])):el("p","История пока пуста.","empty"));
 workspace.append(history)
}

function evaluationCsvCell(value){return '"'+String(value??"").replace(/"/g,'""')+'"'}
function downloadEvaluationCsv(rows,startOffset){
 if(!rows.length){notify("На этой странице нет закупок для экспорта");return}
 const columns=["case_id","label","rank","priority","score","source","feedback","ai_decision","ai_confidence","ai_evaluated_at","ai_policy_updated_at","title","url"];
 const lines=[columns.join(","),...rows.map((t,index)=>[
   t.id,"",startOffset+index+1,t.priority,t.score,t.source,t.feedback||"",t.ai_decision||"",t.ai_confidence??"",t.ai_evaluated_at||"",t.ai_policy_updated_at||"",t.title,t.url
 ].map(evaluationCsvCell).join(","))];
 const blob=new Blob([String.fromCharCode(0xFEFF)+lines.join(String.fromCharCode(13,10))],{type:"text/csv;charset=utf-8"});
 const href=URL.createObjectURL(blob),link=el("a");
 link.href=href;link.download="berja-ranking-sample-"+(startOffset+1)+"-"+(startOffset+rows.length)+".csv";
 document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(href),0);
 notify("CSV страницы скачан локально");
}

async function tenderView(token){
 const params=new URLSearchParams({offset:String(offset),scope:tenderScope,include_disabled:String(tenderIncludeDisabled),
   q:query,priority:tenderPriority,category:tenderCategory,sort:tenderSort,ai:tenderAiFilter});
 if(tenderSource)params.set("source_id",tenderSource);
 const [sources,data,aiState]=await Promise.all([
   api("tender-sources"),api("tenders/ranked?"+params),api("settings/tender-ai")
 ]);if(token!==generation)return;
 const rows=data.rows,counts=data.counts;
 const usable=s=>Boolean(s.adapter)&&["ready","limited"].includes(s.integration_state);
 heading("Тендеры","Релевантные закупки по вашему действующему ассортименту",add(el("div",null,"row"),
   button("Площадки",()=>location.hash="platforms"),button("CSV для оценки",()=>downloadEvaluationCsv(rows,offset)),button("Обновить",render)));
 const priorityCard=(key,label,count)=>{
   const b=button("",()=>{tenderPriority=key;offset=0;render()},"rank-card "+key+(tenderPriority===key?" selected":""));
   b.setAttribute("aria-label","Фильтр: "+label);
   b.setAttribute("aria-pressed",String(tenderPriority===key));
   return add(b,el("span",label),el("strong",String(count||0)))
 };
 const relevant=counts.high+counts.promising+counts.review;
 workspace.append(add(el("div",null,"rank-metrics"),
   priorityCard("relevant","Подходящие и на анализ",relevant),
   priorityCard("high",priorityNames.high,counts.high),
   priorityCard("promising",priorityNames.promising,counts.promising),
   priorityCard("review",priorityNames.review,counts.review),
   priorityCard("liked","Отмечены вами",data.liked),
   priorityCard("no_match",priorityNames.no_match,counts.no_match),
   priorityCard("rejected",priorityNames.rejected,counts.rejected)));
 const search=el("input");search.type="search";search.placeholder="Название, позиция, заказчик или номер";search.value=query;
 const select=(options,value,label)=>{
   const n=el("select");n.setAttribute("aria-label",label);
   for(const [v,l] of options){const o=el("option",l);o.value=v;n.append(o)}
   n.value=value;return n
 };
 const fileSources=sources.filter(s=>s.search_enabled);
 const fileSource=select([["","Выберите включённую площадку"],...fileSources.map(s=>[String(s.id),s.name])],fileSources.some(s=>String(s.id)===tenderSource)?tenderSource:"","Площадка для импорта");
 const tenderFile=el("input");tenderFile.type="file";tenderFile.accept=".csv,.xlsx";tenderFile.setAttribute("aria-label","Файл закупок");
 const templateLink=el("a","Скачать CSV-шаблон");templateLink.href="/api/tender-import-template";templateLink.download="berja-tenders.csv";
 const fileReport=el("div");
 const upload=button("Импортировать закупки",async()=>{
   if(!fileSource.value){notify("Выберите площадку для импорта");return}if(!tenderFile.files.length){notify("Выберите подготовленный CSV или XLSX со списком закупок");return}
   upload.disabled=true;fileReport.replaceChildren(el("p","Проверяем и сохраняем список…","muted"));
   const sourceId=fileSource.value;
   const form=new FormData();form.append("file",tenderFile.files[0]);
   try{
     const j=await api("tender-sources/"+sourceId+"/import",{method:"POST",body:form});
     fileReport.replaceChildren(tenderJobInfo(j),button("Открыть закупки площадки",()=>{
       tenderSource=sourceId;tenderPriority="all";tenderScope="all";tenderCategory="";query="";offset=0;render()
     }));
     notify(j.status==="failed"?"Ни одной записи не сохранено":"Список обработан");
   }catch(e){fileReport.replaceChildren(el("p",e.message,"tender-error"))}
   finally{upload.disabled=false}
 },"primary");
 upload.disabled=!fileSources.length;
 const fileImport=add(el("section",null,"surface result-section"),el("h2","Импорт списка закупок"),
   el("p","Ручная загрузка уже подготовленного CSV/XLSX со списком закупок, номером, названием и ссылкой на лот. Это не запускает сбор площадки. Для оценки релевантности скачайте «CSV для оценки» выше — сюда его загружать не нужно. До 2 000 строк и 5 МБ.","muted"),
   templateLink,add(el("div",null,"row tender-filter"),fileSource,tenderFile,upload),fileReport);
 if(!fileSources.length)fileImport.append(el("p","Включите поиск хотя бы на одной площадке ниже.","muted"));
 const scope=select([["all","Без закрытых и истёкших"],["open","Подтверждённо открытые"],["deadline","Срок не истёк (вкл. неизвестный статус)"]],tenderScope,"Срок и статус");
 const priorities=select([["relevant","Подходящие и на анализ"],["all","Все закупки"],...Object.entries(priorityNames),["liked","Отмечены вами"]],tenderPriority,"Приоритет закупок");
 const cats=[["","Все категории"],...data.categories.map(c=>[c,c])];
 if(tenderCategory&&!data.categories.includes(tenderCategory))cats.push([tenderCategory,tenderCategory+" (отключена)"]);
 const category=select(cats,tenderCategory,"Категория");
 const filterSources=sources.filter(s=>usable(s)||Number(s.tender_count)>0);
 const source=select([["","Все рабочие площадки"],...filterSources.map(s=>[String(s.id),usable(s)?s.name:s.name+" — сохранённые лоты"])],tenderSource,"Площадка");
 const sorting=select([["priority","Сначала релевантные"],["newest","Сначала новые"],["deadline","Ближайший срок"]],tenderSort,"Сортировка");
 const aiFilter=select([["all","Любая AI-оценка"],["relevant","Gemini: подходит"],["review","Gemini: проверить"],["irrelevant","Gemini: не подходит"],["unrated","Gemini: ещё не оценивал"]],tenderAiFilter,"Оценка Gemini");
 const apply=()=>{
   query=search.value;tenderScope=scope.value;tenderPriority=priorities.value;tenderCategory=category.value;
   tenderSource=source.value;tenderSort=sorting.value;tenderAiFilter=aiFilter.value;offset=0;render()
 };
 for(const control of [scope,priorities,category,source,sorting,aiFilter])control.onchange=apply;
 search.onkeydown=e=>{if(e.key==="Enter")apply()};
 const showDisabled=el("input");showDisabled.type="checkbox";showDisabled.checked=tenderIncludeDisabled;
 showDisabled.onchange=()=>{tenderIncludeDisabled=showDisabled.checked;apply()};
 const header=add(el("div",null,"tender-rank-filters"),
   add(el("div",null,"row tender-filter"),search,button("Найти",apply,"primary")),
   add(el("div",null,"rank-selects"),priorities,scope,source,category,sorting,aiFilter));
 const archiveLabel=add(el("label",null,"source-archive"),showDisabled,el("span","Показать сохранённые закупки выключенных площадок"));
 const batchAI=button("Оценить неоценённые по фильтру",async()=>{
   batchAI.disabled=true;
   try{
     const result=await api("tenders/ai-evaluate-batch",{method:"POST",body:{
       scope:tenderScope,q:query,include_disabled:tenderIncludeDisabled,
       source_id:tenderSource?Number(tenderSource):null,priority:tenderPriority,
       category:tenderCategory,sort:tenderSort,limit:500}});
     notify(`В очередь Gemini: ${result.queued}. Найдено неоценённых: ${result.matched}. Пропущено: ${result.skipped}.`);
     await render();
   }catch(e){notify(e.message)}finally{batchAI.disabled=false}
 });
 batchAI.disabled=!rows.length||!["all","unrated"].includes(tenderAiFilter)||!rows.some(t=>t.ai_enabled);
 const batchPanel=add(el("div",null,"row tender-filter"),batchAI,
   el("small","До 500 ещё не оценённых закупок по выбранным фильтрам со всех страниц. Включая исключённые словарём. Использует API Gemini; обработка идёт в фоне.","muted"));

 if(aiState.last_error_code&&aiState.pause_until&&new Date(aiState.pause_until)>new Date())batchPanel.append(el("small",`${aiState.last_error_code==="DAILY_BUDGET"?"Дневной бюджет BERJA исчерпан":"Gemini: пауза по квоте"}. Продолжение после ${new Date(aiState.pause_until).toLocaleString("ru-RU")}. Задания сохранены.`,"notice"));
 const formattedDeadline=t=>t.deadline_on?add(el("div"),el("strong",t.deadline_on),t.deadline_local_time?el("small",t.deadline_local_time+" (время источника)","muted"):null):"Не указан";
 const title=t=>{
   const node=add(el("div",null,"tender-title"),resultLink(t.url,t.title)||el("span",t.title),el("small",[t.external_id,t.reference_no,t.notice_type,t.ingest_method==="file"?"Из файла":""].filter(Boolean).join(" · "),"muted"),t.last_seen_at?el("small","Получено: "+new Date(t.last_seen_at).toLocaleString("ru-RU"),"muted"):null);
   if(t.origin_name){
     node.append(el("small","Исходная площадка: "+t.origin_name,"muted"));
     if(t.origin_url){const original=resultLink(t.origin_url,"Открыть оригинал (ссылка из агрегатора)");if(original)node.append(original)}
     node.append(el("small",t.origin_checked_at?"Сведения из агрегатора на "+new Date(t.origin_checked_at).toLocaleString("ru-RU")+"; сверить в оригинале.":"Подробная карточка ещё не получена.","muted"))
   }
   if(t.tenderinfo_url){const alias=resultLink(t.tenderinfo_url,"Также найдено в TenderInfo");if(alias)node.append(alias)}
   if(t.budget_amount&&t.budget_currency){
     const parts=String(t.budget_amount).split(".");
     const integer=parts[0].replace(/\B(?=(\d{3})+(?!\d))/g," ");
     const fraction=(parts[1]||"").replace(/0+$/,"");
     node.append(el("small","Начальная сумма: "+integer+(fraction?","+fraction:"")+" "+t.budget_currency,"muted"))
   }
   if(t.buyer_region)node.append(el("small",t.buyer_region,"muted"));
   if(t.detail_checked_at)node.append(el("small","Карточка получена: "+new Date(t.detail_checked_at).toLocaleString("ru-RU"),"muted"));
   if(t.description)node.append(add(el("details",null,"tender-details"),el("summary","Позиции и описание"),el("p",t.description,"break")));
   return node
 };
 const priorityCell=t=>add(el("div",null,"tender-priority"),
   tag(priorityNames[t.priority]||priorityNames.no_match,t.priority==="high"?"good":t.priority==="review"?"warn":t.priority==="rejected"?"bad":""),
   add(el("div",null,"row rank-score"),tag(String(t.score),t.score>=80?"good":""),el("small","Вес","muted")),
   el("small",priorityReasons[t.reason]||"","muted"));
 const evidenceCell=t=>{
   if(!t.hits.length)return el("span","—","muted");
   const box=el("div",null,"rank-evidence");
   for(const h of t.hits.slice(0,3))box.append(tag(h.term));
   if(t.hits.length>3){
     const more=add(el("details",null,"tender-details"),el("summary","Ещё "+(t.hits.length-3)+" совпадений"));
     for(const h of t.hits.slice(3))more.append(el("small",h.term+" · "+h.weight,"muted"));
     box.append(more)
   }
   if(t.categories.length)box.append(el("small",t.categories.join(" · "),"muted"));
   return box
 };
 const aiCell=t=>{
   const box=el("div",null,"tender-feedback");
   const labels={relevant:"Подходит",irrelevant:"Не подходит",review:"Нужна проверка"};
   if(t.ai_decision){
     box.append(tag("Gemini: "+(labels[t.ai_decision]||t.ai_decision),t.ai_decision==="relevant"?"good":t.ai_decision==="review"?"warn":t.ai_decision==="irrelevant"?"bad":""));
     box.append(el("small","Уверенность: "+t.ai_confidence+"% · "+(t.ai_evaluated_at?new Date(t.ai_evaluated_at).toLocaleString("ru-RU"):""),"muted"));
     if(t.ai_policy_updated_at&&t.ai_evaluated_at&&new Date(t.ai_evaluated_at)<new Date(t.ai_policy_updated_at))box.append(tag("Правила изменены — оценка устарела","warn"));
     if((t.ai_categories||[]).length)box.append(el("small",t.ai_categories.join(" · "),"muted"));
     box.append(el("small",t.ai_rationale||"","muted"));
     for(const quote of (t.ai_evidence||[]))box.append(el("small","«"+quote+"»","break"));
   }else if(t.ai_status==="failed")box.append(tag("Ошибка Gemini: "+(t.ai_error_code||"AI_ERROR"),"bad"));
   else if(t.ai_status==="queued"||t.ai_status==="processing")box.append(tag(t.ai_status==="queued"?(t.ai_error_code==="RESOURCE_EXHAUSTED"?"Gemini: ожидает квоту":"Gemini: в очереди"):"Gemini: оценивает","warn"));
   else box.append(tag("Gemini: ещё не оценивал",""));
   const run=button(t.ai_enabled?(t.ai_decision?"Оценить снова":"Оценить Gemini"):"Включить Gemini в настройках",async()=>{if(!t.ai_enabled){location.hash="ai";return}run.disabled=true;try{await api("tenders/"+t.id+"/ai-evaluate",{method:"POST",body:{}});notify("Лот добавлен в очередь Gemini");setTimeout(render,800)}catch(e){notify(e.message)}finally{run.disabled=false}});
   box.append(run);
   return box
 };
 const feedbackCell=t=>{
   const box=el("div",null,"tender-feedback");
   const setDecision=async decision=>{
     for(const b of box.querySelectorAll("button"))b.disabled=true;
     try{await api("tenders/"+t.id+"/feedback",{method:"PUT",body:{decision,note:t.feedback_note||""}});
       notify(decision==="clear"?"Отметка снята":"Отметка сохранена");offset=0;render()
     }catch(e){for(const b of box.querySelectorAll("button"))b.disabled=false;notify(e.message)}
   };
   const yes=button("Подходит",()=>setDecision("suitable"),t.feedback==="suitable"?"feedback-yes selected":"feedback-yes");
   const no=button("Не подходит",()=>setDecision("unsuitable"),t.feedback==="unsuitable"?"feedback-no selected":"feedback-no");
   yes.setAttribute("aria-pressed",String(t.feedback==="suitable"));no.setAttribute("aria-pressed",String(t.feedback==="unsuitable"));
   box.append(yes,no);
   if(t.feedback)box.append(button("Снять отметку",()=>setDecision("clear"),"feedback-clear"));
   if(t.feedback_note)box.append(el("small",t.feedback_note,"muted"));
   return box
 };
 const lots=add(el("section",null,"surface result-section ranked-lots"),el("h2","Закупки"),header,archiveLabel,batchPanel,
    el("p",`Найдено: ${data.total} · Проверено по текущему справочнику: ${data.scanned}. Вес совпадения — не вероятность. Статус и срок сверяйте в первоисточнике.`,"muted"),
    rows.length?table(["Тендер","Площадка / заказчик","Срок / статус","Приоритет","Совпадения","Gemini","Моя оценка"],rows.map(t=>[
      title(t),add(el("div"),el("strong",t.source),el("small",t.buyer||"—","muted")),
      add(el("div"),typeof formattedDeadline(t)==="string"?el("span",formattedDeadline(t)):formattedDeadline(t),el("small",t.notice_status||"Статус не указан","muted")),
      priorityCell(t),evidenceCell(t),aiCell(t),feedbackCell(t)
    ])):el("p","Нет закупок по выбранному фильтру. Измените приоритет или другие параметры поиска.","notice"));
 const columnLabels=["Тендер","Площадка / заказчик","Срок / статус","Приоритет","Совпадения","Gemini","Моя оценка"];
 lots.querySelectorAll("tbody tr").forEach(tr=>Array.from(tr.cells).forEach((cell,index)=>{cell.dataset.label=columnLabels[index]}));
 pageControls(lots,rows.length,data.total,data.max_offset);
 if(offset+100>data.max_offset&&offset+rows.length<data.total)lots.append(el("p","Уточните фильтр для просмотра следующих записей.","muted"));
 workspace.append(lots,fileImport);
}

