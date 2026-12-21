const rkmEsc = s => String(s ?? "").replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;");
const rkmMd = iso => iso ? `${+iso.slice(5,7)}/${+iso.slice(8,10)}` : "–";

const RK_MOVE_META = {
  up_1d: {label: "今日の上昇率", menu: "今日の上昇率", mode: "ret", baseLabel: "前日"},
  up_wtd: {label: "今週の上昇率", menu: "今週の上昇率", mode: "ret", baseLabel: "先週末"},
  up_1w: {label: "過去1週間上昇率", menu: "過去1週間上昇率", mode: "ret", baseLabel: "1週前"},
  up_mtd: {label: "今月の上昇率", menu: "今月の上昇率", mode: "ret", baseLabel: "先月末"},
  up_1m: {label: "過去1ヵ月上昇率", menu: "過去1ヵ月上昇率", mode: "ret", baseLabel: "1ヵ月前"},
  up_ytd: {label: "今年の上昇率", menu: "今年の上昇率", mode: "ret", baseLabel: "前年末"},
  up_1y: {label: "過去1年上昇率", menu: "過去1年上昇率", mode: "ret", baseLabel: "1年前"},
  down_1d: {label: "今日の下落率", menu: "今日の下落率", mode: "ret", baseLabel: "前日"},
  down_wtd: {label: "今週の下落率", menu: "今週の下落率", mode: "ret", baseLabel: "先週末"},
  down_1w: {label: "過去1週間下落率", menu: "過去1週間下落率", mode: "ret", baseLabel: "1週前"},
  down_mtd: {label: "今月の下落率", menu: "今月の下落率", mode: "ret", baseLabel: "先月末"},
  down_1m: {label: "過去1ヵ月下落率", menu: "過去1ヵ月下落率", mode: "ret", baseLabel: "1ヵ月前"},
  down_ytd: {label: "今年の下落率", menu: "今年の下落率", mode: "ret", baseLabel: "前年末"},
  down_1y: {label: "過去1年下落率", menu: "過去1年下落率", mode: "ret", baseLabel: "1年前"},
  stop_high: {label: "ストップ高銘柄", todayPrefix: "本日の", mode: "limit"},
  stop_low: {label: "ストップ安銘柄", todayPrefix: "本日の", mode: "limit"},
  high_52w: {label: "52週高値を更新した銘柄", todayPrefix: "本日、", mode: "ext", extLabel: "高値"},
  low_52w: {label: "52週安値を更新した銘柄", todayPrefix: "本日、", mode: "ext", extLabel: "安値"},
  high_ytd: {label: "年初来高値を更新した銘柄", todayPrefix: "本日、", mode: "ext", extLabel: "高値"},
  low_ytd: {label: "年初来安値を更新した銘柄", todayPrefix: "本日、", mode: "ext", extLabel: "安値"},
};

let rkmKind = "up_1d";
let rkmDate = "";
let rkmSeq = 0;

function rkmName(r){
  const raw = String(r.name || ""), name = rkmEsc(raw), code = rkmEsc(r.code.slice(0, 4));
  return `<td class="l name pin1" title="${name}"><span class="clicky" onclick="gotoChart('${rkmEsc(r.code)}')">${rkmEsc(shortName(raw))}</span>${under(`<span class="sub">${code}</span>`)}</td>`;
}

function rkmMarket(r){
  const m = fmtMarket(r.market);
  return `<td class="l ${m.cls}">${rkmEsc(m.label || "–")}</td>`;
}

function rkmChgSub(v){
  if(v == null) return `<span class="sub">–</span>`;
  const cls = v > 0 ? "pos" : (v < 0 ? "neg" : "sub");
  return `<span class="${cls}">${v > 0 ? "+" : ""}${fmt(v, 1)}</span>`;
}

function rkmReasonCell(r){
  if(!r.reason) return `<td class="l rk-reason"><span class="sub">未調査</span></td>`;
  const srcs = (r.reason_sources || []).map(s =>
    `<a href="${rkmEsc(s.url)}" target="_blank" rel="noopener">${rkmEsc(s.title)}</a>`
  ).join("");
  const author = r.reason_author ? `<span class="qb">${rkmEsc(r.reason_author)}</span>` : "";
  const meta = (author || srcs) ? `<div class="rk-reason-meta sub">${author}${srcs}</div>` : "";
  return `<td class="l rk-reason"><div>${rkmEsc(r.reason)}</div>${meta}</td>`;
}

function rkmFillKindSelect(sel){
  const el = $("#rk-move-kind");
  if(!el.options.length){
    el.innerHTML = Object.entries(RK_MOVE_META)
      .map(([k, m]) => `<option value="${k}">${rkmEsc(m.label)}</option>`).join("");
  }
  el.value = sel;
}

