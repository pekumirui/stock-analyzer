const scEsc = s => String(s ?? "").replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;");

async function loadScreener(){
  const st=$("#sc-stage").value, rs=$("#sc-rs").value||0;
  const d = await api(`/api/screener?${st?`stage=${st}&`:""}rs_min=${rs}`);
  $("#sc-date").textContent = `基準日: ${d.date}`;
  let h = "<thead><tr><th class='l name pin0'>銘柄</th><th class='l grp'>業種</th>"
        + "<th>株価</th><th>RS</th><th>Stage</th><th title='52週安値比'>安値比</th><th title='52週高値比'>高値比</th>"
        + "<th>MA50</th><th>MA200</th></tr></thead><tbody>";
  for(const r of d.results){
    const raw = String(r.name||""), name = scEsc(raw), code = scEsc(r.code);
    h += `<tr><td class="l name pin0" title="${name}"><span class="clicky" onclick="gotoChart('${code}')">${scEsc(shortName(raw))}</span>${under(`<span class="sub">${scEsc(r.code.slice(0,4))}</span>`)}</td>
      <td class="l grp" title="${scEsc(r.sector||"")}">${scEsc(fmtSector(r.sector))}</td><td class="num">${fmt(r.close,1)}</td><td class="num">${r.rs_rank??"–"}</td>
      <td>${r.stage?`<span class="badge st${r.stage}">S${r.stage}</span>`:"–"}</td>
      <td class="num">${pct(r.pct_from_low52)}</td><td class="num">${pct(r.pct_from_high52)}</td>
      <td class="num">${fmt(r.ma50,1)}</td><td class="num">${fmt(r.ma200,1)}</td></tr>`;
  }
  $("#sc-tbl").innerHTML = h + "</tbody>";
  pinCols($("#sc-tbl"), 1);
}

new ResizeObserver(() => pinCols($("#sc-tbl"), 1)).observe($("#tab-screener .tbl-wrap"));
window.loadScreener = loadScreener;

let raiseRequest = 0;
async function loadDividendRaises(){
  const request = ++raiseRequest;
  const table = $("#sc-raise-tbl"), status = $("#sc-raise-date");
  const days = $("#sc-raise-days").value;
  status.textContent = "開示を確認中…";
  table.replaceChildren();
  try {
    const data = await api(`/api/screener/dividend-raises?days=${days}`);
    if(request !== raiseRequest) return;
    status.textContent = data.date
      ? `株価基準日 ${data.date}　${data.results.length ? data.results.length + "件" : "該当なし"}`
      : "株価データがありません";
    if(!data.results.length) return;
    const yen = n => n.toLocaleString("ja-JP", {maximumFractionDigits:3});
    table.innerHTML = `<thead><tr><th class="l name pin0">銘柄</th><th>開示日</th><th>経過営業日</th>
      <th>増配率</th><th>予想利回り</th><th>比較</th><th>年間配当の変化（円）</th>
      <th>予想配当（円）</th><th>開示日終値（円）</th><th>平均売買代金（億円）</th></tr></thead><tbody>`
      + data.results.map(r => `<tr><td class="l name pin0"><button class="clicky" style="background:none;border:0;padding:0;font:inherit" type="button" data-code="${scEsc(r.code)}">${scEsc(shortName(r.name||r.code))}</button>${under(scEsc(r.code.slice(0,4)))}</td>
        <td>${scEsc(r.disclosed_date)}</td><td>${r.age}</td>
        <td class="num">+${r.raise_pct.toFixed(2)}%</td><td class="num">${r.yield_pct.toFixed(2)}%</td>
        <td>${scEsc(r.basis)}</td><td class="num">${yen(r.before_dividend)} → ${yen(r.after_dividend)}</td>
        <td class="num">${yen(r.dividend)}</td><td class="num">${yen(r.close)}</td><td class="num">${fmt(r.turnover20 / 1e8,2)}</td></tr>`).join("")
      + "</tbody>";
    pinCols(table, 1);
  } catch {
    if(request === raiseRequest) status.textContent = "読み込みに失敗しました。更新してください。";
  }
}

$("#sc-raises").addEventListener("toggle", e => {
  if(e.target.open) loadDividendRaises();
});
$("#sc-raise-days").addEventListener("change", loadDividendRaises);
$("#sc-refresh").addEventListener("click", loadDividendRaises);
$("#sc-raise-tbl").addEventListener("click", e => {
  const button = e.target.closest("button[data-code]");
  if(button) gotoChart(button.dataset.code);
});
