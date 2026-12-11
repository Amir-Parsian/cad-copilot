/* CAD Copilot: Markdown to HTML for the chat transcript (window.CopilotMarkdown).
 *
 * A small CommonMark-like renderer for what models write: paragraphs (a single newline is a line
 * break), ATX and setext headings, fenced code blocks, block quotes, rules, GFM tables and lists.
 * Lists keep their numbers (an ordered list may start at 3; a list interrupted by a code block
 * continues with the right number), allow blank lines between items, nest by indentation and hold
 * paragraphs and code blocks of their own. Inline: code spans, bold, italics, strike-through,
 * links and bare web addresses, backslash escapes.
 *
 * Everything is HTML-escaped first; the only tags produced are the ones written here, and links are
 * http(s) or mailto only. No DOM is needed, so tests run it in Node (tests/js/markdown.test.js). */
"use strict";

(function (root) {
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ESC[c]);

  // ------------------------------------------------------------------
  // inline
  // ------------------------------------------------------------------
  const PH = "\u0000";  // placeholders: \u0000<index>\u0000
  const SAFE_URL = /^(https?:\/\/|mailto:)/i;

  function inline(text) {
    const stash = [];
    const keep = (html) => { stash.push(html); return `${PH}${stash.length - 1}${PH}`; };
    let s = String(text).replace(/\u0000/g, "");

    // code spans first: nothing inside them is Markdown
    s = s.replace(/(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g, (_, ticks, code) => {
      let c = code.replace(/\n/g, " ");
      if (/^ .*[^ ].* $/.test(c)) c = c.slice(1, -1);
      return keep(`<code>${escapeHtml(c)}</code>`);
    });
    // backslash escapes
    s = s.replace(/\\([!"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~])/g, (_, c) => keep(escapeHtml(c)));
    // links: [text](url "title"), one level of parentheses in the address
    s = s.replace(/!?\[([^\]]*)\]\(\s*<?((?:[^()\s<>]|\([^()\s]*\))+)>?(?:\s+"[^"]*")?\s*\)/g, (m, label, url) => {
      if (!SAFE_URL.test(url)) return m;
      return keep(`<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${
        emphasis(escapeHtml(label || url))}</a>`);
    });
    // autolinks <https://...> and bare addresses
    s = s.replace(/<((?:https?:\/\/|mailto:)[^\s<>]+)>/gi, (_, url) => keep(link(url)));
    s = s.replace(/\bhttps?:\/\/[^\s<>"\u0000]+/gi, (found) => {
      // punctuation at the end belongs to the sentence; a ")" only closes a "(" in the address
      let url = found;
      for (;;) {
        const c = url[url.length - 1];
        if (".,:;!?'*_]".includes(c)) url = url.slice(0, -1);
        else if (c === ")" && (url.match(/\(/g) || []).length < (url.match(/\)/g) || []).length) url = url.slice(0, -1);
        else break;
      }
      return keep(link(url)) + found.slice(url.length);
    });

    s = emphasis(escapeHtml(s));
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => stash[+i]).replace(/\u0000(\d+)\u0000/g, (_, i) => stash[+i]);
  }

  function link(url) {
    const u = escapeHtml(url);
    return `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`;
  }

  // bold, italics and strike-through on escaped text (which holds no tags yet)
  function emphasis(s) {
    s = s.replace(/\*\*\*(?=\S)([\s\S]*?\S)\*\*\*/g, "<b><i>$1</i></b>");
    s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, "<b>$1</b>");
    s = s.replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)/g, "$1<b>$2</b>");
    s = s.replace(/(^|[^*\w])\*(?=[^\s*])([\s\S]*?[^\s*])\*(?![*\w])/g, "$1<i>$2</i>");
    s = s.replace(/(^|[^\w])_(?=[^\s_])([\s\S]*?[^\s_])_(?!\w)/g, "$1<i>$2</i>");
    s = s.replace(/~~(?=\S)([\s\S]*?\S)~~/g, "<del>$1</del>");
    return s;
  }

  // ------------------------------------------------------------------
  // blocks
  // ------------------------------------------------------------------
  const FENCE = /^( {0,3})(`{3,}|~{3,})\s*([^`\s]*)[^`]*$/;
  const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$/;
  const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
  const QUOTE = /^ {0,3}> ?(.*)$/;
  const ITEM = /^(\s*)([-*+]|(\d{1,9})([.)]))(?:([ \t]+)(.*)|[ \t]*)$/;
  const SETEXT = /^ {0,3}(=+|-+)[ \t]*$/;
  const TABLE_SEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

  const blank = (l) => !l.trim();
  const indentOf = (l) => { const m = l.match(/^[ \t]*/)[0]; return m.replace(/\t/g, "    ").length; };

  function stripIndent(line, n) {
    let i = 0;
    let col = 0;
    while (i < line.length && col < n && (line[i] === " " || line[i] === "\t")) {
      col += line[i] === "\t" ? 4 - (col % 4) : 1;
      i++;
    }
    return line.slice(i);
  }

  function parseItem(line) {
    const m = line.match(ITEM);
    if (!m) return null;
    const indent = indentOf(m[1]);
    const ordered = m[3] !== undefined;
    const marker = m[2];
    const gap = m[5] ? m[5].replace(/\t/g, "    ").length : 1;
    // content starts after the marker and its spaces (one space if it is followed by more than four)
    const offset = indent + marker.length + (gap > 4 ? 1 : gap);
    return { indent, ordered, start: ordered ? parseInt(m[3], 10) : 1, delim: ordered ? m[4] : marker,
      offset, text: m[6] === undefined ? "" : (gap > 4 ? " ".repeat(gap - 1) : "") + m[6] };
  }

  // can this line start a block that ends a paragraph?
  function startsBlock(line) {
    return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || !!parseItem(line);
  }

  function isTableStart(lines, i) {
    return lines[i].includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes("-")
      && (lines[i + 1].includes("|") || lines[i].trim().startsWith("|"));
  }

  function splitRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
    const cells = [];
    let cur = "";
    let ticks = 0;
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
      if (c === "`") ticks ^= 1;
      if (c === "|" && !ticks) { cells.push(cur); cur = ""; continue; }
      cur += c;
    }
    cells.push(cur);
    return cells.map((c) => c.trim());
  }

  function table(lines, i, out) {
    const head = splitRow(lines[i]);
    const align = splitRow(lines[i + 1]).map((c) => {
      const left = c.startsWith(":");
      const right = c.endsWith(":");
      return left && right ? "center" : right ? "right" : left ? "left" : "";
    });
    const cell = (tag, text, k) => {
      const a = align[k] ? ` class="al-${align[k]}"` : "";
      return `<${tag}${a}>${inline(text || "")}</${tag}>`;
    };
    let j = i + 2;
    const rows = [];
    for (; j < lines.length && !blank(lines[j]) && lines[j].includes("|") && !startsBlock(lines[j]); j++) {
      rows.push(splitRow(lines[j]));
    }
    out.push(`<table><thead><tr>${head.map((c, k) => cell("th", c, k)).join("")}</tr></thead>${
      rows.length ? `<tbody>${rows.map((r) => `<tr>${head.map((_, k) => cell("td", r[k], k)).join("")}</tr>`).join("")}</tbody>` : ""
    }</table>`);
    return j;
  }

  // Copy a fenced code block that starts with ``opener`` (already copied) into ``target``, from
  // lines[i] up to its closing fence, whatever the lines' indentation. Returns the index after it.
  function takeFence(lines, i, opener, target, strip) {
    const f = opener.match(FENCE);
    if (!f) return i;
    for (; i < lines.length; i++) {
      target.push(stripIndent(lines[i], strip));
      const close = lines[i].match(/^\s*(`{3,}|~{3,})[ \t]*$/);
      if (close && close[1][0] === f[2][0] && close[1].length >= f[2].length) return i + 1;
    }
    return i;
  }

  // A list starting at lines[i] (its first item ``first``). Returns the index after it.
  function list(lines, i, out, first) {
    const ordered = first.ordered;
    const items = [];
    let loose = false;
    let cur = null;
    let gap = false;  // a blank line came before this line
    while (i < lines.length) {
      const line = lines[i];
      if (blank(line)) {
        if (cur) cur.lines.push("");
        gap = true;
        i++;
        continue;
      }
      const it = parseItem(line);
      const ind = indentOf(line);
      if (it && it.ordered === ordered && it.indent <= first.indent + 3 && (!cur || it.indent < cur.offset)) {
        if (cur && gap) loose = true;  // blank lines between items
        cur = { offset: it.offset, lines: [it.text], start: it.start };
        items.push(cur);
        gap = false;
        i = takeFence(lines, i + 1, it.text, cur.lines, it.offset);
        continue;
      }
      // the item's own content: indented to its text, or (more lenient than CommonMark) a nested
      // list or code block indented past the list's marker
      if (ind >= cur.offset || (ind > first.indent && (it || FENCE.test(line)))) {
        if (gap && !it) loose = true;
        const strip = Math.min(ind, cur.offset);
        const content = stripIndent(line, strip);
        cur.lines.push(content);
        gap = false;
        i = takeFence(lines, i + 1, content, cur.lines, strip);
        continue;
      }
      // a lazy continuation line of the item's paragraph
      const last = cur.lines[cur.lines.length - 1];
      if (!gap && !startsBlock(line) && !isTableStart(lines, i) && !/^\s*(`{3,}|~{3,})/.test(last)) {
        cur.lines.push(line.trim());
        i++;
        continue;
      }
      break;
    }
    // blank lines at the end belong after the list
    for (const it of items) while (it.lines.length && blank(it.lines[it.lines.length - 1])) it.lines.pop();
    const tag = ordered ? "ol" : "ul";
    const start = ordered && items[0].start !== 1 ? ` start="${items[0].start}"` : "";
    out.push(`<${tag}${start}>`);
    for (const it of items) out.push(`<li>${blocks(it.lines, !loose)}</li>`);
    out.push(`</${tag}>`);
    return i;
  }

  // Render lines as blocks. ``tight``: paragraphs without <p> (the items of a tight list).
  function blocks(lines, tight) {
    const out = [];
    let para = [];
    const flush = () => {
      if (!para.length) return;
      const html = para.map((l) => inline(l.trim())).join("<br>");
      out.push(tight ? html : `<p>${html}</p>`);
      para = [];
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (blank(line)) { flush(); i++; continue; }
      const fence = line.match(FENCE);
      if (fence) {
        flush();
        const [, pad, mark, lang] = fence;
        const code = [];
        for (i++; i < lines.length; i++) {
          const close = lines[i].match(/^ {0,3}(`{3,}|~{3,})[ \t]*$/);
          if (close && close[1][0] === mark[0] && close[1].length >= mark.length) { i++; break; }
          code.push(stripIndent(lines[i], pad.length));
        }
        const cls = lang ? ` class="language-${escapeHtml(lang.replace(/[^\w+#.-]/g, ""))}"` : "";
        out.push(`<pre><code${cls}>${escapeHtml(code.join("\n"))}</code></pre>`);
        continue;
      }
      // setext heading: a paragraph line underlined with === or ---
      if (para.length === 1 && SETEXT.test(line)) {
        const lv = line.trim()[0] === "=" ? 3 : 4;
        out.push(`<h${lv}>${inline(para[0].trim())}</h${lv}>`);
        para = [];
        i++;
        continue;
      }
      const hm = line.match(HEADING);
      if (hm) {
        flush();
        const lv = Math.min(hm[1].length + 2, 6);
        out.push(`<h${lv}>${inline(hm[2] || "")}</h${lv}>`);
        i++;
        continue;
      }
      if (RULE.test(line)) { flush(); out.push("<hr>"); i++; continue; }
      if (QUOTE.test(line)) {
        flush();
        const inner = [];
        for (; i < lines.length; i++) {
          const q = lines[i].match(QUOTE);
          if (q) inner.push(q[1]);
          else if (!blank(lines[i]) && inner.length && !blank(inner[inner.length - 1]) && !startsBlock(lines[i])) inner.push(lines[i]);
          else break;
        }
        out.push(`<blockquote>${blocks(inner, false)}</blockquote>`);
        continue;
      }
      if (isTableStart(lines, i)) { flush(); i = table(lines, i, out); continue; }
      const it = parseItem(line);
      if (it && !(para.length && it.text === "")) {
        flush();
        i = list(lines, i, out, it);
        continue;
      }
      para.push(line);
      i++;
    }
    flush();
    return out.join(tight ? "" : "\n");
  }

  function render(md) {
    return blocks(String(md || "").replace(/\r\n?/g, "\n").split("\n"), false);
  }

  const api = { render, inline, escapeHtml };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.CopilotMarkdown = api;
})(typeof window !== "undefined" ? window : null);
