"use strict";
const $ = id => document.getElementById(id);
let key = sessionStorage.getItem("factloom") || "";
let timer, prepared = [];
const sample = {scope:"Лист P8",subject:"Лист P8",predicate:"continuous_runtime",value:"8",unit:"ч",
  condition:"экономичный режим",source:{title:"Учебная инструкция Лист P8",locator:"§ 4.2",kind:"manual",license:"MIT"}};
const lines = data => data.map(x => JSON.stringify(x)).join("\n");
function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => $("notice").hidden = true, 6000);
}
function on(id, fn) {
  $(id).onclick = async () => {
    $(id).disabled = true;
    try { await fn(); } catch (e) {
      if ($("account").open) $("account").close();
      notice(e.message);
    } finally { $(id).disabled = false; }
  };
}
async function api(path, body, token=key) {
  const headers = {"Content-Type":"application/json"};
  if (token) headers.Authorization = "Bearer " + token;
  const r = await fetch("/v1/" + path, {method:body?"POST":"GET", headers,
    body:body?JSON.stringify(body):undefined});
  const data = await r.json();
  if (!r.ok) throw Error(typeof data.detail==="string"?data.detail:"Проверьте поля и формат данных. В пакете от 1 до 100 фактов.");
  return data;
}
function save(data, name) {
  const url = URL.createObjectURL(new Blob([lines(data)+"\n"], {type:"application/x-ndjson"}));
  const link = document.createElement("a");
  link.href = url; link.download = name + ".jsonl"; link.click();
  setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function mode(raw) {
  $("raw").hidden = !raw; $("editor").hidden = raw;
  $("asText").classList.toggle("active",raw); $("asFacts").classList.toggle("active",!raw);
  $("result").hidden = true; $("submit").disabled = raw;
}
function reset() { $("result").hidden = true; $("rights").checked=false; }
function replaceFacts(data) { $("facts").value = lines(data); reset(); mode(false); }
function facts() {
  try { return $("facts").value.trim().split(/\n/).filter(s=>s.trim()).map(s=>JSON.parse(s)); }
  catch { throw Error("Проверьте JSON. Каждый факт занимает одну строку."); }
}
function demo() {
  $("input").value = "Принтер Лист P8 может непрерывно работать 8 часов в экономичном режиме.";
  for (const id of ["title","license","locator","kind"]) $(id).value=sample.source[id];
  $("scope").value=sample.scope; $("condition").value="";
  replaceFacts([sample]);
}
on("asText",()=>mode(true)); on("asFacts",()=>mode(false)); on("sample",demo);
$("facts").oninput=reset;
$("file").onchange=async e=>{
  const file=e.target.files[0]; if(!file)return;
  if(file.name.endsWith(".txt")) { $("input").value=await file.text(); mode(true); }
  else { $("facts").value=await file.text(); reset(); }
  e.target.value="";
};
on("extract",async()=>{
  const values = ids => Object.fromEntries(ids.map(k=>[k,$(k).value]));
  const data=await api("extract",{...values(["scope","condition"]), text:$("input").value,
    source:values(["title","locator","kind","license"])});
  if (!data.length) return notice("Модель не нашла фактов.");
  replaceFacts(data);
  notice("Извлечено записей: "+data.length+". Проверьте их перед отправкой.");
});
on("preview",async()=>{
  const source=$("facts").value;
  const data=await api("augment",facts());
  if(source!==$("facts").value)return;
  prepared=data;
  $("summary").textContent="Вопросов: "+data.length+" · показано "+Math.min(data.length,8);
  $("rows").replaceChildren();
  for(const row of data.slice(0,8)){
    const card=document.createElement("article"), q=document.createElement("b"), a=document.createElement("p");
    q.textContent=row.messages[0].content; a.textContent=row.messages[1].content;
    card.append(q,a); $("rows").append(card);
  }
  $("result").hidden=false;
  $("result").scrollIntoView({behavior:"smooth",block:"nearest"});
});
on("save",()=>save(prepared,"training"));
on("openAccount",()=>{ $("token").value=key; $("token").type="password"; $("account").showModal(); });
on("close",()=>$("account").close());
on("register",async()=>{
  const data=await api("register",{}, "");
  $("token").value=data.token; $("token").type="text"; $("token").select();
});
async function refresh(token=key) {
  const data=await api("account",undefined,token);
  $("credits").textContent=data.balance;
  $("stats").textContent="На проверке: "+(data.claims.pending||0)+" · принято: "+(data.claims.accepted||0)+
    " · отклонено: "+(data.claims.rejected||0)+" · доступно новых: "+data.available;
  $("openAccount").textContent="Мой ключ";
}
on("login",async()=>{
  const token=$("token").value.trim(); await refresh(token);
  key=token; sessionStorage.setItem("factloom",key); $("account").close();
});
on("refresh",()=>refresh());
on("submit",async()=>{
  if(!$("rights").checked)throw Error("Подтвердите право на распространение фактов.");
  const res=await api("submit",{facts:facts(),rights_confirmed:true});
  const queued=res.filter(r=>r.status==="pending").length;
  notice("На проверке: "+queued+". Повторов: "+(res.length-queued));
  $("rights").checked=false; await refresh();
});
on("get",async()=>{
  const limit=Number($("limit").value);
  if(!$("limit").checkValidity()||limit<1)throw Error("Укажите число от 1 до 100.");
  if(!confirm("Списать до "+limit+" кредитов за новые факты?"))return;
  const data=await api("download",{limit});
  if(data.facts.length)save(data.facts,"facts");
  notice("Получено фактов: "+data.facts.length+". Списано кредитов: "+data.facts.length);
  await refresh();
});
on("history",async()=>{
  const rows=[];
  for(;;){
    const data=await api("download",{history:true,limit:100,offset:rows.length});
    rows.push(...data.facts); if(data.facts.length<100)break;
  }
  if(rows.length)save(rows,"history");else notice("История пока пуста.");
});
on("buy",async()=>{ location.assign((await api("checkout",{})).url); });
demo();
api("config").then(({pack,model})=>{
  $("model").textContent=model?"Текст получат сервер и настроенная модель ("+model+"). Для извлечения войдите по ключу.":
    "Модель не подключена. Запустите сервер с FACTLOOM_MODEL или загрузите готовый JSONL.";
  $("extract").disabled=!model;
  if(pack){
    $("buy").hidden=false; $("buy").textContent="Купить "+pack.credits+" за $"+(pack.cents/100).toFixed(2);
    $("payments").textContent=pack.live?"Разовая оплата через Stripe.":"Тестовый режим Stripe.";
  }
}).catch(e=>notice(e.message));
if(key)refresh().catch(e=>notice(e.message));
