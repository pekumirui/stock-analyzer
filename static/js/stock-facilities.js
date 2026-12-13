let stockFacilities = null;
let stockFacilitiesReq = null;

const FAC_NUM = /^[\d,.\s()（）△▲－―‐-]+$/;

function resetStockFacilities(){
  stockFacilities = null;
  stockFacilitiesReq = null;
  $("#st-fac-src").textContent = "";
  $("#st-fac-body").replaceChildren();
}

function loadStockFacilities(){
  if(stockFacilities) return Promise.resolve(stockFacilities);
  if(stockFacilitiesReq) return stockFacilitiesReq;
  const code = stockCode;
  stockFacilitiesReq = api(`/api/stock/${code}/facilities`, {signal: stockAc.signal}).then(d => {
    if(code === stockCode) stockFacilities = d;
    return d;
  }).finally(() => { if(code === stockCode) stockFacilitiesReq = null; });
  return stockFacilitiesReq;
}

function facTable(rows){
  const table = document.createElement("table");
  table.className = "sheet fac";
  const body = table.createTBody();
  for(const row of rows){
    const tr = body.insertRow();
    for(const c of row){
      const td = tr.insertCell();
      td.textContent = c.text;
      if(c.colspan > 1) td.colSpan = c.colspan;
      if(c.rowspan > 1) td.rowSpan = c.rowspan;
      if(c.text && FAC_NUM.test(c.text)) td.className = "num";
    }
  }
  const wrap = document.createElement("div");
  wrap.className = "tbl-wrap";
  wrap.append(table);
  return wrap;
}

function facSection(s){
  const sec = document.createElement("section");
  sec.className = "fac-sec";
  const h = document.createElement("h3");
  h.textContent = s.title;
  sec.append(h);
  if(s.blocks === null){
    const p = document.createElement("p");
    p.className = "sub";
    p.textContent = "この有報にはこの節がありません。";
    sec.append(p);
    return sec;
  }
  for(const b of s.blocks){
    if(b.kind === "table"){
      sec.append(facTable(b.rows));
    } else {
      const p = document.createElement("p");
      p.className = "fac-text";
      p.textContent = b.text;
      sec.append(p);
    }
  }
  return sec;
}

async function renderStockFacilities(){
  const code = stockCode;
  let d;
  try { d = await loadStockFacilities(); }
  catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    stockMsg("読み込めませんでした。");
    return;
  }
  if(code !== stockCode || stockSub !== "facilities") return;
  const src = $("#st-fac-src"), body = $("#st-fac-body");
  body.replaceChildren();
  if(d.status === "no_annual_report"){
    src.textContent = "有価証券報告書（XBRL つき）がありません。";
    return;
  }
  src.textContent = `有価証券報告書 ${d.doc_id}（${d.period_end || "?"} 期末、提出 ${d.submitted_at || "?"}）の表をそのまま出しています。`;
  if(d.status === "zip_missing"){
    const p = document.createElement("p");
    p.className = "sub";
    p.textContent = "この書類の ZIP が手元にありません。";
    body.append(p);
    return;
  }
  body.append(...d.sections.map(facSection));
}
