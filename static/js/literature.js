const LIT_PAGE = 50;
const LIT_RESTORE_MAX = 200;
const LIT_AUTHORS = 3;
const LIT_REL_SHOWN = 5;
const LIT_KEEP_KEY = "literature.list";
const LIT_KATEX = "/static/vendor/katex-0.19.2/katex.min";
const LIT_TOP = 60;
const LIT_AHEAD = "1500px 0px";
const LIT_FILTERS = ["target", "material", "method", "country", "venue", "year", "text"];
const LIT_VIEWS = [["listed", "論文"], ["borderline", "微妙"]];
const LIT_SORTS = [["published", "公開が新しい順"], ["added", "追加が新しい順"], ["relevance", "関係が強い順"]];
const LIT_RELATED = [["similar", "内容が近い"], ["cites", "この論文が引用している"], ["cited_by", "この論文を引用している"]];
const LIT_QUIET_TAGS = new Set(["other", "unknown"]);

const litList = {view: "listed", q: "", sort: "published", picked: {}, items: [], total: 0, res: null, ac: null, timer: 0, fromList: false};
let litPaper = {id: 0, y: 0, data: null, ac: null, watch: null, spy: null, size: null, loaded: new Map(), heights: new Map()};
const litLeftFromRel = new Set();
let litKatexLoad = null;

function litAsset(tag, props){
  return new Promise((resolve, reject) => {
    const el = Object.assign(document.createElement(tag), props, {onload: resolve, onerror: reject});
    document.head.appendChild(el);
  });
}

function litKatex(){
  litKatexLoad ||= Promise.all([
    litAsset("link", {rel: "stylesheet", href: `${LIT_KATEX}.css`}),
    litAsset("script", {src: `${LIT_KATEX}.js`}),
  ]).catch(() => { litKatexLoad = null; });
  return litKatexLoad;
}

function litTypeset(root){
  if(!window.katex) return;
  const errorColor = getComputedStyle(document.documentElement).getPropertyValue("--sub").trim();
  for(const el of root.querySelectorAll(".md-tex:not(.done)")){
    const tex = el.textContent;
    try {
      window.katex.render(tex, el, {displayMode: "display" in el.dataset, throwOnError: false, trust: false, strict: "ignore", maxSize: 30, errorColor});
      el.classList.add("done");
    } catch(e){
      el.textContent = tex;
    }
  }
}

function litWidth(root){
  for(const el of root.querySelectorAll("p, figcaption, h4, h5, h6")){
    el.classList.toggle("lit-wide", el.scrollWidth > el.clientWidth + 1);
  }
}

function litStub(root){
  for(const table of root.querySelectorAll("table.sheet")){
    const rows = [...table.rows], body = [...table.tBodies[0]?.rows || []];
    const named = body.filter(r => r.cells[0].textContent.trim()).length;
    const stub = body.length > 2 && named * 2 < body.length && rows[0].cells.length > 2 ? 1 : 0;
    for(const row of rows){
      if(stub) row.cells[0].classList.add("lit-group");
      row.cells[stub]?.classList.add("lit-stub");
    }
  }
}

function litMonth(published){
  const [y, m] = String(published || "").split("-");
  return m ? `${y}年${Number(m)}月` : y ? `${y}年` : "";
}

function litDay(published){
  const [y, m, d] = String(published || "").split("-");
  return d ? `${y}年${Number(m)}月${Number(d)}日` : litMonth(published);
}

function litAuthors(names){
  const shown = names.slice(0, LIT_AUTHORS).join("、");
  return names.length > LIT_AUTHORS ? `${shown} ほか${names.length - LIT_AUTHORS}名` : shown;
}

function litMarkHtml(marks){
  return marks.map(m => `<span class="lit-mark lit-mark-${mdEsc(m.key)}">${mdEsc(m.name)}</span>`).join("");
}

function litTagHtml(tags){
  return tags.filter(t => !LIT_QUIET_TAGS.has(t.value)).map(t => `<span class="lit-tag">${mdEsc(t.name)}</span>`).join("");
}

