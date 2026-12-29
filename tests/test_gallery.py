#!/usr/bin/env python3
"""Automated integrity, privacy, SEO, accessibility, and build-sync tests for AI Research Gallery."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_site  # noqa: E402

PAGES_BASE = "https://shengdabai.github.io/AI-Research-Gallery"
REPO_URL = "https://github.com/shengdabai/AI-Research-Gallery"
MAX_HTML_BYTES = 500 * 1024


def discover_essays() -> list[Path]:
    meta = json.loads((ROOT / "data" / "curated_meta.json").read_text(encoding="utf-8"))
    cats = [c["slug"] for c in meta["categories"]]
    return sorted([p for c in cats for p in (ROOT / c).glob("*.html")])


class TestGalleryIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.essays = discover_essays()
        cls.essay_rels = {p.relative_to(ROOT).as_posix() for p in cls.essays}
        cls.essay_urls = {f"{PAGES_BASE}/{r}" for r in cls.essay_rels}
        cls.catalog = json.loads((ROOT / "assets" / "catalog.json").read_text(encoding="utf-8"))

    def test_exact_166_essays_on_disk(self) -> None:
        self.assertEqual(len(self.essays), 166)
        self.assertEqual(self.catalog["totalEssays"], 166)
        catalog_rels = {e["path"] for e in self.catalog["essays"]}
        self.assertEqual(catalog_rels, self.essay_rels)

    def test_index_html_1_to_1_with_essays(self) -> None:
        idx_html = (ROOT / "index.html").read_text(encoding="utf-8")
        found = set(re.findall(r'class="essay-card"[^>]*data-path="([^"]+)"', idx_html))
        self.assertEqual(found, self.essay_rels)
        # Verify strict CSP without unsafe-inline and theme-init before stylesheet
        self.assertIn("script-src 'self'", idx_html)
        self.assertNotIn("unsafe-inline", idx_html)
        pos_theme = idx_html.find('./assets/theme-init.js')
        pos_css = idx_html.find('./assets/gallery.css')
        self.assertGreater(pos_theme, 0)
        self.assertGreater(pos_css, pos_theme, "theme-init.js must load before gallery.css to prevent FOUC")

    def test_gallery_js_has_no_innerhtml(self) -> None:
        js = (ROOT / "assets" / "gallery.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", js)
        self.assertIn("compositionstart", js)
        self.assertIn("isComposing", js)
        self.assertIn("AbortController", js)
        # Regression: compositionstart cancels queued searchTimer and setTimeout re-checks isComposing
        comp_m = re.search(
            r"addEventListener\(\s*'compositionstart'([\s\S]*?)addEventListener\(\s*'compositionend'",
            js,
        )
        self.assertIsNotNone(comp_m)
        self.assertIn("clearTimeout(state.searchTimer)", comp_m.group(1))
        timer_m = re.search(
            r"state\.searchTimer\s*=\s*window\.setTimeout\(function\s*\(\)\s*\{([\s\S]*?)\},\s*\d+\)",
            js,
        )
        self.assertIsNotNone(timer_m)
        self.assertIn("if (state.isComposing) return;", timer_m.group(1))

    def test_readme_1_to_1_with_essays(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        links = set(re.findall(r"\]\(([a-z-]+/\d{8}-[a-z0-9-]+\.html)\)", readme))
        self.assertEqual(links, self.essay_rels)
        self.assertIn("https://zturnsgo.com", readme)
        self.assertIn("https://github.com/shengdabai/Agent-Toolforge", readme)

    def test_sitemap_xml_valid_and_complete(self) -> None:
        tree = ET.parse(ROOT / "sitemap.xml")
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = {el.text.strip() for el in tree.getroot().findall("sm:url/sm:loc", ns) if el.text}
        expected = self.essay_urls | {f"{PAGES_BASE}/"}
        self.assertEqual(locs, expected)

    def test_llms_txt_complete(self) -> None:
        txt = (ROOT / "llms.txt").read_text(encoding="utf-8")
        urls = set(re.findall(r"https://shengdabai\.github\.io/AI-Research-Gallery/[a-z-]+/\d{8}-[a-z0-9-]+\.html", txt))
        self.assertEqual(urls, self.essay_urls)
        self.assertIn("https://zturnsgo.com", txt)
        self.assertIn("https://github.com/shengdabai/Agent-Toolforge", txt)

    def test_feed_xml_valid_rss2_and_complete(self) -> None:
        tree = ET.parse(ROOT / "feed.xml")
        root = tree.getroot()
        self.assertEqual(root.tag, "rss")
        self.assertEqual(root.attrib.get("version"), "2.0")
        items = root.findall("./channel/item")
        self.assertEqual(len(items), 166)
        links = {item.findtext("link", "").strip() for item in items}
        guids = {item.findtext("guid", "").strip() for item in items}
        self.assertEqual(links, self.essay_urls)
        self.assertEqual(guids, self.essay_urls)

    def test_robots_and_funding_and_404_exist(self) -> None:
        robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
        self.assertIn(f"Sitemap: {PAGES_BASE}/sitemap.xml", robots)
        funding = (ROOT / ".github" / "FUNDING.yml").read_text(encoding="utf-8")
        self.assertIn("https://zturnsgo.com", funding)
        p404 = (ROOT / "404.html").read_text(encoding="utf-8")
        self.assertIn(PAGES_BASE, p404)
        self.assertIn("/AI-Research-Gallery/assets/theme-init.js", p404)
        self.assertIn("/AI-Research-Gallery/assets/gallery.css", p404)
        self.assertIn("/AI-Research-Gallery/assets/favicon.svg", p404)
        self.assertIn('href="/AI-Research-Gallery/"', p404)
        # Regression: nested 404 paths must never rely on relative ./ asset or home links
        rel_links = re.findall(r'(?:href|src)=["\']\./[^"\']*["\']', p404, re.I)
        self.assertEqual(rel_links, [], f"404.html contains broken relative links for nested URLs: {rel_links}")
        pos_theme = p404.find("/AI-Research-Gallery/assets/theme-init.js")
        pos_css = p404.find("/AI-Research-Gallery/assets/gallery.css")
        self.assertGreater(pos_css, pos_theme, "404.html must load theme-init.js before gallery.css")

    def test_canonical_url_case_consistency(self) -> None:
        lower_re = re.compile(r"shengdabai\.(?:github\.io|github\.com)/ai-research-gallery|github\.com/shengdabai/ai-research-gallery")
        targets = [
            ROOT / "index.html",
            ROOT / "README.md",
            ROOT / "sitemap.xml",
            ROOT / "robots.txt",
            ROOT / "llms.txt",
            ROOT / "feed.xml",
            ROOT / "404.html",
            ROOT / "assets" / "catalog.json",
            *self.essays,
        ]
        for path in targets:
            txt = path.read_text(encoding="utf-8")
            self.assertIsNone(
                lower_re.search(txt),
                f"Lowercase repo/Pages URL found in {path.relative_to(ROOT)}",
            )

    def test_zero_privacy_and_telemetry_leaks(self) -> None:
        leaked_ids = re.compile(
            r'<script\b[^>]*\bid=["\'](?:research-evidence|pro-refinement-receipt|validation-evidence)["\']',
            re.I,
        )
        getnote_re = re.compile(r"getnote|get笔记", re.I)
        thinking_re = re.compile(r"<!--[^>]*我的假设：", re.S)
        local_path_re = re.compile(r"(?:/Users/|/Volumes/)")
        disallowed_email_re = re.compile(
            r"[a-zA-Z0-9._%+-]+@(?:gmail|qq|163|126|foxmail|icloud|outlook|hotmail)\.com",
            re.I,
        )

        check_files = [
            ROOT / "index.html",
            ROOT / "README.md",
            ROOT / "llms.txt",
            ROOT / "feed.xml",
            ROOT / "sitemap.xml",
            ROOT / "404.html",
            ROOT / "assets" / "catalog.json",
            *self.essays,
        ]
        for path in check_files:
            txt = path.read_text(encoding="utf-8")
            rel = path.relative_to(ROOT).as_posix()
            self.assertIsNone(leaked_ids.search(txt), f"Leaked JSON telemetry in {rel}")
            self.assertIsNone(getnote_re.search(txt), f"Leaked GetNote reference in {rel}")
            self.assertIsNone(thinking_re.search(txt), f"Leaked thinking comment in {rel}")
            self.assertIsNone(local_path_re.search(txt), f"Local filesystem path leaked in {rel}")
            self.assertIsNone(disallowed_email_re.search(txt), f"Personal email leaked in {rel}")

    def test_zero_dirty_timestamp_titles(self) -> None:
        dirty_title_re = re.compile(r"<title[^>]*>\s*\d{8}-\d{4}-", re.I)
        dirty_prefix_re = re.compile(r"^\d{8}-\d{4}-")
        for p in self.essays:
            txt = p.read_text(encoding="utf-8")
            self.assertIsNone(dirty_title_re.search(txt), f"Dirty title prefix in {p.relative_to(ROOT)}")
        for e in self.catalog["essays"]:
            self.assertIsNone(dirty_prefix_re.match(e["title"]), f"Dirty catalog title: {e['title']}")
        for gen in ("index.html", "README.md", "llms.txt", "feed.xml"):
            txt = (ROOT / gen).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"2026\d{4}-\d{4}-", txt), f"Dirty timestamp prefix in {gen}")

    def test_all_html_under_500_kib(self) -> None:
        all_html = [ROOT / "index.html", ROOT / "404.html", *self.essays]
        for p in all_html:
            sz = p.stat().st_size
            self.assertLess(
                sz,
                MAX_HTML_BYTES,
                f"Oversize HTML ({sz} bytes >= {MAX_HTML_BYTES}): {p.relative_to(ROOT)}",
            )

    def test_extracted_images_valid_and_present(self) -> None:
        img_targets = [
            ("opportunities-products/20261006-ghost-core-home-ai.html", 5),
            ("opportunities-products/20261018-little-prince-game-ai-production-study.html", 1),
            ("learning-thinking/20261002-karpathy-llm-output-understanding-ladder.html", 1),
        ]
        for rel, expected_count in img_targets:
            p = ROOT / rel
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn("data:image/", txt, f"Base64 image still embedded in {rel}")
            refs = re.findall(r'src="(\.\./assets/images/[^"]+)"', txt)
            self.assertEqual(len(refs), expected_count, f"Unexpected extracted image count in {rel}")
            for ref in refs:
                img_path = (p.parent / ref).resolve()
                self.assertTrue(img_path.is_file(), f"Missing image file: {img_path}")
                raw = img_path.read_bytes()
                self.assertGreater(len(raw), 1024, f"Suspiciously small image: {img_path}")
                if img_path.suffix == ".webp":
                    self.assertEqual(raw[:4], b"RIFF")
                    self.assertEqual(raw[8:12], b"WEBP")
                elif img_path.suffix in (".jpg", ".jpeg"):
                    self.assertEqual(raw[:3], b"\xff\xd8\xff")

    def test_a11y_responsive_and_security_invariants(self) -> None:
        div_click_re = re.compile(r"<(?:div|span)\b[^>\n]{0,200}?\bonclick\s*=", re.I)
        grid_overflow_re = re.compile(r"minmax\(\s*(?:[2-9]\d{2}|\d{4,})px\s*,", re.I)
        blank_anchor_re = re.compile(r'<a\b[^>]*\btarget=(["\'])_blank\1[^>]*>', re.I)
        keydown_enter_re = re.compile(r"addEventListener\(\s*['\"]keydown['\"]")

        all_html = [ROOT / "index.html", ROOT / "404.html", *self.essays]
        for p in all_html:
            txt = p.read_text(encoding="utf-8")
            rel = p.relative_to(ROOT).as_posix()
            self.assertIsNone(div_click_re.search(txt), f"Clickable div/span in {rel}")
            for ln in txt.splitlines():
                if grid_overflow_re.search(ln) and "min(" not in ln:
                    self.fail(f"Unsafe grid minmax without min(100%, ...) in {rel}: {ln.strip()[:100]}")
            for m in blank_anchor_re.finditer(txt):
                tag = m.group(0).lower()
                self.assertIn("noopener", tag, f"target=_blank missing noopener in {rel}: {tag}")
                self.assertIn("noreferrer", tag, f"target=_blank missing noreferrer in {rel}: {tag}")

            lines = txt.splitlines()
            for idx, ln in enumerate(lines):
                if keydown_enter_re.search(ln):
                    window = "\n".join(lines[idx : idx + 12])
                    if "'Enter'" in window or '"Enter"' in window:
                        self.assertTrue(
                            "isComposing" in window or "229" in window,
                            f"Enter keydown without IME guard in {rel}:{idx + 1}",
                        )

        # Verify SRI on CDN assets
        for cdn_rel in (
            "ai-industry-models/20260607-china-us-llm-gap-visual.html",
            "ai-industry-models/20260608-anthropic-managed-agents-guide.html",
        ):
            txt = (ROOT / cdn_rel).read_text(encoding="utf-8")
            for m in re.finditer(r'<(?:script|link)\b[^>]*(?:src|href)=["\']https://(?:cdn\.jsdelivr\.net|cdnjs\.cloudflare\.com)[^"\']+["\'][^>]*>', txt, re.I):
                tag = m.group(0)
                self.assertIn('integrity="sha384-', tag, f"Missing SHA-384 SRI in {cdn_rel}: {tag}")
                self.assertIn('crossorigin="anonymous"', tag, f"Missing crossorigin in {cdn_rel}: {tag}")

    def test_all_essays_have_seo_and_backbar(self) -> None:
        for p in self.essays:
            txt = p.read_text(encoding="utf-8")
            rel = p.relative_to(ROOT).as_posix()
            self.assertIn(build_site.SEO_START, txt, f"Missing SEO block in {rel}")
            self.assertIn(f'rel="canonical" href="{PAGES_BASE}/{rel}"', txt, f"Missing canonical in {rel}")
            self.assertIn(build_site.NAV_START, txt, f"Missing nav backbar in {rel}")
            self.assertIn('href="../index.html"', txt, f"Missing back-to-index link in {rel}")

    def test_negative_and_boundary_helpers(self) -> None:
        with self.assertRaises(ValueError):
            build_site.parse_date_from_filename("invalid-name-without-date.html")
        self.assertEqual(build_site.parse_date_from_filename("20261028-sample.html"), "2026-10-28")
        self.assertEqual(
            build_site.DIRTY_TITLE_PREFIX_RE.sub("", "20260608-1616-Anthropic Guide"),
            "Anthropic Guide",
        )
        self.assertEqual(
            build_site.DIRTY_TITLE_PREFIX_RE.sub("", "2026 AI 报告"),
            "2026 AI 报告",
        )

    def test_build_site_check_passes_with_zero_drift(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "build_site.py"), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"build_site.py --check failed:\n{proc.stdout}\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()
