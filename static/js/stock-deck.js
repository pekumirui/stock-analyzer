let stockDecks = null;
let stockDeckKey = "";
let stockDeckPage = 1;
let stockDeckQuery = "";

const DECK_TEXT_STATUS = {
  mostly_native_text: "文字あり",
  text_ok_with_image_charts: "図表画像あり",
  partial_no_text: "一部ページ文字なし",
  all_no_text_scan_or_image: "文字なし（画像）",
  all_no_text_outlined: "文字なし（アウトライン）",
};

const deckEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function deckHighlight(text, query){
  const terms = String(query || "").normalize("NFKC").trim().split(/\s+/).filter(Boolean);
  const src = String(text ?? "");
  if(!terms.length) return deckEsc(src);
  const pattern = terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  const re = new RegExp(`(${pattern})`, "gi");
  return src.split(re).map((part, i) => i % 2 === 1 ? `<mark>${deckEsc(part)}</mark>` : deckEsc(part)).join("");
}

function deckCodeFromUrl(pdfUrl, fallback){
  if(fallback) return fallback;
  const m = String(pdfUrl || "").match(/^\/api\/stock\/([^/]+)\/decks\//);
  return m ? m[1] : "";
}

function deckPdfUrl(code, key, page){
  const base = `/api/stock/${code}/decks/${key}/pdf`;
  return page && page > 1 ? `${base}#page=${page}` : base;
}

function deckPageImageUrl(code, key, page){
  return `/api/stock/${code}/decks/${key}/pages/${page}/image`;
}

function resetStockDecks(){
  stockDecks = null;
  stockDeckKey = "";
  stockDeckPage = 1;
  stockDeckQuery = "";
  const body = $("#st-deck-body");
  if(body) body.innerHTML = "";
  const q = $("#st-deck-q");
  if(q) q.value = "";
  const clear = $("#st-deck-clear");
  if(clear) clear.hidden = true;
  const hits = $("#st-deck-hits");
  if(hits){ hits.innerHTML = ""; hits.hidden = true; }
  const wrap = $("#st-news-wrap");
  if(wrap) wrap.hidden = false;
}

function deckSearchHtml(res){
  const q = res.query || "";
  const hits = res.hits || [];
  const noText = res.no_text_decks || [];
  let h = `<div class="dk-search-meta"><span class="sub">「${deckEsc(q)}」 ${hits.length} ページ該当`
    + `（索引済み ${res.indexed_decks} / ${res.total_decks} 資料）</span></div>`;
  if(noText.length){
    const items = noText.slice(0, 8).map(d =>
      `<a href="#" class="dk-notext-link" data-deck="${deckEsc(d.key)}">${deckEsc((d.pubdate || "").slice(0, 10))} ${deckEsc(d.title)}</a>`
    ).join("、");
    const more = noText.length > 8 ? ` ほか ${noText.length - 8} 件` : "";
    h += `<p class="dk-warn sub">文字抽出できない資料が ${noText.length} 件あるため検索漏れになる場合があります: ${items}${more}</p>`;
  }
  if(!hits.length){
    h += `<p class="sub dk-empty">該当するページが見つかりませんでした。</p>`;
    return h;
  }
  const rows = hits.map(hit => {
    const day = (hit.pubdate || "").slice(0, 10);
    const imgBadge = hit.has_large_image ? `<span class="dk-badge">図表</span>` : "";
    return `<tr class="go" data-deck="${deckEsc(hit.key)}" data-page="${hit.page}">`
      + `<td class="l dk-date">${deckEsc(day)}</td>`
      + `<td class="l dk-hit-doc">${deckEsc(hit.title)}</td>`
      + `<td class="r dk-hit-p">p.${hit.page}</td>`
      + `<td class="l dk-hit-body">`
      + `<div class="dk-hit-head">${deckHighlight(hit.heading || "(見出しなし)", q)}${imgBadge}</div>`
      + `<div class="dk-hit-snip sub">${deckHighlight(hit.snippet || "", q)}</div>`
      + `</td></tr>`;
  }).join("");
  h += `<div class="tbl-wrap"><table class="sheet dk-hits"><thead><tr>`
    + `<th class="l">開示日</th><th class="l">資料</th><th class="r">頁</th><th class="l">該当箇所</th>`
    + `</tr></thead><tbody>${rows}</tbody></table></div>`;
  return h;
}

function deckPageBadge(p){
  const badges = [];
  if(p.no_text) badges.push(`<span class="dk-badge warn">文字なし</span>`);
  else if(p.has_large_image) badges.push(`<span class="dk-badge">図表</span>`);
  return badges.join("");
}

function deckDocHtml(d, width, initialPage = 1, code = ""){
  const doc = d.document || {};
  const pages = d.pages || [];
  const useCode = deckCodeFromUrl(doc.pdf_url, code);
  const total = doc.pages || pages.length || 0;
  const page = Math.max(1, Math.min(total || 1, Number(initialPage) || 1));
  const pdfLink = useCode && doc.key ? deckPdfUrl(useCode, doc.key, page) : (doc.pdf_url || "");
  const statusLabel = doc.text_status ? (DECK_TEXT_STATUS[doc.text_status] || doc.text_status) : "";

  let h = `<div class="dk-head"><b>${deckEsc(doc.title || "")}</b>`
    + `<span class="sub">${deckEsc((doc.pubdate || "").slice(0, 10))}</span>`;
  if(total) h += `<span class="sub">${total} ページ</span>`;
  if(statusLabel){
    h += `<span class="dk-badge${doc.has_no_text ? " warn" : ""}">${deckEsc(statusLabel)}</span>`;
  }
  if(pdfLink) h += `<a class="dk-pdf-link" href="${deckEsc(pdfLink)}" target="_blank" rel="noopener noreferrer">原本 PDF を開く</a>`;
  if(doc.url) h += `<a href="${deckEsc(doc.url)}" target="_blank" rel="noopener noreferrer">外部リンク</a>`;
  h += `</div>`;

  if(doc.has_no_text){
    h += `<p class="dk-warn sub">この資料は文字データが少ない・無いページを含むため、検索でヒットしない箇所があります。原本スライドで確認してください。</p>`;
  }

  if(!doc.indexed || !pages.length){
    h += `<p class="sub dk-meta">目次・検索索引が未作成のため、原本 PDF を表示しています。</p>`;
    if(pdfLink){
      h += `<div class="dk-stage"><div class="dk-view"><iframe class="dk-pdf" title="原本 PDF" src="${deckEsc(pdfLink)}"></iframe></div></div>`;
    }
    return h;
  }

  const tocItems = pages.map(p => {
    const active = p.page === page ? " on" : "";
    const label = p.heading || (p.no_text ? "(文字なしページ)" : "(見出しなし)");
    const searchKey = `${p.page} ${label} ${p.excerpt || ""}`.toLowerCase();
    return `<button type="button" class="dk-toc-item${active}" data-page="${p.page}" data-filter="${deckEsc(searchKey)}">`
      + `<span class="dk-toc-num">p.${p.page}</span>`
      + `<span class="dk-toc-title">${deckEsc(label)}</span>`
      + deckPageBadge(p)
      + `</button>`;
  }).join("");

  const imgSrc = useCode && doc.key ? deckPageImageUrl(useCode, doc.key, page) : "";
  const viewHtml = imgSrc
    ? `<img class="dk-img" src="${deckEsc(imgSrc)}" alt="p.${page}">`
    : (pdfLink ? `<iframe class="dk-pdf" title="原本 PDF" src="${deckEsc(pdfLink)}"></iframe>` : "");

  h += `<div class="dk-layout">`
    + `<aside class="dk-toc" aria-label="スライド目次">`
    + `<input type="search" class="dk-toc-filter" placeholder="目次を絞り込み" aria-label="目次を絞り込み">`
    + `<div class="dk-toc-list">${tocItems}</div>`
    + `</aside>`
    + `<div class="dk-stage">`
    + `<div class="dk-bar">`
    + `<div class="dk-nav">`
    + `<button type="button" class="btn dk-prev"${page <= 1 ? " disabled" : ""}>← 前</button>`
    + `<span class="dk-pos">p.<b class="dk-cur">${page}</b> / ${total}</span>`
    + `<button type="button" class="btn dk-next"${page >= total ? " disabled" : ""}>次 →</button>`
    + `</div>`
    + `<div class="dk-modes" role="group" aria-label="表示形式">`
    + `<button type="button" class="btn dk-mode on" data-mode="image">スライド</button>`
    + `<button type="button" class="btn dk-mode" data-mode="pdf">PDF</button>`
    + `<button type="button" class="btn dk-mode" data-mode="text">テキスト</button>`
    + `</div>`
    + `</div>`
    + `<div class="dk-view">${viewHtml}</div>`
    + `</div>`
    + `</div>`;
  return h;
}

function bindDeckViewer(host, d, code, initialPage = 1){
  if(host && host._deckAc){ host._deckAc.abort(); host._deckAc = null; }
  const doc = d.document || {};
  const pages = d.pages || [];
  if(!doc.indexed || !pages.length || !host) return;
  const ac = host._deckAc = new AbortController();
  const useCode = deckCodeFromUrl(doc.pdf_url, code);
  const key = doc.key;
  const total = doc.pages || pages.length;
  let curPage = Math.max(1, Math.min(total, Number(initialPage) || 1));
  let curMode = "image";
  let textAc = null;

  const view = host.querySelector(".dk-view");
  const curEl = host.querySelector(".dk-cur");
  const prevBtn = host.querySelector(".dk-prev");
  const nextBtn = host.querySelector(".dk-next");
  const pdfLinkEl = host.querySelector(".dk-pdf-link");
  const filterEl = host.querySelector(".dk-toc-filter");
  const tocBtns = [...host.querySelectorAll(".dk-toc-item")];
  const modeBtns = [...host.querySelectorAll(".dk-mode")];

  async function renderStage(){
    if(textAc){ textAc.abort(); textAc = null; }
    if(curEl) curEl.textContent = String(curPage);
    if(prevBtn) prevBtn.disabled = curPage <= 1;
    if(nextBtn) nextBtn.disabled = curPage >= total;
    if(pdfLinkEl && useCode && key) pdfLinkEl.href = deckPdfUrl(useCode, key, curPage);
    tocBtns.forEach(b => b.classList.toggle("on", Number(b.dataset.page) === curPage));
    modeBtns.forEach(b => b.classList.toggle("on", b.dataset.mode === curMode));
    if(!view) return;
    if(curMode === "image"){
      view.innerHTML = `<img class="dk-img" src="${deckEsc(deckPageImageUrl(useCode, key, curPage))}" alt="p.${curPage}">`;
      return;
    }
    if(curMode === "pdf"){
      view.innerHTML = `<iframe class="dk-pdf" title="原本 PDF" src="${deckEsc(deckPdfUrl(useCode, key, curPage))}"></iframe>`;
      return;
    }
    view.innerHTML = `<p class="sub dk-loading">読み込み中…</p>`;
    const reqAc = textAc = new AbortController();
    const targetPage = curPage;
    try {
      const res = await api(`/api/stock/${useCode}/decks/${key}/pages/${targetPage}`, {signal: reqAc.signal});
      if(reqAc.signal.aborted || ac.signal.aborted || curMode !== "text" || curPage !== targetPage) return;
      const body = res.text || "";
      view.innerHTML = `<div class="dk-text-box">`
        + `<div class="dk-text-head"><b>p.${res.page} ${deckEsc(res.heading || "")}</b> <span class="sub">${res.chars} 字</span></div>`
        + (body ? `<pre class="dk-text">${deckEsc(body)}</pre>` : `<p class="sub">このページには抽出された文字がありません。</p>`)
        + `</div>`;
    } catch(e){
      if(e.name === "AbortError" || reqAc.signal.aborted) return;
      view.innerHTML = `<p class="sub">テキストを読み込めませんでした。</p>`;
    }
  }

  function gotoPage(p){
    const next = Math.max(1, Math.min(total, Number(p) || 1));
    if(next === curPage) return;
    curPage = next;
    if(key === stockDeckKey) stockDeckPage = curPage;
    renderStage();
  }

  host.addEventListener("click", e => {
    const toc = e.target.closest(".dk-toc-item");
    if(toc){ gotoPage(toc.dataset.page); return; }
    const mode = e.target.closest(".dk-mode");
    if(mode && mode.dataset.mode !== curMode){
      curMode = mode.dataset.mode;
      renderStage();
      return;
    }
    if(e.target.closest(".dk-prev")){ gotoPage(curPage - 1); return; }
    if(e.target.closest(".dk-next")){ gotoPage(curPage + 1); }
  }, {signal: ac.signal});

  if(filterEl){
    filterEl.addEventListener("input", () => {
      const q = filterEl.value.trim().toLowerCase();
      tocBtns.forEach(b => { b.hidden = !!q && !String(b.dataset.filter || "").includes(q); });
    }, {signal: ac.signal});
  }
}

function renderStockDecks(){
  if(!stockDeckKey){
    stockSub = "news";
    renderStockSub();
    return;
  }
  showStockDeck(stockDeckKey, stockDeckPage);
}

async function showStockDeck(key, page = 1){
  const body = $("#st-deck-body");
  body.innerHTML = "";
  const code = stockCode;
  const startPage = Math.max(1, Number(page) || 1);
  let d;
  try {
    d = await api(`/api/stock/${code}/decks/${key}`, {signal: stockAc.signal});
  } catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    stockMsg(String(e.message) === "404" ? "説明資料が見つかりません。" : "読み込めませんでした。");
    return;
  }
  if(code !== stockCode || key !== stockDeckKey) return;
  body.innerHTML = deckDocHtml(d, body.clientWidth, startPage, code);
  bindDeckViewer(body, d, code, startPage);
}