function litHighlight(text, q){
  const terms = q.split(/\s+/).filter(Boolean).map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if(!terms.length) return mdEsc(text);
  return String(text).split(new RegExp(`(${terms.join("|")})`, "gi"))
    .map((part, i) => i % 2 ? `<mark>${mdEsc(part)}</mark>` : mdEsc(part)).join("");
}

function litItemHtml(item, q){
  const match = item.match;
  const where = match && match.seq > 0 ? `<b>${litInline(match.section)}</b> ` : "";
  const more = match && match.sections > 1 ? `<span class="lit-meta">ほか ${match.sections - 1} 章にもある</span>` : "";
  return `<li><a class="lit-item" href="#literature/${item.work_id}" data-id="${item.work_id}">`
    + `<span class="lit-title">${litPlain(item.title)}</span>`
    + `<span class="lit-meta">${mdEsc(litAuthors(item.authors))}</span>`
    + `<span class="lit-meta">${mdEsc(litMonth(item.published))} · ${mdEsc(item.venue_name)}${litMarkHtml(item.marks)}</span>`
    + `<span class="lit-tags">${litTagHtml(item.tags)}</span>`
    + (match ? `<span class="lit-snip">${where}${litHighlight(match.snippet, q)}</span>${more}` : "")
    + `</a></li>`;
}

function litSelect(key, name, options, value, all){
  const opts = (all ? [`<option value="">${mdEsc(all)}</option>`] : [])
    .concat(options.map(o => `<option value="${mdEsc(o.value)}"${o.value === value ? " selected" : ""}>${mdEsc(o.name)}${o.count === undefined ? "" : `（${o.count}）`}</option>`));
  return `<label class="lit-pick${value && all ? " on" : ""}"><span>${mdEsc(name)}</span><select data-key="${key}">${opts.join("")}</select></label>`;
}

function litPaintFilters(){
  const s = litList, res = s.res;
  if(!res) return;
  $("#lit-views").innerHTML = LIT_VIEWS.map(([key, name]) =>
    `<button type="button" class="ftab${s.view === key ? " on" : ""}" data-view="${key}" aria-pressed="${s.view === key}">${name} ${fmt(res.views[key])}</button>`).join("");
  $("#lit-filters").innerHTML = res.facets.map(f => litSelect(f.key, f.name, f.options, s.picked[f.key] || "", "すべて")).join("")
    + litSelect("sort", "並び", LIT_SORTS.map(([value, name]) => ({value, name})), s.sort, "");
  const n = LIT_FILTERS.filter(k => s.picked[k]).length;
  $("#lit-narrow-n").textContent = n ? `（${n}）` : "";
  $("#lit-clear").hidden = !n;
}

function litPaintList(){
  const s = litList;
  litPaintFilters();
  const none = s.q || LIT_FILTERS.some(k => s.picked[k]) ? "当てはまる論文はありません。" : "まだ論文がありません。";
  const note = s.res && s.res.abstract_only ? "2 文字以下の語は、題名と要旨だけを探します。" : "";
  $("#lit-count").textContent = s.total ? `${fmt(s.total)} 件${note ? `　${note}` : ""}` : `${none}${note}`;
  $("#lit-items").innerHTML = s.items.map(item => litItemHtml(item, s.q)).join("");
  $("#lit-more").hidden = s.items.length >= s.total;
  const host = $("#lit-items");
  if(host.querySelector(".md-tex")) litKatex().then(() => litTypeset(host));
}

function litSave(){
  const {view, q, sort, picked, items} = litList;
  try { sessionStorage.setItem(LIT_KEEP_KEY, JSON.stringify({view, q, sort, picked, shown: items.length, open: $("#lit-narrow").open})); } catch(e) {}
}

