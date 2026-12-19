"""Verification tests for Med-Web P1 Circular Wipe 750ms theme transition on EndoLog (FEAT-016)."""

from __future__ import annotations

import http.server
import re
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright
from tools.build_gh_pages_demo import build_gh_pages_demo

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "src" / "endolog" / "static"
TOKENS_CSS = STATIC_DIR / "css" / "tokens.css"
APP_CSS = STATIC_DIR / "css" / "app.css"
APP_JS = STATIC_DIR / "js" / "app.js"

HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
COLOR_CODE_RE = re.compile(r"(?:#[0-9a-fA-F]{3,8}|rgba?\(|hsla?\()", re.IGNORECASE)
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
TRANSITION_ALL_RE = re.compile(r"transition\s*:\s*all\b", re.IGNORECASE)


def test_endolog_theme_transition_static_css() -> None:
    tokens_css = TOKENS_CSS.read_text(encoding="utf-8")
    app_css = APP_CSS.read_text(encoding="utf-8")
    app_css_code = CSS_COMMENT_RE.sub("", app_css)

    assert "--theme-vt-duration: 750ms;" in tokens_css
    assert "--theme-vt-ease: cubic-bezier(0.4, 0, 0.2, 1);" in tokens_css
    assert "--theme-icon-spin-duration: 420ms;" in tokens_css
    assert "color-scheme: light;" in tokens_css
    assert "color-scheme: dark;" in tokens_css

    # Brand Phase 4A invariant: zero raw #hex anywhere in app.css
    assert not HEX_RE.search(app_css), "app.css must contain zero raw #hex color literals"
    assert ":-webkit-autofill" in app_css_code
    assert ":autofill" in app_css_code
    assert "html.theme-vt-active::view-transition" in app_css_code
    assert "pointer-events: none;" in app_css_code
    assert ".theme-icon-spin" in app_css_code
    assert not TRANSITION_ALL_RE.search(app_css_code), "app.css must not use transition: all"
    assert len(re.findall(r"@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)", app_css_code)) == 1


def test_endolog_theme_transition_js_fakedom_guards() -> None:
    app_js = APP_JS.read_text(encoding="utf-8")
    assert "function toggleTheme(" in app_js
    assert "skipTransition()" in app_js
    assert "prefers-reduced-motion: reduce" in app_js
    assert "theme-vt-active" in app_js
    assert "theme-icon-spin" in app_js


def test_endolog_theme_transition_live_playwright(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist_pages"
    build_gh_pages_demo(dist_dir, base_path="/EndoLog/")
    assert (dist_dir / "index.html").exists()

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(dist_dir), **kwargs)

        def log_message(self, format, *args):  # noqa: A002
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                errors: list[str] = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.route(
                    re.compile(r"^https?://127\.0\.0\.1:\d+/EndoLog/(.*)$"),
                    lambda route: route.continue_(
                        url=route.request.url.replace("/EndoLog/", "/", 1)
                    ),
                )
                page.goto(f"http://127.0.0.1:{port}/EndoLog/", wait_until="domcontentloaded")
                page.wait_for_selector("#el-theme-toggle", state="visible", timeout=10000)

                # Spy startViewTransition deterministically
                page.evaluate(
                    """() => {
                        window.__elVtCalls = 0;
                        window.__elVtSkips = 0;
                        window.__elVtResolvers = [];
                        document.startViewTransition = (cb) => {
                            window.__elVtCalls += 1;
                            cb();
                            let resFn;
                            const finished = new Promise((res) => { resFn = res; });
                            window.__elVtResolvers.push(resFn);
                            return {
                                finished,
                                skipTransition: () => {
                                    window.__elVtSkips += 1;
                                    resFn();
                                }
                            };
                        };
                    }"""
                )

                btn = page.locator("#el-theme-toggle")
                box = btn.bounding_box()
                assert box is not None
                expected_x = box["x"] + box["width"] / 2
                expected_y = box["y"] + box["height"] / 2

                # Single click: light -> dark
                btn.click()
                vt_x = float(page.evaluate("() => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--theme-vt-x'))"))
                vt_y = float(page.evaluate("() => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--theme-vt-y'))"))
                assert abs(vt_x - expected_x) <= 2.0
                assert abs(vt_y - expected_y) <= 2.0
                assert page.get_attribute("html", "data-theme") == "dark"
                assert page.locator("html").evaluate("el => el.classList.contains('theme-vt-active')")
                assert page.locator("#el-icon-sun.theme-icon-spin").count() == 1
                assert page.get_attribute("#el-theme-toggle", "aria-pressed") == "true"

                # Zero-Color-Code check on button labels
                ui_texts = page.evaluate(
                    """() => {
                        const b = document.getElementById('el-theme-toggle');
                        return [b.textContent || '', b.title || '', b.getAttribute('aria-label') || ''];
                    }"""
                )
                for s in ui_texts:
                    assert not COLOR_CODE_RE.search(s), f"Color code leaked into UI text: {s!r}"

                page.evaluate("() => window.__elVtResolvers.forEach(r => r())")
                page.wait_for_function("() => !document.documentElement.classList.contains('theme-vt-active')")

                # Rapid triple-click calls skipTransition >= 2 times and finishes cleanly
                page.evaluate(
                    """() => {
                        window.__elVtCalls = 0;
                        window.__elVtSkips = 0;
                        window.__elVtResolvers = [];
                        const b = document.getElementById('el-theme-toggle');
                        b.click(); // dark -> light
                        b.click(); // light -> dark (skip 1)
                        b.click(); // dark -> light (skip 2)
                    }"""
                )
                assert page.evaluate("() => window.__elVtCalls") == 3
                assert page.evaluate("() => window.__elVtSkips") >= 2
                assert page.get_attribute("html", "data-theme") is None
                page.evaluate("() => window.__elVtResolvers.forEach(r => r())")
                page.wait_for_function("() => !document.documentElement.classList.contains('theme-vt-active')")

                # Reduced motion: instant toggle without theme-vt-active
                page.emulate_media(reduced_motion="reduce")
                btn.click()
                assert page.get_attribute("html", "data-theme") == "dark"
                assert not page.locator("html").evaluate("el => el.classList.contains('theme-vt-active')")
                assert errors == [], f"Unexpected page errors: {errors}"
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
