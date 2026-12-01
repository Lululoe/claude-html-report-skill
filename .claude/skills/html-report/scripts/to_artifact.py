#!/usr/bin/env python3
"""Convert a report built from templates/base.html into a claude.ai Artifact page.

Usage:
    to_artifact.py <report.html> [<out.html>]

Writes <report>.artifact.html next to the input unless <out.html> is given.

An Artifact page has no doctype/html/head/body. Its CSP only allows CDN URLs
with pinned versions, and the sandbox may block localStorage, the clipboard
and window.print(). This script:
  - keeps the <head> content (title, meta, styles, scripts) minus charset/viewport
  - pins Tailwind 3.4.17 (no SRI: its CDN sends no CORS headers), Chart.js 4.4.1
    and highlight.js 11.9.0, and adds SRI to the jsDelivr files it knows
  - drops the Mermaid loader; the Artifact viewer renders <pre class="mermaid">
    itself
  - injects shims that make localStorage and the clipboard fail soft, and a
    theme init that follows the viewer's data-theme / prefers-color-scheme;
    if the page defines window.buildCharts it is re-run on theme changes
  - removes the print button
  - moves the <body> classes onto a wrapper <div>
It prints warnings for anything it can't fix (relative links to other
reports, leftover window.print, unpinned CDN URLs).
"""
import pathlib
import re
import sys

TAILWIND = '<script src="https://cdn.tailwindcss.com/3.4.17"></script>'
CHARTJS = ('<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js" '
           'integrity="sha384-9nhczxUqK87bcKHh20fSQcTGD4qq5GhayNYSYWqwBkINBhOfQLg/P5HG5lF1urn4" '
           'crossorigin="anonymous"></script>')

# SRI for the pinned jsDelivr files the template uses (jsDelivr sends CORS headers).
SRI = {
    'https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/highlight.min.js':
        'sha384-F/bZzf7p3Joyp5psL90p/p89AZJsndkSoGwRpXcZhleCWhd8SnRuoYo4d0yirjJp',
    'https://cdn.jsdelivr.net/gh/highlightjs/cdn-release@11.9.0/build/styles/github-dark.min.css':
        'sha384-wH75j6z1lH97ZOpMOInqhgKzFkAInZPPSPlZpYKYTOqsaizPvhQZmAtLcPKXpLyH',
    'https://cdn.jsdelivr.net/npm/katex@0.16.10/dist/katex.min.css':
        'sha384-wcIxkf4k558AjM3Yz3BBFQUbk/zgIYC2R0QpeeYb+TwlBVMrlgLqwRjRtGZiK7ww',
    'https://cdn.jsdelivr.net/npm/katex@0.16.10/dist/katex.min.js':
        'sha384-hIoBPJpTUs74ddyc4bFZSM1TVlQDA60VBbJS0oA934VSz82sBx1X7kSx2ATBDIyd',
    'https://cdn.jsdelivr.net/npm/katex@0.16.10/dist/contrib/auto-render.min.js':
        'sha384-43gviWU0YVjaDtb/GhzOouOXtZMP/7XUzwPTstBeZFe/+rCMvRwr4yROQP43s0Xk',
}


def add_sri(html):
    def fix(m):
        tag, url = m.group(0), m.group(2)
        if url in SRI and 'integrity=' not in tag:
            tag = tag.replace(m.group(1), f'{m.group(1)} integrity="{SRI[url]}" crossorigin="anonymous"', 1)
        return tag
    return re.sub(r'<(?:script|link)\b[^>]*?((?:src|href)="([^"]+)")[^>]*>', fix, html)


SHIMS = """<script>
  /* artifact sandbox shims: storage and clipboard fail soft */
  (function () {
    try { window.localStorage.getItem('__probe'); } catch (e) {
      var mem = {};
      var store = {
        getItem: function (k) { return Object.prototype.hasOwnProperty.call(mem, k) ? mem[k] : null; },
        setItem: function (k, v) { mem[k] = String(v); },
        removeItem: function (k) { delete mem[k]; },
        clear: function () { mem = {}; },
        key: function (i) { return Object.keys(mem)[i] || null; },
        get length() { return Object.keys(mem).length; }
      };
      try { Object.defineProperty(window, 'localStorage', { value: store, configurable: true }); } catch (e2) {}
    }
    function fallbackCopy(text) {
      var ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); } catch (e) {}
      ta.remove();
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      var orig = navigator.clipboard.writeText.bind(navigator.clipboard);
      try { navigator.clipboard.writeText = function (t) { return orig(t).catch(function () { fallbackCopy(t); }); }; } catch (e) {}
    }
  })();
</script>"""

