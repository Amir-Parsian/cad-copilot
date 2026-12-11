"""The chat's Markdown renderers: the FreeCAD panel's (gui/render.py, Qt rich text) and the web page's
(web/static/markdown.js, whose own tests in tests/js run here when Node is installed)."""

import os
import re
import shutil
import subprocess

import pytest

from cad_copilot.gui.render import inline, markdown_to_html

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def render(md):
    # blocks are separated by newlines; drop those (not the ones inside code blocks)
    html = markdown_to_html(md, "#eee").replace(">\n<", "><")
    return re.sub(r'<pre style="[^"]*">', "<pre>", re.sub(r'<code style="[^"]*">', "<code>", html))


def test_web_renderer_tests_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    proc = subprocess.run([node, "--test", os.path.join(ROOT, "tests", "js", "markdown.test.js")],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=120)
    assert proc.returncode == 0, proc.stdout[-4000:]


def test_ordered_lists_keep_their_numbers():
    assert render("1. one\n2. two") == "<ol><li>one</li><li>two</li></ol>"
    assert render("3. three\n4. four") == '<ol start="3"><li>three</li><li>four</li></ol>'
    assert render("1) one\n2) two") == "<ol><li>one</li><li>two</li></ol>"
    assert render("1. a\n1. b") == "<ol><li>a</li><li>b</li></ol>"


def test_blank_lines_between_items_keep_one_list():
    assert render("1. a\n\n2. b\n\n3. c") == "<ol><li><p>a</p></li><li><p>b</p></li><li><p>c</p></li></ol>"


def test_interrupted_lists_continue_with_their_number():
    assert render("Steps:\n1. Open it:\n```\nopen()\n```\n2. Close it.") == (
        '<p>Steps:</p><ol><li>Open it:</li></ol><pre>open()</pre><ol start="2"><li>Close it.</li></ol>')
    assert render("1. a\n2. b\n\nSome text.\n\n3. c") == (
        '<ol><li>a</li><li>b</li></ol><p>Some text.</p><ol start="3"><li>c</li></ol>')


def test_blocks_and_lists_inside_items():
    assert render("1. Do this:\n\n   ```python\n   x = 1\n\n   y = 2\n   ```\n\n   Then check.\n2. Done") == (
        "<ol><li><p>Do this:</p><pre>x = 1\n\ny = 2</pre><p>Then check.</p></li><li><p>Done</p></li></ol>")
    assert render("- a\n  - b\n    - c\n- d") == "<ul><li>a<ul><li>b<ul><li>c</li></ul></li></ul></li><li>d</li></ul>"
    for pad in ("  ", "   ", "    "):
        assert render("1. a\n%s- x\n%s- y\n2. b" % (pad, pad)) == (
            "<ol><li>a<ul><li>x</li><li>y</li></ul></li><li>b</li></ol>")
    assert render("1. a\nlazy\n2. b") == "<ol><li>a<br>lazy</li><li>b</li></ol>"
    assert render("- a\n- b\n1. c") == "<ul><li>a</li><li>b</li></ul><ol><li>c</li></ol>"


def test_headings_rules_quotes_tables():
    assert render("# One\n## Two\n#hashtag") == "<h3>One</h3><h4>Two</h4><p>#hashtag</p>"
    assert render("Title\n=====") == "<h3>Title</h3>"
    assert render("a\n\n---\n\nb") == "<p>a</p><hr><p>b</p>"
    assert render("> quoted\n> - item") == "<blockquote><p>quoted</p><ul><li>item</li></ul></blockquote>"
    assert render("| a | b |\n|:--|--:|\n| `x|y` | 2 |\n| e |") == (
        '<table border="1" cellspacing="0" cellpadding="3"><tr><th align="left">a</th><th align="right">b</th></tr>'
        '<tr><td align="left"><code>x|y</code></td><td align="right">2</td></tr>'
        '<tr><td align="left">e</td><td align="right"></td></tr></table>')


def test_inline():
    p = lambda s: re.sub(r'<code style="[^"]*">', "<code>", inline(s, "#eee"))  # noqa: E731
    assert p("**bold** and *it* and ***both*** and ~~gone~~") == (
        "<b>bold</b> and <i>it</i> and <b><i>both</i></b> and <s>gone</s>")
    assert p("`a*b*c`, snake_case_name and 2 * 3 * 4") == "<code>a*b*c</code>, snake_case_name and 2 * 3 * 4"
    assert p("\\*not italic\\*") == "*not italic*"
    assert p("[docs](https://freecad.org/wiki) and [x](javascript:alert(1))") == (
        '<a href="https://freecad.org/wiki">docs</a> and [x](javascript:alert(1))')
    assert p("see https://a.b/c_(d).") == 'see <a href="https://a.b/c_(d)">https://a.b/c_(d)</a>.'
    assert p("<b>&") == "&lt;b&gt;&amp;"