function litRestore(){
  let kept;
  try { kept = JSON.parse(sessionStorage.getItem(LIT_KEEP_KEY) || "null"); } catch(e) { kept = null; }
  if(!kept) return LIT_PAGE;
  if(LIT_VIEWS.some(([key]) => key === kept.view)) litList.view = kept.view;
  if(LIT_SORTS.some(([key]) => key === kept.sort)) litList.sort = kept.sort;
  litList.q = String(kept.q || "").slice(0, 200);
  litList.picked = Object.fromEntries(LIT_FILTERS.filter(k => kept.picked && kept.picked[k]).map(k => [k, String(kept.picked[k])]));
  $("#lit-q").value = litList.q;
  $("#lit-narrow").open = !!kept.open;
  return Math.min(LIT_RESTORE_MAX, Math.max(LIT_PAGE, Number(kept.shown) || 0));
}

async function litFetch(limit, offset){
  const s = litList;
  if(s.ac) s.ac.abort();
  const ac = s.ac = new AbortController();
  const params = new URLSearchParams({view: s.view, sort: s.sort, limit, offset, ...s.picked});
  if(s.q) params.set("q", s.q);
  let res;
  try { res = await api(`/api/literature?${params}`, {signal: ac.signal}); }
  catch(e){
    if(ac.signal.aborted) return false;
    if(e.message !== "404"){
      $("#lit-count").textContent = "読み込めませんでした。";
      return false;
    }
    res = {total: 0, views: {listed: 0, borderline: 0}, abstract_only: false, facets: [], items: []};
  }
  if(ac !== s.ac) return false;
  s.res = res;
  s.total = res.total;
  s.items = offset ? s.items.concat(res.items) : res.items;
  litPaintList();
  litSave();
  return true;
}

function litShow(detail){
  $("#lit-top").hidden = detail;
  $("#lit-page").hidden = !detail;
}

async function loadLiterature(opts){
  litShow(false);
  const {res, items} = litList;
  if(!res) await litFetch(litRestore(), 0);
  else if(!(opts && opts.pop)) await litFetch(Math.min(LIT_RESTORE_MAX, Math.max(LIT_PAGE, items.length)), 0);
}

function litChanged(){
  clearTimeout(litList.timer);
  litFetch(LIT_PAGE, 0);
}

function litHeadHtml(d){
  const links = [
    d.landing_url && [d.landing_url, "公式ページ"],
    d.pdf_url && [d.pdf_url, "PDF"],
    !d.pdf_url && d.source_pdf_url && [d.source_pdf_url, "PDF（公式）"],
  ].filter(l => l && /^(?:https?:\/\/|\/api\/literature\/)/.test(l[0]));
  const related = LIT_RELATED.reduce((n, [key]) => n + d.related[key].total, 0);
  const actions = links.map(([url, name]) => litLink(url, mdEsc(name)))
    .concat(related ? `<button type="button" id="lit-to-rel">関連する論文（${related}）</button>` : []);
  const ids = d.ids.map(i => `${{arxiv: "arXiv", doi: "DOI", openalex: "OpenAlex"}[i.kind]} ${i.value}`).join(" · ");
  return `<h2 id="lit-h">${litPlain(d.title)}</h2>`
    + `<p class="lit-meta">${mdEsc(d.authors.join("、"))}</p>`
    + `<p class="lit-meta">${mdEsc(litDay(d.published))} · ${mdEsc(d.venue_name)}${litMarkHtml(d.marks)}<span class="lit-ids">${mdEsc(ids)}</span></p>`
    + `<p class="lit-tags">${litTagHtml(d.tags)}</p>`
    + (actions.length ? `<p class="lit-links">${actions.join("")}</p>` : "")
    + (d.credit ? `<p class="lit-meta lit-credit">Powered by ${litLink(d.credit.url, mdEsc(d.credit.name))}</p>` : "")
    + (d.abstract ? `<div class="lit-abstract"><h3>要旨</h3>${d.abstract.split(/\n\s*\n/).map(p => `<p>${litPlain(p)}</p>`).join("")}</div>` : "")
    + (d.text_note ? `<p class="lit-note">${mdEsc(d.text_note)}</p>` : "")
    + (d.attach ? litAttachHtml(d.attach) : "");
}

