const MD_LIST = /^\s*([-*+]|\d+[.)])\s+(.*)$/;
const MD_RULE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const MD_NUM = /^[-+−▲△]?[\d,.]+\s*(%|％|倍|円|百万円|億円|pt)?$/;
const mdEsc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function mdInline(text){
  return mdEsc(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, `<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>`);
}

function mdCells(line){
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => c.trim());
}

function mdAlign(body){
  const cls = c => MD_NUM.test(c) ? "num" : "l";
  return {
    head: j => body.length && body.every(r => cls(r[j] || "") === "num") ? "num" : "l",
    cell: cls,
  };
}

const MD_PLAIN = {
  headingShift: 3,
  inline: mdInline,
  paragraph: lines => `<p>${lines.map(mdInline).join("<br>")}</p>`,
  cells: mdCells,
  align: mdAlign,
  block: () => null,
};

function mdTable(rows, dialect){
  const [head, ...body] = rows.map(dialect.cells);
  const align = dialect.align(body);
  const th = (c, j) => `<th class="${align.head(j)}">${dialect.inline(c)}</th>`;
  const td = (c, j) => `<td class="${align.cell(c, j)}">${dialect.inline(c)}</td>`;
  return `<div class="tbl-wrap"><table class="sheet fm-md-tbl"><thead><tr>${head.map(th).join("")}</tr></thead>`
    + `<tbody>${body.map(r => `<tr>${r.map(td).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function mdHtml(text, dialect = MD_PLAIN){
  const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [], list = null;
  const flush = () => {
    if(para.length) out.push(dialect.paragraph(para));
    para = [];
    if(list) out.push(`<${list.tag}>${list.items.map(i => `<li>${dialect.inline(i)}</li>`).join("")}</${list.tag}>`);
    list = null;
  };
  for(let i = 0; i < lines.length; i++){
    const line = lines[i];
    if(!line.trim()){ flush(); continue; }
    const block = dialect.block(lines, i);
    if(block){
      flush();
      out.push(block.html);
      i = block.next - 1;
      continue;
    }
    const head = /^(#{1,6})\s+(.*)$/.exec(line);
    const item = MD_LIST.exec(line);
    if(head){
      flush();
      const n = Math.min(6, head[1].length + dialect.headingShift);
      out.push(`<h${n}>${dialect.inline(head[2])}</h${n}>`);
      continue;
    }
    if(line.trim().startsWith("|") && MD_RULE.test(lines[i + 1] || "")){
      flush();
      const rows = [line];
      for(i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(lines[i]);
      i--;
      out.push(mdTable(rows, dialect));
      continue;
    }
    if(item){
      const tag = /\d/.test(item[1]) ? "ol" : "ul";
      if(para.length || (list && list.tag !== tag)) flush();
      list = list || {tag, items: []};
      list.items.push(item[2]);
      continue;
    }
    if(list) flush();
    para.push(line.replace(/^\s*>\s?/, ""));
  }
  flush();
  return out.join("");
}
