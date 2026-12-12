// Unit tests of the chat's Markdown renderer (cad_copilot/web/static/markdown.js).
// Run: node --test tests/js/markdown.test.js   (tests/test_markdown.py runs it too when Node is installed)
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const md = require(path.join(__dirname, "..", "..", "cad_copilot", "web", "static", "markdown.js"));

// blocks are separated by newlines; drop those (not the ones inside code blocks)
const render = (s) => md.render(s).replace(/>\n</g, "><");

test("ordered lists keep their numbers", () => {
  assert.equal(render("1. one\n2. two"), "<ol><li>one</li><li>two</li></ol>");
  assert.equal(render("3. three\n4. four"), '<ol start="3"><li>three</li><li>four</li></ol>');
  assert.equal(render("1) one\n2) two"), "<ol><li>one</li><li>two</li></ol>");
  assert.equal(render("0. zero"), '<ol start="0"><li>zero</li></ol>');
  // numbers as written do not matter after the first
  assert.equal(render("1. a\n1. b\n1. c"), "<ol><li>a</li><li>b</li><li>c</li></ol>");
});

test("blank lines between items keep one list", () => {
  assert.equal(render("1. a\n\n2. b\n\n3. c"), "<ol><li><p>a</p></li><li><p>b</p></li><li><p>c</p></li></ol>");
  assert.equal(render("- a\n\n- b"), "<ul><li><p>a</p></li><li><p>b</p></li></ul>");
});

test("a list interrupted by a code block continues with its number", () => {
  const html = render("Steps:\n1. Open it:\n```\nopen()\n```\n2. Close it.");
  assert.equal(html, '<p>Steps:</p><ol><li>Open it:</li></ol><pre><code>open()</code></pre><ol start="2"><li>Close it.</li></ol>');
});

test("a list interrupted by a paragraph continues with its number", () => {
  assert.equal(render("1. a\n2. b\n\nSome text.\n\n3. c"),
    '<ol><li>a</li><li>b</li></ol><p>Some text.</p><ol start="3"><li>c</li></ol>');
});

test("code blocks and paragraphs inside items", () => {
  const html = render("1. Do this:\n\n   ```python\n   x = 1\n\n   y = 2\n   ```\n\n   Then check.\n2. Done");
  assert.equal(html, '<ol><li><p>Do this:</p><pre><code class="language-python">x = 1\n\ny = 2</code></pre>'
    + "<p>Then check.</p></li><li><p>Done</p></li></ol>");
  // a code block indented less than the item's text still belongs to it
  assert.equal(render("1. Run:\n  ```\n  go\n  ```\n2. Wait"),
    "<ol><li>Run:<pre><code>go</code></pre></li><li>Wait</li></ol>");
});

test("nested lists", () => {
  assert.equal(render("- a\n  - b\n    - c\n- d"), "<ul><li>a<ul><li>b<ul><li>c</li></ul></li></ul></li><li>d</li></ul>");
  assert.equal(render("1. a\n   1. a1\n   2. a2\n2. b"), "<ol><li>a<ol><li>a1</li><li>a2</li></ol></li><li>b</li></ol>");
  // bullets under numbered items, indented by two, three or four spaces
  for (const pad of ["  ", "   ", "    "]) {
    assert.equal(render(`1. a\n${pad}- x\n${pad}- y\n2. b`), "<ol><li>a<ul><li>x</li><li>y</li></ul></li><li>b</li></ol>");
  }
  assert.equal(render("3. a\n   - x\n4. b"), '<ol start="3"><li>a<ul><li>x</li></ul></li><li>b</li></ol>');
});

test("lists next to other blocks", () => {
  assert.equal(render("- a\n- b\n1. c"), "<ul><li>a</li><li>b</li></ul><ol><li>c</li></ol>");
  assert.equal(render("Intro\n- a"), "<p>Intro</p><ul><li>a</li></ul>");
  assert.equal(render("1. a\nlazy\n2. b"), "<ol><li>a<br>lazy</li><li>b</li></ol>");
  assert.equal(render("1. a\n# Title"), "<ol><li>a</li></ol><h3>Title</h3>");
  assert.equal(render("* a\n* b"), "<ul><li>a</li><li>b</li></ul>");
  // a number without "." or ")" after it is text
  assert.equal(render("2 + 2 = 4"), "<p>2 + 2 = 4</p>");
});

test("headings, rules and quotes", () => {
  assert.equal(render("# One\n## Two\n### Three\n#### Four"), "<h3>One</h3><h4>Two</h4><h5>Three</h5><h6>Four</h6>");
  assert.equal(render("## Closed ##"), "<h4>Closed</h4>");
  assert.equal(render("#hashtag"), "<p>#hashtag</p>");
  assert.equal(render("Title\n====="), "<h3>Title</h3>");
  assert.equal(render("a\n\n---\n\nb"), "<p>a</p><hr><p>b</p>");
  assert.equal(render("> quoted\n> - item"), "<blockquote><p>quoted</p><ul><li>item</li></ul></blockquote>");
});