function litAttachHtml({again, max_mb}){
  return `<div id="lit-attach"><button type="button" class="btn" id="lit-pick-pdf">${again ? "PDF を付け直す" : "PDF を付ける"}</button>`
    + `<input type="file" id="lit-pdf" accept="application/pdf,.pdf" aria-label="付ける PDF" hidden>`
    + `<span class="lit-meta">${max_mb} MB、300 ページまで</span>`
    + `<progress id="lit-sent" max="1" value="0" aria-label="送った割合" hidden></progress>`
    + `<p id="lit-attach-msg" role="status"></p>`
    + `<p id="lit-attach-ask" hidden><button type="button" class="btn" data-ask="yes">この PDF を付ける</button> <button type="button" class="btn" data-ask="no">やめる</button></p></div>`;
}

function litSend({method, url}, file, onProgress){
  return new Promise(resolve => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, url);
    xhr.setRequestHeader("Content-Type", "application/pdf");
    xhr.setRequestHeader("X-Literature-Upload", "1");
    xhr.upload.onprogress = e => onProgress(e.lengthComputable ? e.loaded / e.total : 0);
    xhr.onloadend = () => {
      let error = null;
      try { error = JSON.parse(xhr.responseText).error || null; } catch(e) {}
      resolve({status: xhr.status, error});
    };
    xhr.send(file);
  });
}

function litSendFailure({status, error}, maxMb){
  if(error) return error.message;
  if(status === 401 || status === 403) return "ログインが切れています。画面を開き直してください。";
  if(status === 413) return `大きすぎます。${maxMb} MB までです。`;
  return "送れませんでした。通信とログインを確かめて、もう一度付けてください。";
}

async function litAttach(file, otherTitle){
  const p = litPaper, box = $("#lit-attach"), pick = $("#lit-pick-pdf"), bar = $("#lit-sent"), msg = $("#lit-attach-msg"), ask = $("#lit-attach-ask");
  const maxMb = p.data.attach.max_mb;
  ask.hidden = true;
  if(file.size > maxMb * 1024 * 1024){
    msg.textContent = litSendFailure({status: 413}, maxMb);
    return;
  }
  pick.disabled = true;
  bar.hidden = false;
  const to = {method: "PUT", url: `/api/literature/${p.id}/upload?other_title=${otherTitle}`};
  const done = await litSend(to, file, share => {
    bar.value = share;
    msg.textContent = share < 1 ? `送っています ${Math.round(share * 100)}%` : "PDF を確かめています";
  });
  if(done.status === 200) litList.res = null;
  if(!box.isConnected) return;
  pick.disabled = false;
  bar.hidden = true;
  if(done.status === 200){
    p.data = null;
    await openLiterature(p.id);
    if($("#lit-attach-msg")) $("#lit-attach-msg").textContent = "PDF を付けました。";
    return;
  }
  msg.textContent = litSendFailure(done, maxMb);
  ask.hidden = !(done.error && done.error.code === "TITLE_MISMATCH");
}

function litPlaceholder(chars){
  const width = Math.max(300, $("#lit-body").clientWidth || 0);
  return Math.round(Math.min(chars, 60000) * 170 / width + 60);
}

function litTocHtml(toc){
  return toc.map(h => `<li><button type="button" data-seq="${h.seq}">${litInline(h.title)}</button></li>`).join("");
}

function litBodyHtml(toc){
  return toc.map(h => h.kind === "references"
    ? `<details class="lit-sec lit-refs" id="lit-s-${h.seq}" data-seq="${h.seq}"><summary><h3>${litInline(h.title)}</h3></summary><div class="lit-md"></div></details>`
    : `<section class="lit-sec" id="lit-s-${h.seq}" data-seq="${h.seq}"><h3>${litInline(h.title)}</h3>`
      + `<div class="lit-md" style="min-height:${litPlaceholder(h.chars)}px"></div></section>`).join("");
}

