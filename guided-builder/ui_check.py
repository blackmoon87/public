#!/usr/bin/env python3
"""Guided Builder UI Gate — fast stdlib HTML/CSS/a11y/header audit.

Usage:
  python3 ui_check.py <url-or-html-file> [--cookie "session=..."] [--strict-headers]
"""
import argparse, os, re, sys, urllib.parse, urllib.request
from html.parser import HTMLParser

class _AuditParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.html_lang = ""
        self.html_dir = ""
        self.has_viewport = False
        self.viewport_content = ""
        self.styles = []
        self.stylesheets = []
        self.in_style = False
        self.in_script = False
        self.in_pre = 0
        self.visible_text = []
        self.label_stack = []
        self.label_fors = set()
        self.empty_labels = 0
        self.unlabeled_inputs = []
        self.js_links = []
        self.raw_style_tags = 0
        self.inline_scripts = 0
        self.has_title = False
        self.title_buf = []
        self.in_title = False
        self.seen_ids = set()
        self.dup_ids = []
        self.imgs_no_alt = []
        self.in_button = False
        self.button_named = False
        self.unnamed_buttons = 0
        self.bad_aria_labels = []
        self.clickable_non_semantic = 0
        self.tiny_targets = []

    @staticmethod
    def _meaningful_label(text):
        return len(re.findall(r"[^\W_]", text or "")) >= 2

    @staticmethod
    def _parse_style_dim(style_text, prop):
        m = re.search(rf"(?:^|;)\s*{prop}\s*:\s*(\d+(?:\.\d+)?)px\b", style_text, re.I)
        return float(m.group(1)) if m else None

    def handle_starttag(self, tag, attrs):
        d = {k.lower(): (v if v is not None else "") for k, v in attrs}
        elem_id = d.get("id", "").strip()
        if elem_id:
            if elem_id in self.seen_ids and elem_id not in self.dup_ids:
                self.dup_ids.append(elem_id)
            self.seen_ids.add(elem_id)
        aria_lbl = d.get("aria-label", "")
        if "aria-label" in d and not self._meaningful_label(aria_lbl):
            self.bad_aria_labels.append(aria_lbl or "(empty)")
        style_attr = d.get("style", "")
        if style_attr:
            self.raw_style_tags += 1
        if tag in ("div", "span") and "onclick" in d:
            role = d.get("role", "").lower()
            if role not in ("button", "link", "menuitem", "tab") or "tabindex" not in d:
                self.clickable_non_semantic += 1
        if style_attr and (tag in ("button", "a", "input", "select") or "onclick" in d):
            for prop in ("width", "height"):
                val = self._parse_style_dim(style_attr, prop)
                if val is not None and 0 < val < 24:
                    self.tiny_targets.append(f"<{tag} {prop}:{val:g}px>")
        if tag == "html":
            self.html_lang = d.get("lang", "")
            self.html_dir = d.get("dir", "")
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and d.get("name", "").lower() == "viewport":
            self.has_viewport = True
            self.viewport_content = d.get("content", "")
        elif tag == "style":
            self.in_style = True
        elif tag == "script":
            self.in_script = True
            if not d.get("src", "").strip():
                self.inline_scripts += 1
        elif tag in ("pre", "code"):
            self.in_pre += 1
        elif tag == "link" and "stylesheet" in d.get("rel", "").lower():
            if d.get("href"):
                self.stylesheets.append(d["href"])
        elif tag == "label":
            self.label_stack.append({"for": d.get("for", "").strip(), "named": self._meaningful_label(aria_lbl)})
        elif tag in ("input", "select", "textarea"):
            itype = d.get("type", "text").lower() if tag == "input" else tag
            if not (tag == "input" and itype in ("hidden", "submit", "button", "reset")):
                has_aria = self._meaningful_label(aria_lbl) or bool(d.get("aria-labelledby", "").strip())
                self.unlabeled_inputs.append({
                    "name": d.get("name", ""), "id": elem_id, "type": itype,
                    "wrapped": bool(self.label_stack), "has_aria": has_aria,
                    "label_ref": self.label_stack[-1] if self.label_stack else None,
                })
        elif tag == "img":
            if "alt" not in d:
                self.imgs_no_alt.append(d.get("src", "img"))
            elif self.in_button and d.get("alt", "").strip():
                self.button_named = True
        elif tag == "button":
            self.in_button = True
            self.button_named = self._meaningful_label(aria_lbl) or bool(d.get("aria-labelledby", "").strip())
        elif self.in_button and self._meaningful_label(aria_lbl):
            self.button_named = True
        if tag in ("a", "form"):
            for k in ("href", "action"):
                val = d.get(k, "").strip().lower()
                if val.startswith("javascript:"):
                    self.js_links.append(f"<{tag} {k}=\"{d.get(k, '')}\">")

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        elif tag == "script":
            self.in_script = False
        elif tag in ("pre", "code") and self.in_pre > 0:
            self.in_pre -= 1
        elif tag == "title":
            self.in_title = False
            if "".join(self.title_buf).strip():
                self.has_title = True
        elif tag == "label" and self.label_stack:
            info = self.label_stack.pop()
            if info["named"] and info["for"]:
                self.label_fors.add(info["for"])
            elif not info["named"]:
                self.empty_labels += 1
        elif tag == "button" and self.in_button:
            if not self.button_named:
                self.unnamed_buttons += 1
            self.in_button = False

    def handle_data(self, data):
        if self.in_style:
            self.styles.append(data)
        elif self.in_title:
            self.title_buf.append(data)
        elif not self.in_script and not self.in_pre:
            self.visible_text.append(data)
        if self.label_stack and self._meaningful_label(data):
            self.label_stack[-1]["named"] = True
        if self.in_button and data.strip():
            self.button_named = True

