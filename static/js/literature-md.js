const LIT_MAX_DEPTH = 6;
const LIT_ITEM = /^(\s*)([-*+]|(\d{1,9})[.)])(\s+)(.*)$/;
const LIT_FENCE = /^\s*(`{3,}|~{3,})/;
const LIT_FIGURE = /!\[([\s\S]{0,8000}?)\]\((?:(figures\/f\d{2,3}\.(?:png|jpg|gif|svg|webp))|pending:(https:\/\/[^\s()]+))\)/;
const LIT_QUOTED_PAGE = /^\s*(?:Figure|Fig\.|Table|図|表)[^(:：]{0,20}\(p\.\s?(\d{1,3})\)/;
const LIT_TOKEN = new RegExp([
  "`([^`\\n]+)`",
  "\\$\\$([^$]+)\\$\\$",
  "\\$((?:\\\\[\\s\\S]|[^\\s$\\\\])(?:(?:\\\\[\\s\\S]|[^$\\\\])*(?:\\\\[\\s\\S]|[^\\s$\\\\]))?)\\$",
  "\\[((?:\\\\.|[^\\[\\]\\\\])+)\\]\\((https?:\\/\\/[^\\s()]*(?:\\([^\\s()]*\\)[^\\s()]*)*)\\)",
  "<(https?:\\/\\/[^\\s<>]+)>",
  "\\\\([!-\\/:-@\\[-`{-~\\n])",
].join("|"), "g");

function litMoney(tex, next){
  if(!/^[\d.,]/.test(tex) || /[\\^_={}<>+*]/.test(tex)) return false;
  return /\d/.test(next || "") || /^[\d.,]+(?:\s|[-–—]|[kKmMbB]\b|$)/.test(tex) && /[A-Za-z]{3}/.test(tex);
}

function litTex(tex, display){
  return `<span class="md-tex"${display ? " data-display" : ""}>${mdEsc(tex)}</span>`;
}

function litLink(url, label){
  return `<a href="${mdEsc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
}

function litMarks(escaped){
  return escaped
    .replace(/\*\*(?=\S)([\s\S]+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(?=[^\s*])([^*]*?[^\s*])\*(?!\*)/g, "<em>$1</em>")
    .replace(/\+\+(?=\S)([\s\S]+?)\+\+/g, "<u>$1</u>")
    .replace(/_\(([^()]*)\)/g, "<sub>$1</sub>")
    .replace(/\^\(([^()]*)\)/g, "<sup>$1</sup>");
}

function litInline(text){
  const raw = String(text ?? "").replace(/[]/g, "").replace(/\\$/, "");
  const kept = [];
  const keep = html => `${kept.push(html) - 1}`;
  let out = "", at = 0, hit;
  LIT_TOKEN.lastIndex = 0;
  while((hit = LIT_TOKEN.exec(raw))){
    const [all, code, block, tex, label, url, bare, char] = hit;
    out += raw.slice(at, hit.index);
    at = hit.index + all.length;
    if(code !== undefined) out += keep(`<code>${mdEsc(code)}</code>`);
    else if(block !== undefined) out += keep(litTex(block, true));
    else if(tex !== undefined && litMoney(tex, raw[at])){
      out += "$";
      at = LIT_TOKEN.lastIndex = hit.index + 1;
    }
    else if(tex !== undefined) out += keep(litTex(tex, false));
    else if(label !== undefined){
      const inner = litMarks(mdEsc(label.replace(/\\([!-\/:-@\[-`{-~])/g, "$1")));
      out += keep(litLink(url.replace(/\\([!-\/:-@\[-`{-~])/g, "$1"), inner));
    }
    else if(bare !== undefined) out += keep(litLink(bare, mdEsc(bare)));
    else out += keep(char === "\n" ? "<br>" : mdEsc(char));
  }
  out += raw.slice(at);
  return litMarks(mdEsc(out)).replace(/(\d+)/g, (_, n) => kept[n]);
}

function litPlain(text){
  const raw = String(text ?? "").replace(/(\S)~(?=\S)/g, "$1 ");
  let out = "", at = 0, hit;
  LIT_TOKEN.lastIndex = 0;
  while((hit = LIT_TOKEN.exec(raw))){
    const [all, , block, tex, , , , char] = hit;
    if(block === undefined && char === undefined && (tex === undefined || litMoney(tex, raw[hit.index + all.length]))){
      LIT_TOKEN.lastIndex = hit.index + 1;
      continue;
    }
    out += mdEsc(raw.slice(at, hit.index)) + (char === undefined ? litTex(block ?? tex, false) : mdEsc(char));
    at = hit.index + all.length;
  }
  return out + mdEsc(raw.slice(at));
}

function litCells(line){
  return line.trim().replace(/^\|/, "").replace(/(?<!\\)\|$/, "").split(/(?<!\\)\|/).map(c => c.trim());
}

function litNumber(cell){
  const bare = cell.replace(/\\?[*]|\+\+|[$()[\]\s†‡]|\^\{?[*\\a-z]*\}?/g, "");
  return /^[-+−–]?[\d.,]+[%x]?(?:[,;±/–-][-+−–]?[\d.,]+%?)*$/.test(bare);
}

function litAlign(body){
  const wide = Math.max(0, ...body.map(r => r.length));
  const numeric = Array.from({length: wide}, (_, j) => {
    const filled = body.map(r => r[j] || "").filter(Boolean);
    return j > 0 && filled.length > 0 && filled.filter(litNumber).length * 2 > filled.length;
  });
  return {
    head: j => numeric[j] ? "num" : "l",
    cell: (c, j) => numeric[j] && (c.length <= 14 || litNumber(c)) ? "num" : "l",
  };
}

function litParagraph(lines){
  return `<p>${litInline(lines.map(line => line.replace(/ {2,}$/, "\\").trim()).join("\n"))}</p>`;
}

function litFigures(line, paper){
  let html = "", rest = line, hit;
  while((hit = LIT_FIGURE.exec(rest))){
    const [all, caption, file, url] = hit;
    const before = rest.slice(0, hit.index).trim();
    if(before) html += litParagraph([before]);
    html += `<figure class="lit-fig">`
      + (file ? `<div class="lit-fig-box"><button type="button" class="lit-fig-btn" aria-pressed="false" aria-label="図を大きくする">`
        + `<img src="${mdEsc(`${paper.base}/${file}`)}" alt="" loading="lazy" decoding="async"></button></div>`
        : `<p class="lit-fig-later">図はこれから取る。${litLink(url, "公式の図を開く")}</p>`)
      + (caption.trim() ? `<figcaption>${litInline(caption.trim())}</figcaption>` : "") + `</figure>`;
    rest = rest.slice(hit.index + all.length);
  }
  return html + (rest.trim() ? litParagraph([rest]) : "");
}

function litFence(lines, i){
  const mark = LIT_FENCE.exec(lines[i])[1];
  let end = i + 1;
  while(end < lines.length && !lines[end].trim().startsWith(mark)) end++;
  return {html: `<pre tabindex="0"><code>${mdEsc(lines.slice(i + 1, end).join("\n"))}</code></pre>`, next: Math.min(end + 1, lines.length)};
}

function litDisplayMath(lines, i){
  let text = lines[i].trim().slice(2), end = i;
  while(!text.includes("$$")){
    end++;
    if(end >= lines.length || !lines[end].trim() && end > i + 1) return null;
    text += `\n${lines[end]}`;
  }
  const at = text.indexOf("$$"), rest = text.slice(at + 2).trim();
  if(!text.slice(0, at).trim() || rest.includes("$$")) return null;
  return {html: `<div class="lit-math" tabindex="0">${litTex(text.slice(0, at).trim(), true)}</div>${rest ? litParagraph([rest]) : ""}`, next: end + 1};
}

function litItems(lines, i, paper, depth){
  const first = LIT_ITEM.exec(lines[i]);
  const base = first[1].length, ordered = first[3] !== undefined;
  const items = [];
  let at = i;
  while(at < lines.length){
    const hit = LIT_ITEM.exec(lines[at]);
    if(!hit || hit[1].length > base + 1 || hit[1].length < base || (hit[3] !== undefined) !== ordered) break;
    const inner = [hit[5]], indent = hit[1].length + 2;
    let end = at + 1, next = end;
    while(next < lines.length){
      const line = lines[next];
      if(!line.trim()){ next++; continue; }
      if(line.search(/\S/) < indent) break;
      for(; end < next; end++) inner.push("");
      inner.push(line.slice(Math.min(line.search(/\S/), hit[1].length + hit[2].length + hit[4].length)));
      end = ++next;
    }
    items.push({number: hit[3], text: inner});
    at = next < lines.length && LIT_ITEM.test(lines[next]) ? next : end;
  }
  const html = items.map(({number, text}) => {
    const own = number === undefined ? null : new RegExp(`^((?:\\d+\\.)*${number}):\\s+`).exec(text[0]);
    if(own) text[0] = text[0].slice(own[0].length);
    const marker = own && own[1] !== number ? ` style="list-style-type:'${own[1]} '"` : "";
    const body = text.length === 1 && !LIT_FIGURE.test(text[0]) ? litParagraph(text) : litMd(text.join("\n"), paper, depth + 1);
    return `<li${number === undefined ? "" : ` value="${Number(number)}"`}${marker}>${body}</li>`;
  }).join("");
  const tag = ordered ? "ol" : "ul";
  return {html: `<${tag}>${html}</${tag}>`, next: at};
}

function litQuote(lines, i, paper, depth){
  let end = i;
  while(end < lines.length && /^\s*>/.test(lines[end])) end++;
  const text = lines.slice(i, end).map(l => l.replace(/^\s*>\s?/, ""));
  const page = paper.pdf && LIT_QUOTED_PAGE.exec(text[0]);
  const link = page ? `<p><a href="${mdEsc(paper.pdf)}#page=${Number(page[1])}" target="_blank" rel="noopener noreferrer">PDF の ${Number(page[1])} ページを開く</a></p>` : "";
  return {html: `<blockquote>${litMd(text.join("\n"), paper, depth + 1)}${link}</blockquote>`, next: end};
}

function litBlock(lines, i, paper, depth){
  const line = lines[i];
  if(LIT_FENCE.test(line)) return litFence(lines, i);
  if(line.trim().startsWith("$$")) return litDisplayMath(lines, i);
  if(!line.trim().startsWith("|") && LIT_FIGURE.test(line)) return {html: litFigures(line, paper), next: i + 1};
  if(/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) return {html: "<hr>", next: i + 1};
  if(depth >= LIT_MAX_DEPTH) return null;
  if(/^\s*>/.test(line)) return litQuote(lines, i, paper, depth);
  if(LIT_ITEM.test(line)) return litItems(lines, i, paper, depth);
  return null;
}

function litMd(text, paper, depth = 0){
  return mdHtml(text, {
    headingShift: 1, inline: litInline, paragraph: litParagraph, cells: litCells, align: litAlign,
    block: (lines, i) => litBlock(lines, i, paper, depth),
  });
}