function rkmPaint(d){
  const meta = RK_MOVE_META[d.kind] || RK_MOVE_META.up_1d;
  const isToday = d.date && d.date === d.latest_date;
  const pref = isToday && meta.todayPrefix ? meta.todayPrefix : "";
  $("#rk-move-title").textContent = d.date ? `${rkmMd(d.date)} ${pref}${meta.label}` : meta.label;
  if(!d.rows.length){
    $("#rk-move-info").textContent = d.dates.length ? `該当銘柄はありません（${d.date || ""}）` : "株価データがまだありません";
    $("#rk-move-tbl").innerHTML = "";
    return;
  }
  const baseTxt = d.base_date && meta.mode === "ret" ? ` / 基準 ${rkmMd(d.base_date)}` : "";
  const cntTxt = d.total > d.rows.length ? `上位 ${d.rows.length} / ${fmt(d.total)} 銘柄` : `${fmt(d.rows.length)} 銘柄`;
  $("#rk-move-info").textContent = `${cntTxt}${baseTxt}`;

  let h = "<thead><tr><th class='pin0'>順位</th><th class='l name pin1'>銘柄</th><th class='l'>市場</th><th class='l'>業種</th>";
  if(meta.mode === "ext"){
    h += `<th>当日${meta.extLabel}${under(`<span class="sub">前回${meta.extLabel}</span>`)}</th><th>終値</th><th>前日比</th>`;
  } else if(meta.mode === "limit"){
    h += `<th>終値${under(`<span class="sub">前日終値</span>`)}</th><th>前日比</th><th class='l rk-reason'>AI調査理由</th>`;
  } else {
    h += `<th>終値${under(`<span class="sub">${meta.baseLabel}終値</span>`)}</th><th>騰落率${under(`<span class="sub">値幅</span>`)}</th>`;
  }
  h += `<th>売買代金${under(`<span class="sub">(百万)</span>`)}</th><th>時価総額${under(`<span class="sub">(億)</span>`)}</th></tr></thead><tbody>`;

  for(const r of d.rows){
    const turn = r.turnover == null ? "–" : fmt(Math.round(r.turnover / 1e6));
    const cap = r.market_cap == null ? "–" : fmt(Math.round(r.market_cap / 100));
    h += `<tr><td class="num pin0">${r.rank}</td>${rkmName(r)}${rkmMarket(r)}`
      + `<td class="l" title="${rkmEsc(r.sector33 || "")}">${rkmEsc(fmtSector(r.sector33) || "–")}</td>`;
    if(meta.mode === "ext"){
      h += `<td class="num">${fmt(r.extremum, 1)}${under(`<span class="sub">${fmt(r.prev_extremum, 1)}</span>`)}</td>`
        + `<td class="num">${fmt(r.close, 1)}</td>`
        + `<td class="num">${pct(r.chg_pct)}${under(rkmChgSub(r.chg))}</td>`;
    } else if(meta.mode === "limit"){
      h += `<td class="num">${fmt(r.close, 1)}${under(`<span class="sub">${fmt(r.base_close, 1)}</span>`)}</td>`
        + `<td class="num">${pct(r.chg_pct)}${under(rkmChgSub(r.chg))}</td>`
        + rkmReasonCell(r);
    } else {
      h += `<td class="num">${fmt(r.close, 1)}${under(`<span class="sub">${fmt(r.base_close, 1)}</span>`)}</td>`
        + `<td class="num">${pct(r.chg_pct)}${under(rkmChgSub(r.chg))}</td>`;
    }
    h += `<td class="num">${turn}</td><td class="num">${cap}</td></tr>`;
  }
  $("#rk-move-tbl").innerHTML = h + "</tbody>";
  pinCols($("#rk-move-tbl"), 2);
}

async function loadPriceRanking(kind, dateOpt){
  rkmKind = RK_MOVE_META[kind] ? kind : "up_1d";
  rkmFillKindSelect(rkmKind);
  const picked = dateOpt !== undefined ? dateOpt : (rkmDate || $("#rk-move-date").value || "");
  const q = new URLSearchParams({kind: rkmKind});
  if(picked) q.set("date", picked);
  const seq = ++rkmSeq;
  $("#rk-move-info").textContent = "読み込み中…";
  let d;
  try { d = await api(`/api/ranking/price?${q}`); }
  catch(e){
    if(seq !== rkmSeq) return;
    $("#rk-move-info").textContent = "読み込みに失敗しました";
    $("#rk-move-tbl").innerHTML = "";
    return;
  }
  if(seq !== rkmSeq) return;
  rkmDate = d.date || "";
  if(typeof window.setRankingSharedDate === "function") window.setRankingSharedDate(rkmDate);
  $("#rk-move-date").innerHTML = d.dates.map(x => `<option value="${x}"${x === d.date ? " selected" : ""}>${x}</option>`).join("");
  $("#rk-move-date").hidden = !d.dates.length;
  rkmPaint(d);
}

function getRankingMoveDate(){
  return rkmDate;
}

function setRankingMoveDate(d){
  rkmDate = d || "";
}

$("#rk-move-date").onchange = e => loadPriceRanking(rkmKind, e.target.value);
$("#rk-move-kind").onchange = e => {
  const next = e.target.value;
  if(!next || next === rkmKind) return;
  if(typeof window.showRankingSub === "function") window.showRankingSub(next, {force: true});
};
new ResizeObserver(() => pinCols($("#rk-move-tbl"), 2)).observe($("#rk-sub-move .tbl-wrap"));

window.RK_MOVE_META = RK_MOVE_META;
window.loadPriceRanking = loadPriceRanking;
window.getRankingMoveDate = getRankingMoveDate;
window.setRankingMoveDate = setRankingMoveDate;