async function runStockDeckSearch(rawQuery){
  const code = stockCode;
  const q = String(rawQuery || "").trim();
  const hitsBox = $("#st-deck-hits");
  const newsWrap = $("#st-news-wrap");
  const clearBtn = $("#st-deck-clear");
  stockDeckQuery = q;
  if(!q){
    if(hitsBox){ hitsBox.innerHTML = ""; hitsBox.hidden = true; }
    if(newsWrap) newsWrap.hidden = false;
    if(clearBtn) clearBtn.hidden = true;
    return;
  }
  if(clearBtn) clearBtn.hidden = false;
  if(newsWrap) newsWrap.hidden = true;
  if(hitsBox){
    hitsBox.hidden = false;
    hitsBox.innerHTML = `<p class="sub">検索中…</p>`;
  }
  let res;
  try {
    res = await api(`/api/stock/${code}/decks/search?q=${encodeURIComponent(q)}`, {signal: stockAc.signal});
  } catch(e){
    if(e.name === "AbortError" || code !== stockCode) return;
    if(hitsBox) hitsBox.innerHTML = `<p class="sub">検索できませんでした。</p>`;
    return;
  }
  if(code !== stockCode || stockDeckQuery !== q) return;
  if(hitsBox) hitsBox.innerHTML = deckSearchHtml(res);
}