function litRelHtml(related){
  const groups = LIT_RELATED.filter(([key]) => related[key].total).map(([key, name]) => {
    const {total, items} = related[key], rest = items.length - LIT_REL_SHOWN;
    const rows = items.map((item, i) => litItemHtml(item, "").replace("<li>", i < LIT_REL_SHOWN ? "<li>" : "<li hidden>")).join("");
    const beyond = total > items.length ? `<p class="lit-meta">全 ${fmt(total)} 本のうち新しい ${items.length} 本</p>` : "";
    return `<h4>${name}<span>${fmt(total)}</span></h4>${beyond}<ul class="lit-list">${rows}</ul>`
      + (rest > 0 ? `<button type="button" class="lit-rel-more">ほか ${rest} 本を表示</button>` : "");
  });
  return groups.length ? `<h3 id="lit-rel-h">関連する論文</h3>${groups.join("")}` : "";
}

function litGrown(sec){
  const {heights} = litPaper, now = sec.getBoundingClientRect().height;
  const delta = now - (heights.get(sec) ?? now);
  heights.set(sec, now);
  return delta;
}

function litReading(){
  return !$("#lit-page").hidden && $("#lit-page").offsetParent !== null;
}

function litHoldAbove(sections){
  if(!litReading()) return;
  let grown = 0, above = 0;
  for(const sec of sections){
    const bottom = sec.getBoundingClientRect().bottom;
    const delta = litGrown(sec);
    grown += delta;
    if(bottom - grown <= LIT_TOP) above += delta;
  }
  if(above) window.scrollBy(0, above);
}

function litFill(sec, html){
  const box = sec.querySelector(".lit-md"), above = sec.getBoundingClientRect().top < 0;
  litGrown(sec);
  box.style.minHeight = "";
  box.innerHTML = html;
  litTypeset(box);
  litWidth(box);
  litStub(box);
  const delta = litGrown(sec);
  if(above) window.scrollBy(0, delta);
}

function litLoadSection(seq){
  const p = litPaper, sec = $(`#lit-s-${seq}`);
  if(!sec) return Promise.resolve();
  if(!p.loaded.has(seq)) p.loaded.set(seq, (async () => {
    try {
      const [d] = await Promise.all([api(`/api/literature/${p.id}/sections/${seq}`, {signal: p.ac.signal}), litKatex()]);
      if(litPaper !== p) return;
      litFill(sec, litMd(d.text, {base: `/api/literature/${p.id}`, pdf: p.data.pdf_url}));
    } catch(e){
      if(litPaper !== p || p.ac.signal.aborted) return;
      p.loaded.delete(seq);
      litFill(sec, `<p class="sub">読み込めませんでした。<button type="button" class="lit-retry" data-seq="${seq}">もう一度読む</button></p>`);
    }
  })());
  return p.loaded.get(seq);
}

function litWatch(){
  const p = litPaper;
  p.watch = new IntersectionObserver(entries => {
    for(const e of entries){
      if(!e.isIntersecting) continue;
      p.watch.unobserve(e.target);
      litLoadSection(Number(e.target.dataset.seq));
    }
  }, {rootMargin: LIT_AHEAD});
  p.spy = new IntersectionObserver(entries => {
    for(const e of entries) if(e.isIntersecting) litMarkNow(Number(e.target.dataset.seq));
  }, {rootMargin: "-80px 0px -75% 0px"});
  p.size = new ResizeObserver(entries => litHoldAbove(entries.map(e => e.target)));
  for(const sec of document.querySelectorAll("#lit-body > .lit-sec")){
    p.size.observe(sec);
    p.spy.observe(sec);
    if(sec.tagName === "DETAILS") sec.addEventListener("toggle", () => sec.open && litLoadSection(Number(sec.dataset.seq)));
    else p.watch.observe(sec);
  }
}

