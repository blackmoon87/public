"""Unit tests for ui_check.py (stdlib unittest, zero network)."""
import os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ui_check


GOOD_CSS = """
:root { --bg: #fff; --fg: #111; --muted: #555; --accent: #1d4ed8; --border: #cbd5e1; --surface: #f8fafc; }
@media (prefers-color-scheme: dark) { :root { --bg: #111; --fg: #eee; --surface: #1e293b; --border: #334155; } }
body { margin: 0; background: var(--bg); color: var(--fg); font-family: system-ui, sans-serif; line-height: 1.5; }
.wrap { padding: 16px; color: var(--fg); background: var(--surface); border: 1px solid var(--border); border-radius: 8px; }
.table-wrap { overflow-x: auto; max-width: 100%; }
button, input, select, textarea { font: inherit; min-height: 44px; padding: 8px 12px; border: 1px solid var(--border); }
label { display: block; margin-top: 12px; color: var(--muted); }
"""

GOOD_HTML = f"""<!doctype html>
<html lang="en" dir="ltr">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>App</title><style>{GOOD_CSS}</style></head>
<body>
<form action="/save" method="post">
  <label for="n">Name</label><input id="n" name="n" type="text">
  <label for="r">Role</label><select id="r" name="r"><option value="a">A</option></select>
  <label for="d">Notes</label><textarea id="d" name="d"></textarea>
  <img src="/logo.png" alt="Logo">
  <button type="submit">Save</button>
</form>
</body></html>"""


class UiCheckTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _audit(self, html, headers=None, url="http://127.0.0.1:9999/", strict=False):
        issues, stats = ui_check.audit_html(html, headers or {}, url, strict_headers=strict)
        return issues, stats

    def test_clean_page_passes_with_strict_headers(self):
        hdrs = {
            "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
        }
        issues, _ = self._audit(GOOD_HTML, hdrs, strict=True)
        self.assertEqual(issues, [])

    def test_css_comments_do_not_fake_tokens_or_overflow_handling(self):
        fake_css = "/* --fake-token overflow-x: auto */\nbody { color: #000; }\n" + ("p { margin: 1px; }\n" * 40)
        html = GOOD_HTML.replace(GOOD_CSS, fake_css)
        issues, _ = self._audit(html)
        joined = "\n".join(issues)
        self.assertIn("custom properties", joined)
        self.assertIn("overflow-x", joined)

    def test_body_overflow_x_hidden_is_flagged(self):
        css = GOOD_CSS + "\nbody { overflow-x: hidden; }\n"
        issues, _ = self._audit(GOOD_HTML.replace(GOOD_CSS, css))
        self.assertTrue(any("body" in i and "overflow-x" in i for i in issues), issues)

    def test_select_textarea_img_alt_button_and_duplicate_id_checked(self):
        bad = GOOD_HTML.replace('<label for="r">Role</label>', '')
        bad = bad.replace('<label for="d">Notes</label>', '')
        bad = bad.replace('alt="Logo"', '')
        bad = bad.replace('<button type="submit">Save</button>', '<button type="submit"></button>')
        bad = bad.replace('id="n"', 'id="dup"').replace('id="r"', 'id="dup"')
        bad = bad.replace('<title>App</title>', '')
        issues, _ = self._audit(bad)
        joined = "\n".join(issues)
        for needle in ("unlabeled", "alt", "button", "duplicate id", "title"):
            self.assertIn(needle, joined.lower(), issues)

    def test_script_body_does_not_trigger_fake_unquoted_attr(self):
        html = GOOD_HTML.replace("</body>", '<script>const s = "href=example";</script></body>')
        issues, _ = self._audit(html)
        self.assertEqual(issues, [])

    def test_external_cdn_stylesheet_flagged_on_local_target(self):
        html = GOOD_HTML.replace("</head>", '<link rel="stylesheet" href="https://cdn.example.com/app.css"></head>')
        issues, _ = self._audit(html, url="http://127.0.0.1:8000/")
        self.assertTrue(any("external stylesheet" in i.lower() for i in issues), issues)

    def test_strict_headers_catches_inline_script_and_weak_csp_and_local_file(self):
        hdrs = {
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }
        html = GOOD_HTML.replace("</body>", "<script>alert(1)</script></body>")
        issues, _ = self._audit(html, hdrs, strict=True)
        joined = "\n".join(issues).lower()
        self.assertIn("inline <script>", joined)
        self.assertIn("object-src", joined)
        self.assertIn("base-uri", joined)
        self.assertIn("frame-ancestors", joined)

        local = os.path.join(self.d, "page.html")
        with open(local, "w", encoding="utf-8") as fh:
            fh.write(GOOD_HTML)
        issues2, _ = self._audit(GOOD_HTML, {}, url=local, strict=True)
        self.assertTrue(any("headers" in i.lower() for i in issues2), issues2)

    def test_bad_html_contrast_font_width_aria_label_theme_onclick_and_leaks(self):
        pad = "".join(f".u{i}{{color:#111}}" for i in range(60))
        bad = f"""<!doctype html><html lang="en" dir="ltr"><head>
<meta name="viewport" content="width=1600"><title>x</title>
<style>:root{{--a:#111}} .data-theme{{}} .x{{overflow-x:auto}}
body{{background:#fff;color:#fefefe;width:3000px;font-size:6px}} {pad}</style></head>
<body><div onclick="pay()" style="width:8px;height:8px">Pay</div>
<table><tr><td>id=8812</td><td>Traceback (most recent call last): sqlite3.IntegrityError</td></tr></table>
<input placeholder="amount" aria-label=" ."><label></label><input id="q"><label for="q"></label></body></html>"""
        issues, _ = self._audit(bad)
        joined = "\n".join(issues).lower()
        for needle in (
            "fixed numeric width", "data-theme=", "low static contrast",
            "tiny font-size", "body width", "empty <label>", "meaningless aria-label",
            "unlabeled input", "clickable non-semantic", "tiny interactive target",
            "raw exception", "raw internal identifier",
        ):
            self.assertIn(needle, joined, issues)

    def test_arabic_aria_label_and_semantic_button_pass(self):
        html = GOOD_HTML.replace('<button type="submit">Save</button>', '<button type="submit" aria-label="حفظ البيانات">حفظ</button>')
        issues, _ = self._audit(html)
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