if(typeof document !== "undefined"){
  const backBtn = $("#st-deck-back");
  if(backBtn) backBtn.addEventListener("click", e => {
    e.preventDefault();
    stockDeckKey = "";
    stockDeckPage = 1;
    stockSub = "news";
    writeRoute("stock", stockRoutePath());
    renderStockSub();
  });
  const form = $("#st-deck-search");
  if(form) form.addEventListener("submit", e => {
    e.preventDefault();
    runStockDeckSearch($("#st-deck-q").value);
  });
  const clearBtn = $("#st-deck-clear");
  if(clearBtn) clearBtn.addEventListener("click", () => {
    $("#st-deck-q").value = "";
    runStockDeckSearch("");
  });
  const hitsBox = $("#st-deck-hits");
  if(hitsBox) hitsBox.addEventListener("click", e => {
    const link = e.target.closest(".dk-notext-link");
    if(link){
      e.preventDefault();
      openStockNewsDeck(link.dataset.deck, 1);
      return;
    }
    const tr = e.target.closest("tr.go");
    if(!tr || !tr.dataset.deck) return;
    openStockNewsDeck(tr.dataset.deck, Number(tr.dataset.page) || 1);
  });
}

if(typeof module !== "undefined") module.exports = {deckDocHtml, deckSearchHtml, deckHighlight, bindDeckViewer};