def fetch(target, cookie=""):
    if target.startswith(("http://", "https://")):
        headers = {"Cookie": cookie} if cookie else {}
        req = urllib.request.Request(target, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.read().decode("utf-8", errors="replace"), dict(resp.headers.items()), target
    text = open(target, encoding="utf-8").read()
    return text, {}, target

def fetch_css(href, base_url, cookie=""):
    if href.startswith(("http://", "https://")):
        css, _, _ = fetch(href, cookie)
        return css
    if base_url.startswith(("http://", "https://")):
        full = urllib.parse.urljoin(base_url, href)
        css, _, _ = fetch(full, cookie)
        return css
    local = os.path.join(os.path.dirname(os.path.abspath(base_url)), href.lstrip("/"))
    return open(local, encoding="utf-8").read() if os.path.exists(local) else ""

def _strip_markup_bodies(source_html):
    s = re.sub(r"<!--.*?-->", "", source_html, flags=re.S)
    return re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", s, flags=re.I | re.S)

def _find_unquoted_attrs(source_html):
    found = []
    for tag in re.findall(r"<[a-zA-Z][^>]*>", _strip_markup_bodies(source_html)):
        found.extend(re.findall(r"""\s(?:value|name|href|action|src)=([^\s"'`=<>]+)""", tag, re.I))
    return found

def _is_local_target(base_url):
    return not base_url.startswith(("http://", "https://")) or base_url.startswith(("http://127.0.0.1", "http://localhost"))

def _parse_rgb(val):
    v = (val or "").strip().lower()
    if "var(" in v:
        return None
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return tuple(int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", v)
    if m:
        return tuple(min(255, int(m.group(i))) / 255.0 for i in (1, 2, 3))
    return None


def _contrast_ratio(c1, c2):
    def _lum(rgb):
        ch = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    l1, l2 = sorted((_lum(c1), _lum(c2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _check_static_css(clean_css, issues):
    for sel, body in re.findall(r"([^{}]+)\{([^{}]+)\}", clean_css):
        s_clean = sel.strip()
        if s_clean.startswith("@"):
            continue
        cm = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", body, re.I)
        bm = re.search(r"(?:^|;)\s*background(?:-color)?\s*:\s*([^;]+)", body, re.I)
        if cm and bm:
            fg, bg = _parse_rgb(cm.group(1)), _parse_rgb(bm.group(1))
            if fg and bg:
                ratio = _contrast_ratio(fg, bg)
                if ratio < 4.5:
                    issues.append(f"low static contrast ({ratio:.2f}:1 < 4.5:1) in '{s_clean[:40]}'")
        fm = re.search(r"(?:^|;)\s*font-size\s*:\s*(\d+(?:\.\d+)?)px\b", body, re.I)
        if fm and float(fm.group(1)) < 10:
            issues.append(f"tiny font-size ({fm.group(1)}px < 10px) in '{s_clean[:40]}'")
        if re.fullmatch(r"body", s_clean, re.I):
            wm = re.search(r"(?:^|;)\s*width\s*:\s*(\d+(?:\.\d+)?)px\b", body, re.I)
            if wm and float(wm.group(1)) > 1440:
                issues.append(f"fixed oversized body width ({wm.group(1)}px > 1440px)")


def audit_html(source_html, headers, base_url, cookie="", strict_headers=False):
    p = _AuditParser()
    p.feed(source_html)
    unquoted = _find_unquoted_attrs(source_html)
    truly_unlabeled = []
    for inp in p.unlabeled_inputs:
        wrapped_ok = bool(inp["label_ref"] and inp["label_ref"]["named"])
        for_ok = bool(inp["id"] and inp["id"] in p.label_fors)
        if not (inp["has_aria"] or wrapped_ok or for_ok):
            truly_unlabeled.append(inp["name"] or inp["id"] or inp["type"] or "control")

    css_text = "\n".join(p.styles)
    external_css = []
    is_local = _is_local_target(base_url)
    for href in p.stylesheets:
        if href.startswith(("http://", "https://")) and is_local:
            external_css.append(href)
            continue
        css_text += "\n" + fetch_css(href, base_url, cookie)
    clean_css = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)

    issues = []
    if not p.has_viewport:
        issues.append("missing <meta name=\"viewport\">")
    elif re.search(r"\bwidth\s*=\s*\d+", p.viewport_content, re.I) and "device-width" not in p.viewport_content.lower():
        issues.append(f"viewport uses fixed numeric width ({p.viewport_content!r}); use width=device-width")
    elif re.search(r"user-scalable\s*=\s*no|maximum-scale\s*=\s*1(?:\.0+)?\b", p.viewport_content, re.I):
        issues.append(f"viewport disables zoom ({p.viewport_content!r})")
    if not p.html_lang or not p.html_dir:
        issues.append("missing lang/dir on <html>")
    if not p.has_title:
        issues.append("missing or empty <title>")
    if len(clean_css.strip()) < 600:
        issues.append(f"minimal/missing stylesheet ({len(clean_css.strip())} chars; need real design-token CSS)")
    if not re.search(r"(?:^|[{;\s])--[A-Za-z0-9_-]+\s*:", clean_css):
        issues.append("no CSS custom properties (design tokens --*) found")
    has_theme = bool(re.search(r"@media[^{]*prefers-color-scheme\s*:", clean_css, re.I)
                     or re.search(r"\[data-theme\s*=", clean_css, re.I))
    if not has_theme:
        issues.append("no light/dark theme cascade (@media prefers-color-scheme or [data-theme=...])")
    if not re.search(r"overflow-x\s*:\s*(?:auto|scroll)\b", clean_css, re.I):
        issues.append("no responsive overflow-x auto/scroll table/container handling detected")
    if re.search(r"\bbody\s*\{[^}]*overflow-x\s*:\s*hidden\b", clean_css, re.I):
        issues.append("body uses overflow-x: hidden (hides clipping instead of fixing layout)")
    _check_static_css(clean_css, issues)
    for href in external_css:
        issues.append(f"external stylesheet (CDN dependency on local target): {href}")
    if truly_unlabeled:
        issues.append(f"unlabeled input(s): {', '.join(truly_unlabeled)}")
    if p.empty_labels:
        issues.append(f"{p.empty_labels} empty <label> element(s)")
    if p.bad_aria_labels:
        issues.append(f"meaningless aria-label(s): {', '.join(p.bad_aria_labels[:5])}")
    if p.imgs_no_alt:
        issues.append(f"img missing alt attribute: {', '.join(p.imgs_no_alt[:5])}")
    if p.unnamed_buttons:
        issues.append(f"{p.unnamed_buttons} button(s) without visible text or aria-label")
    if p.clickable_non_semantic:
        issues.append(f"{p.clickable_non_semantic} clickable non-semantic element(s) (<div/span onclick> without role+tabindex)")
    if p.tiny_targets:
        issues.append(f"tiny interactive target(s) (<24px): {', '.join(p.tiny_targets[:5])}")
    if p.dup_ids:
        issues.append(f"duplicate id attribute(s): {', '.join(p.dup_ids[:5])}")
    if p.js_links:
        issues.append(f"javascript: link(s) found: {', '.join(p.js_links)}")
    if unquoted:
        issues.append(f"unquoted HTML attribute value(s): {', '.join(unquoted[:5])}")
    vis = " ".join(p.visible_text)
    if re.search(r"Traceback \(most recent call last\):|\bsqlite3\.(?:Integrity|Operational|Programming)Error\b|\bNullPointerException\b|\bReferenceError:", vis):
        issues.append("raw exception/traceback leaked into visible UI text")
    raw_id = re.search(r"\bid=\d{3,}\b", vis)
    if raw_id:
        issues.append(f"raw internal identifier leaked into visible UI text ({raw_id.group(0)})")
    if strict_headers:
        if not headers:
            issues.append("cannot verify HTTP security headers on a local file (pass a live URL)")
        else:
            low = {k.lower(): v for k, v in headers.items()}
            for h in ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy"):
                if h not in low:
                    issues.append(f"missing security header: {h}")
            csp = low.get("content-security-policy", "")
            if csp:
                csp_low = csp.lower()
                if ("style-src 'self'" in csp_low or "style-src-attr 'none'" in csp_low) and "'unsafe-inline'" not in csp_low and p.raw_style_tags > 0:
                    issues.append(f"{p.raw_style_tags} inline style attribute(s) blocked by strict CSP")
                if "script-src 'self'" in csp_low and "'unsafe-inline'" not in csp_low and "nonce-" not in csp_low and p.inline_scripts > 0:
                    issues.append(f"{p.inline_scripts} inline <script> block(s) blocked by strict CSP")
                for directive in ("object-src", "base-uri", "frame-ancestors"):
                    if directive not in csp_low:
                        issues.append(f"CSP missing hardening directive: {directive}")
    return issues, {
        "css_bytes": len(clean_css.strip()),
        "stylesheets": len(p.stylesheets),
        "inline_style_attrs": p.raw_style_tags,
        "inline_scripts": p.inline_scripts,
    }

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", help="URL or HTML file path")
    ap.add_argument("--cookie", default="")
    ap.add_argument("--strict-headers", action="store_true")
    a = ap.parse_args()
    body, headers, base = fetch(a.target, a.cookie)
    issues, stats = audit_html(body, headers, base, a.cookie, a.strict_headers)
    print(f"checked {a.target} (css={stats['css_bytes']}B, sheets={stats['stylesheets']}, inline_attrs={stats['inline_style_attrs']})")
    if issues:
        print(f"UI GATE: FAIL ({len(issues)} issue(s))")
        for i in issues:
            print("  ✗", i)
        sys.exit(1)
    print("UI GATE: PASS")

if __name__ == "__main__":
    main()