function litMarkNow(seq){
  const list = $("#lit-toc-list");
  for(const b of list.querySelectorAll("button")){
    if(Number(b.dataset.seq) !== seq){ b.removeAttribute("aria-current"); continue; }
    b.setAttribute("aria-current", "location");
    $("#lit-now").innerHTML = b.innerHTML;
    const top = b.offsetTop - (b.offsetParent === list ? 0 : list.offsetTop);
    if(top < list.scrollTop || top + b.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTop = top - list.clientHeight / 2;
  }
}

function litDrop(){
  for(const w of [litPaper.watch, litPaper.spy, litPaper.size]) if(w) w.disconnect();
  if(litPaper.ac) litPaper.ac.abort();
}

function litTocWide(){
  return matchMedia("(min-width:1000px)").matches;
}

function litPaintPaper(){
  const d = litPaper.data;
  $("#lit-head").innerHTML = litHeadHtml(d);
  $("#lit-toc").hidden = !d.toc.length;
  $("#lit-toc").open = litTocWide();
  $("#lit-toc-list").innerHTML = litTocHtml(d.toc);
  $("#lit-now").textContent = "";
  $("#lit-body").innerHTML = litBodyHtml(d.toc);
  $("#lit-rel").innerHTML = litRelHtml(d.related);
  $("#lit-rel").hidden = !$("#lit-rel").innerHTML;
  litKatex().then(() => litTypeset($("#lit-page")));
  litWatch();
}

async function openLiterature(id){
  const work = Number(id);
  showTab("literature");
  writeRoute("literature", String(work));
  litShow(true);
  const same = litPaper.id === work && litPaper.data;
  window.scrollTo(0, same ? litPaper.y : 0);
  if(same) return;
  litDrop();
  const p = litPaper = {id: work, y: 0, data: null, ac: new AbortController(), watch: null, spy: null, size: null, loaded: new Map(), heights: new Map()};
  for(const sel of ["#lit-head", "#lit-toc-list", "#lit-body", "#lit-rel"]) $(sel).innerHTML = "";
  $("#lit-toc").hidden = $("#lit-rel").hidden = true;
  let d;
  try { d = await api(`/api/literature/${work}`, {signal: p.ac.signal}); }
  catch(e){
    if(litPaper !== p) return;
    $("#lit-head").innerHTML = `<p class="sub">${e.message === "404" ? "論文が見つかりません。" : "読み込めませんでした。"}</p>`;
    return;
  }
  if(litPaper !== p) return;
  p.data = d;
  litPaintPaper();
  if(litLeftFromRel.delete(work)) requestAnimationFrame(() => requestAnimationFrame(litToRel));
}

function litToRel(){
  $("#lit-rel").scrollIntoView({block: "start"});
}

function litJump(seq){
  const sec = $(`#lit-s-${seq}`);
  if(!sec) return;
  if(!litTocWide()) $("#lit-toc").open = false;
  if(sec.tagName === "DETAILS") sec.open = true;
  litLoadSection(seq);
  sec.scrollIntoView({block: "start"});
}

function litZoom(btn){
  const fig = btn.closest(".lit-fig"), img = btn.querySelector("img"), box = btn.parentElement;
  const on = !fig.classList.contains("zoom");
  if(on){
    const shown = img.clientWidth;
    img.style.width = `${Math.round(Math.min(Math.max(img.naturalWidth, shown * 2), shown * 3))}px`;
  }
  else img.style.width = "";
  fig.classList.toggle("zoom", on);
  btn.setAttribute("aria-pressed", String(on));
  btn.setAttribute("aria-label", on ? "図を元の大きさに戻す" : "図を大きくする");
  box.scrollLeft = 0;
}

$("#lit-search").addEventListener("submit", e => {
  e.preventDefault();
  $("#lit-q").blur();
  litChanged();
});
$("#lit-q").addEventListener("input", e => {
  litList.q = e.target.value.trim();
  clearTimeout(litList.timer);
  if(!e.isComposing) litList.timer = setTimeout(litChanged, 250);
});
$("#lit-q").addEventListener("compositionend", e => {
  litList.q = e.target.value.trim();
  clearTimeout(litList.timer);
  litList.timer = setTimeout(litChanged, 250);
});
$("#lit-views").addEventListener("click", e => {
  const b = e.target.closest("button[data-view]");
  if(!b) return;
  litList.view = b.dataset.view;
  litChanged();
});
$("#lit-filters").addEventListener("change", e => {
  const {key} = e.target.dataset, value = e.target.value;
  if(key === "sort") litList.sort = value;
  else if(value) litList.picked[key] = value;
  else delete litList.picked[key];
  litChanged();
});
$("#lit-clear").onclick = () => { litList.picked = {}; litChanged(); };
$("#lit-more").onclick = async () => {
  $("#lit-more").disabled = true;
  await litFetch(LIT_PAGE, litList.items.length);
  $("#lit-more").disabled = false;
};
$("#lit-items").addEventListener("click", e => {
  const a = e.target.closest("a[data-id]");
  if(!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  e.preventDefault();
  openLiterature(a.dataset.id);
  litList.fromList = true;
});
$("#lit-head").addEventListener("click", e => {
  const ask = e.target.closest("[data-ask]"), file = $("#lit-pdf") && $("#lit-pdf").files[0];
  if(e.target.closest("#lit-to-rel")) litToRel();
  if(e.target.closest("#lit-pick-pdf")){
    $("#lit-pdf").value = "";
    $("#lit-pdf").click();
  }
  if(ask && ask.dataset.ask === "yes" && file) litAttach(file, true);
  if(ask && ask.dataset.ask === "no"){
    $("#lit-attach-ask").hidden = true;
    $("#lit-attach-msg").textContent = "";
  }
});
$("#lit-head").addEventListener("change", e => { if(e.target.id === "lit-pdf" && e.target.files[0]) litAttach(e.target.files[0], false); });
$("#lit-rel").addEventListener("click", e => {
  const more = e.target.closest(".lit-rel-more"), a = e.target.closest("a[data-id]");
  if(more){
    const rest = [...more.previousElementSibling.querySelectorAll("li[hidden]")];
    for(const li of rest) li.hidden = false;
    more.remove();
    rest[0].querySelector("a").focus();
  }
  if(!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  e.preventDefault();
  litLeftFromRel.add(litPaper.id);
  litList.fromList = false;
  openLiterature(a.dataset.id);
});
$("#lit-narrow").addEventListener("toggle", () => litList.res && litSave());
window.addEventListener("scroll", () => { if(litReading()) litPaper.y = window.scrollY; }, {passive: true});
$("#lit-back").onclick = () => {
  if(litList.fromList) return history.back();
  writeRoute("literature");
  loadLiterature();
};
$("#lit-toc-list").addEventListener("click", e => {
  const b = e.target.closest("button[data-seq]");
  if(b) litJump(Number(b.dataset.seq));
});
$("#lit-body").addEventListener("click", e => {
  const zoom = e.target.closest(".lit-fig-btn"), retry = e.target.closest(".lit-retry");
  if(zoom) litZoom(zoom);
  if(retry) litLoadSection(Number(retry.dataset.seq));
});
$("#lit-body").addEventListener("load", e => {
  const sec = e.target.closest(".lit-sec"), box = sec && sec.getBoundingClientRect();
  if(!sec || box.bottom - box.height + (litPaper.heights.get(sec) ?? box.height) <= LIT_TOP) return;
  const above = e.target.getBoundingClientRect().top < LIT_TOP, delta = litGrown(sec);
  if(above) window.scrollBy(0, delta);
}, true);
document.addEventListener("click", e => {
  if(!litTocWide() && $("#lit-toc").open && !e.target.closest("#lit-toc")) $("#lit-toc").open = false;
});
document.addEventListener("keydown", e => {
  if(e.key === "Escape" && !litTocWide()) $("#lit-toc").open = false;
});
$("#lit-narrow").open = litTocWide();
matchMedia("(min-width:1000px)").addEventListener("change", e => { $("#lit-toc").open = e.matches; });

window.loadLiterature = loadLiterature;
window.openLiterature = openLiterature;