THEME_INIT = """<script>
  /* theme: saved choice > viewer data-theme > OS preference */
  (function () {
    var r = document.documentElement, saved = null;
    try { saved = localStorage.getItem('theme'); } catch (e) {}
    function apply() {
      var t = r.getAttribute('data-theme');
      var dark = saved ? saved === 'dark' : (t ? t === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches);
      r.classList.toggle('dark', dark);
      if (window.buildCharts) window.buildCharts();
    }
    apply();
    new MutationObserver(function () { saved = null; apply(); }).observe(r, { attributes: true, attributeFilter: ['data-theme'] });
    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () { if (!saved && !r.getAttribute('data-theme')) apply(); });
  })();
</script>"""

PAGE_BG = """<style>
  :root { --page-bg: #ffffff; }
  html.dark { --page-bg: #09090b; color-scheme: dark; }
  body { background: var(--page-bg); }
</style>"""


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = pathlib.Path(sys.argv[1])
    dst = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix('.artifact.html')
    s = src.read_text()
    warn = []

    try:
        head = s[s.index('<head>') + 6:s.index('</head>')]
    except ValueError:
        sys.exit(f"{src}: no <head>…</head>")
    m = re.search(r'<body([^>]*)>', s)
    if not m:
        sys.exit(f"{src}: no <body>")
    body = s[m.end():s.rindex('</body>')]
    cls = re.search(r'class="([^"]*)"', m.group(1))
    body_cls = (cls.group(1) if cls else '') + ' min-h-screen'

    # --- head ---
    head = re.sub(r'\s*<meta charset=[^>]*>', '', head)
    head = re.sub(r'\s*<meta name="viewport"[^>]*>', '', head)
    head = re.sub(r'<script src="https://cdn\.tailwindcss\.com[^"]*"[^>]*></script>', TAILWIND, head)
    head = re.sub(r'<script src="https://cdn\.jsdelivr\.net/npm/chart\.js[^"]*"[^>]*></script>', CHARTJS, head)
    head = head.replace('highlightjs/cdn-release@11/', 'highlightjs/cdn-release@11.9.0/')
    head = re.sub(r'\s*<script type="module">(?:(?!</script>).)*mermaid(?:(?!</script>).)*</script>', '', head, flags=re.S)
    # old theme bootstrap: if (localStorage.theme === 'dark' || ...) { ...add('dark'); }
    head = re.sub(r"\s*if \(localStorage\.theme === 'dark'.*?\n\s*\}", '', head, flags=re.S)
    head = add_sri(head)
    head = SHIMS + '\n' + head.strip() + '\n' + THEME_INIT + '\n' + PAGE_BG

    # --- body ---
    body = re.sub(r'\s*<button[^>]*onclick="window\.print\(\)"[^>]*>.*?</button>', '', body, flags=re.S)
    body = re.sub(r"localStorage\.theme = ([^;]+);",
                  r"try { localStorage.setItem('theme', \1); } catch (e) {}", body)

    out = head + f'\n<div class="{body_cls.strip()}">\n' + body.strip() + '\n</div>\n'

    if 'window.print' in out:
        warn.append('window.print is still referenced; it does nothing inside an Artifact')
    if 'localStorage.theme' in out:
        warn.append('localStorage.theme is still referenced; use localStorage.getItem/setItem')
    for href in sorted(set(re.findall(r'href="([^"#:]+\.html)"', out))):
        warn.append(f'relative link {href!r} will break; point it at that report\'s Artifact URL')
    for url in sorted(set(re.findall(r'(?:src|href)="(https://[^"]+)"', out))):
        if 'cdn' in url and not re.search(r'@\d|/\d+\.\d+', url):
            warn.append(f'unpinned CDN URL {url}; the Artifact CSP needs an exact version')

    dst.write_text(out)
    print(f"ok {dst} ({len(out)} bytes)")
    for w in warn:
        print('WARN:', w)


if __name__ == '__main__':
    main()