test("paragraphs keep line breaks", () => {
  assert.equal(render("one\ntwo\n\nthree"), "<p>one<br>two</p><p>three</p>");
});

test("fenced code", () => {
  assert.equal(render("```js\nif (a < b) { x = '<b>' }\n```"),
    '<pre><code class="language-js">if (a &lt; b) { x = &#39;&lt;b&gt;&#39; }</code></pre>');
  assert.equal(render("~~~\n**not bold**\n~~~"), "<pre><code>**not bold**</code></pre>");
  assert.equal(render("````\n```\ninner\n```\n````"), "<pre><code>```\ninner\n```</code></pre>");
  assert.equal(render("```\nunclosed"), "<pre><code>unclosed</code></pre>");
});

test("tables", () => {
  assert.equal(render("| a | b |\n|---|---|\n| 1 | 2 |"),
    "<table><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>");
  assert.equal(render("a | b\n:-- | --:\n1 | 2"),
    '<table><thead><tr><th class="al-left">a</th><th class="al-right">b</th></tr></thead>'
    + '<tbody><tr><td class="al-left">1</td><td class="al-right">2</td></tr></tbody></table>');
  // pipes in code and escaped pipes stay in their cell; short rows are filled
  assert.equal(render("| x | y |\n|:-:|---|\n| `a|b` | c \\| d |\n| e |"),
    '<table><thead><tr><th class="al-center">x</th><th>y</th></tr></thead><tbody>'
    + '<tr><td class="al-center"><code>a|b</code></td><td>c | d</td></tr>'
    + '<tr><td class="al-center">e</td><td></td></tr></tbody></table>');
  assert.equal(render("| **Mass** | 12 g |\n|---|---|"), "<table><thead><tr><th><b>Mass</b></th><th>12 g</th></tr></thead></table>");
});

test("inline formatting", () => {
  const p = (s) => md.inline(s);
  assert.equal(p("**bold** and *it* and ***both***"), "<b>bold</b> and <i>it</i> and <b><i>both</i></b>");
  assert.equal(p("__bold__ and _it_ and ~~gone~~"), "<b>bold</b> and <i>it</i> and <del>gone</del>");
  assert.equal(p("`a*b*c` and `x_y_z`"), "<code>a*b*c</code> and <code>x_y_z</code>");
  assert.equal(p("``code with ` tick``"), "<code>code with ` tick</code>");
  assert.equal(p("snake_case_name and file_name.step"), "snake_case_name and file_name.step");
  assert.equal(p("2 * 3 * 4 and a*b"), "2 * 3 * 4 and a*b");
  assert.equal(p("\\*not italic\\*"), "*not italic*");
  assert.equal(p("**Fillet:** `R2`"), "<b>Fillet:</b> <code>R2</code>");
});

test("links", () => {
  const a = (href, text) => `<a href="${href}" target="_blank" rel="noopener noreferrer">${text}</a>`;
  assert.equal(md.inline("[docs](https://freecad.org/wiki)"), a("https://freecad.org/wiki", "docs"));
  assert.equal(md.inline("[**bold** `x`](https://a.b/c_d)"), a("https://a.b/c_d", "<b>bold</b> <code>x</code>"));
  assert.equal(md.inline("see https://a.b/c_(d)."), `see ${a("https://a.b/c_(d)", "https://a.b/c_(d)")}.`);
  assert.equal(md.inline("(https://a.b/c)"), `(${a("https://a.b/c", "https://a.b/c")})`);
  assert.equal(md.inline("<https://a.b?x=1&y=2>"), a("https://a.b?x=1&amp;y=2", "https://a.b?x=1&amp;y=2"));
  assert.equal(md.inline("[x](https://a.b/q?a=1&b=2)"), a("https://a.b/q?a=1&amp;b=2", "x"));
});

test("no HTML gets through", () => {
  assert.equal(render("<img src=x onerror=alert(1)>"), "<p>&lt;img src=x onerror=alert(1)&gt;</p>");
  assert.equal(md.inline("[x](javascript:alert(1))"), "[x](javascript:alert(1))");
  // quotes in an address stay inside the attribute
  assert.ok(md.inline('[x](https://a.b/"onmouseover="alert(1))').startsWith('<a href="https://a.b/&quot;onmouseover=&quot;'));
  assert.equal(md.inline("a \u0000 b"), "a  b");
  assert.equal(render("```\"><script>\n```"), '<pre><code class="language-script"></code></pre>');
});

test("empty and odd input", () => {
  assert.equal(render(""), "");
  assert.equal(render("\n\n"), "");
  assert.equal(render("-"), "<ul><li></li></ul>");
  assert.equal(render("1."), "<ol><li></li></ol>");
  assert.equal(render("a\r\nb"), "<p>a<br>b</p>");
});
