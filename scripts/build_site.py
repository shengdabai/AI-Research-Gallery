#!/usr/bin/env python3
"""Deterministic, idempotent static site generator for AI Research Gallery.

Uses Python standard library only. Scans all category essay HTML files,
ensures clean <title> tags and idempotent SEO/navigation injections, and
generates index.html, README.md, assets/catalog.json, sitemap.xml,
robots.txt, llms.txt, feed.xml, and 404.html.

Usage:
  python3 -B scripts/build_site.py          # build/update all generated files
  python3 -B scripts/build_site.py --check  # verify zero drift without writing
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parent.parent
META_PATH = ROOT / "data" / "curated_meta.json"

REPO_NAME = "AI-Research-Gallery"
PAGES_SUBPATH = f"/{REPO_NAME}"
PAGES_BASE = f"https://shengdabai.github.io{PAGES_SUBPATH}"
REPO_URL = "https://github.com/shengdabai/AI-Research-Gallery"
TOOLFORGE_URL = "https://github.com/shengdabai/Agent-Toolforge"
SITE_URL = "https://zturnsgo.com"
CONTACT_EMAIL = "tony@zturnsgo.com"
SITE_TITLE = "AI Research Gallery"

SEO_START = "<!-- gallery:seo:start -->"
SEO_END = "<!-- gallery:seo:end -->"
NAV_START = "<!-- gallery:nav:start -->"
NAV_END = "<!-- gallery:nav:end -->"

DIRTY_TITLE_PREFIX_RE = re.compile(r"^\d{8}-\d{4}-")
SEO_BLOCK_RE = re.compile(
    r"\n?[ \t]*" + re.escape(SEO_START) + r".*?" + re.escape(SEO_END) + r"[ \t]*\n?",
    re.S,
)
NAV_BLOCK_RE = re.compile(
    r"\n?[ \t]*" + re.escape(NAV_START) + r".*?" + re.escape(NAV_END) + r"[ \t]*\n?",
    re.S,
)
TITLE_TAG_RE = re.compile(r"(<title[^>]*>)(.*?)(</title>)", re.S | re.I)
META_DESC_RE = re.compile(
    r'<meta\b[^>]*\bname=["\']description["\'][^>]*>',
    re.I,
)
META_CONTENT_RE = re.compile(r'\bcontent=(["\'])(.*?)\1', re.S | re.I)
FAVICON_RE = re.compile(r'<link\b[^>]*\brel=["\'][^"\']*\bicon\b[^"\']*["\']', re.I)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+")

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "object-src 'none'"
)


class EssayTextExtractor(HTMLParser):
    """Extract clean readable paragraphs and body text while skipping script/style/nav."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_body = False
        self.in_p = False
        self.current_p: list[str] = []
        self.paragraphs: list[str] = []
        self.body_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "body":
            self.in_body = True
        if t in ("script", "style", "noscript", "svg", "template"):
            self.skip_depth += 1
            return
        if self.in_body and self.skip_depth == 0 and t == "p":
            self.in_p = True
            self.current_p = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if t == "p" and self.in_p:
            self.in_p = False
            text = re.sub(r"\s+", " ", "".join(self.current_p)).strip()
            if text:
                self.paragraphs.append(text)
            self.current_p = []

    def handle_data(self, data: str) -> None:
        if not self.in_body or self.skip_depth > 0:
            return
        self.body_chunks.append(data)
        if self.in_p:
            self.current_p.append(data)


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def truncate_text(text: str, max_len: int = 148) -> str:
    cleaned = normalize_ws(text)
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1].rstrip(" ，。；：、,;:-")
    return cut + "…"


def parse_date_from_filename(filename: str) -> str:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-", filename)
    if not m:
        raise ValueError(f"Essay filename lacks YYYYMMDD prefix: {filename}")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def strip_injected_blocks(raw_html: str) -> str:
    text = SEO_BLOCK_RE.sub("\n", raw_html)
    text = NAV_BLOCK_RE.sub("\n", text)
    return text


def extract_essay_metadata(
    essay_path: Path,
    cat_info: dict[str, str],
    stars: int,
) -> tuple[dict[str, Any], bool, bool]:
    """Parse an essay without injected blocks and return (record, has_native_desc, has_native_icon)."""
    rel = essay_path.relative_to(ROOT).as_posix()
    raw = essay_path.read_text(encoding="utf-8")
    base_html = strip_injected_blocks(raw)

    title_m = TITLE_TAG_RE.search(base_html)
    raw_title = html.unescape(title_m.group(2)) if title_m else essay_path.stem
    clean_title = normalize_ws(DIRTY_TITLE_PREFIX_RE.sub("", normalize_ws(raw_title)))

    native_desc = ""
    desc_m = META_DESC_RE.search(base_html)
    if desc_m:
        cm = META_CONTENT_RE.search(desc_m.group(0))
        if cm:
            native_desc = normalize_ws(html.unescape(cm.group(2)))

    has_native_desc = bool(native_desc)
    has_native_icon = bool(FAVICON_RE.search(base_html))

    parser = EssayTextExtractor()
    parser.feed(base_html)
    body_text = " ".join(parser.body_chunks)
    cjk_count = len(CJK_RE.findall(body_text))
    latin_count = len(LATIN_WORD_RE.findall(body_text))
    read_minutes = max(2, min(45, round(cjk_count / 380.0 + latin_count / 220.0)))

    if native_desc and native_desc != clean_title and len(native_desc) >= 16:
        description = truncate_text(native_desc, 160)
        meta_status = "complete"
    else:
        fallback_p = ""
        for p in parser.paragraphs:
            if len(p) >= 24 and not p.startswith(("返回", "目录", "导航")):
                fallback_p = p
                break
        if not fallback_p and parser.paragraphs:
            fallback_p = parser.paragraphs[0]
        if native_desc:
            description = truncate_text(native_desc, 160)
        elif fallback_p:
            description = truncate_text(fallback_p, 150)
        else:
            description = f"{cat_info['zh']}专题研究：{clean_title}"
        meta_status = "partial"

    date_str = parse_date_from_filename(essay_path.name)
    record: dict[str, Any] = {
        "path": rel,
        "slug": essay_path.stem,
        "category": cat_info["slug"],
        "categoryEn": cat_info["en"],
        "categoryZh": cat_info["zh"],
        "title": clean_title,
        "description": description,
        "date": date_str,
        "stars": stars,
        "readMinutes": read_minutes,
        "metadataStatus": meta_status,
        "url": f"{PAGES_BASE}/{rel}",
    }
    return record, has_native_desc, has_native_icon


def build_essay_updated_html(
    raw_html: str,
    record: dict[str, Any],
    has_native_desc: bool,
    has_native_icon: bool,
) -> str:
    """Idempotently clean <title> and inject lightweight SEO + non-intrusive back-to-index nav."""
    cleaned = SEO_BLOCK_RE.sub("\n", raw_html)
    cleaned = NAV_BLOCK_RE.sub("\n", cleaned)

    # Clean dirty YYYYMMDD-HHMM- title prefix if still present
    def _clean_title_tag(m: re.Match[str]) -> str:
        inner = normalize_ws(html.unescape(m.group(2)))
        fixed = normalize_ws(DIRTY_TITLE_PREFIX_RE.sub("", inner))
        return f"{m.group(1)}{html.escape(fixed, quote=False)}{m.group(3)}"

    cleaned = TITLE_TAG_RE.sub(_clean_title_tag, cleaned, count=1)

    esc_title = html.escape(record["title"], quote=True)
    esc_desc = html.escape(record["description"], quote=True)
    esc_url = html.escape(record["url"], quote=True)
    esc_cat_slug = html.escape(record["category"], quote=True)
    esc_cat_zh = html.escape(record["categoryZh"], quote=False)

    seo_lines = [
        f"  {SEO_START}",
        f'  <link rel="canonical" href="{esc_url}">',
    ]
    if not has_native_desc:
        seo_lines.append(f'  <meta name="description" content="{esc_desc}">')
    if not has_native_icon:
        seo_lines.append('  <link rel="icon" type="image/svg+xml" href="../assets/favicon.svg">')
    seo_lines.extend(
        [
            '  <meta property="og:type" content="article">',
            f'  <meta property="og:site_name" content="{SITE_TITLE}">',
            f'  <meta property="og:title" content="{esc_title}">',
            f'  <meta property="og:description" content="{esc_desc}">',
            f'  <meta property="og:url" content="{esc_url}">',
            f"  {SEO_END}",
        ]
    )
    seo_block = "\n" + "\n".join(seo_lines) + "\n"

    nav_block = (
        f"\n{NAV_START}\n"
        '<style id="arg-gallery-bar-style">\n'
        '.arg-gallery-bar{box-sizing:border-box;width:100%;margin:32px 0 0;padding:14px 20px;'
        'border-top:1px solid rgba(128,128,128,.24);background:rgba(128,128,128,.07);'
        'font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB",'
        '"Microsoft YaHei",system-ui,sans-serif;font-size:13px;line-height:1.5;position:relative;z-index:200}\n'
        '.arg-gallery-bar-inner{max-width:1120px;margin:0 auto;display:flex;align-items:center;'
        'justify-content:space-between;gap:10px 16px;flex-wrap:wrap}\n'
        '.arg-gallery-bar-links{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap}\n'
        '.arg-gallery-bar a{color:inherit;text-decoration:none;border-bottom:1px solid currentColor;'
        'padding-bottom:1px;opacity:.88}\n'
        '.arg-gallery-bar a:hover{opacity:1}\n'
        '.arg-gallery-bar a:focus-visible{outline:2px solid currentColor;outline-offset:2px}\n'
        '.arg-gallery-bar-home{font-weight:600}\n'
        '.arg-gallery-bar-sep{opacity:.45}\n'
        '@media print{.arg-gallery-bar{display:none}}\n'
        '</style>\n'
        '<nav class="arg-gallery-bar" aria-label="AI Research Gallery 导航">\n'
        '  <div class="arg-gallery-bar-inner">\n'
        '    <div class="arg-gallery-bar-links">\n'
        '      <a class="arg-gallery-bar-home" href="../index.html">← 返回 AI Research Gallery 目录</a>\n'
        '      <span class="arg-gallery-bar-sep" aria-hidden="true">·</span>\n'
        f'      <a href="../index.html?cat={esc_cat_slug}">分类：{esc_cat_zh}</a>\n'
        '    </div>\n'
        '    <div class="arg-gallery-bar-links">\n'
        f'      <a href="{SITE_URL}" target="_blank" rel="noopener noreferrer">zturnsgo.com</a>\n'
        '      <span class="arg-gallery-bar-sep" aria-hidden="true">·</span>\n'
        f'      <a href="{TOOLFORGE_URL}" target="_blank" rel="noopener noreferrer">Agent-Toolforge</a>\n'
        '      <span class="arg-gallery-bar-sep" aria-hidden="true">·</span>\n'
        '      <a href="../feed.xml">RSS</a>\n'
        '    </div>\n'
        '  </div>\n'
        '</nav>\n'
        f"{NAV_END}\n"
    )

    head_re = re.compile(r"</head>", re.I)
    body_re = re.compile(r"</body>", re.I)
    if not head_re.search(cleaned) or not body_re.search(cleaned):
        raise ValueError(f"Missing </head> or </body> in {record['path']}")

    # Avoid extra blank lines right before </head> and </body>
    cleaned = re.sub(r"\n*</head>", seo_block + "</head>", cleaned, count=1, flags=re.I)
    cleaned = re.sub(r"\n*</body>", nav_block + "</body>", cleaned, count=1, flags=re.I)
    return cleaned


def render_static_card_html(item: dict[str, Any]) -> str:
    esc_path = html.escape(item["path"], quote=True)
    esc_cat = html.escape(item["category"], quote=True)
    esc_cat_zh = html.escape(item["categoryZh"], quote=True)
    esc_title = html.escape(item["title"], quote=False)
    esc_desc = html.escape(item["description"], quote=False)
    esc_date = html.escape(item["date"], quote=True)
    stars_str = "★" * int(item["stars"])
    partial_html = (
        '<span class="partial-badge" title="该报告摘要由正文首段自动提取">部分元数据</span>'
        if item["metadataStatus"] == "partial"
        else ""
    )
    return (
        f'<article class="essay-card" data-path="{esc_path}" data-cat="{esc_cat}" '
        f'data-cat-zh="{esc_cat_zh}" data-date="{esc_date}" data-stars="{item["stars"]}" '
        f'data-read-min="{item["readMinutes"]}" data-meta-status="{item["metadataStatus"]}">'
        '<div class="card-meta-top">'
        f'<span class="card-cat">{html.escape(item["categoryZh"], quote=False)}</span>'
        f'<span class="card-stars" aria-label="推荐度 {item["stars"]} 星">{stars_str}</span>'
        '</div>'
        f'<h3 class="card-title"><a href="{esc_path}">{esc_title}</a></h3>'
        f'<p class="card-excerpt">{esc_desc}</p>'
        '<div class="card-badges">'
        f'<span>{esc_date}</span>'
        f'<span>约 {item["readMinutes"]} 分钟</span>'
        f'{partial_html}'
        '</div>'
        '<div class="card-footer">'
        '<div class="card-actions">'
        '<button type="button" class="card-action-btn" aria-pressed="false">☆ 收藏</button>'
        '<button type="button" class="card-action-btn">复制链接</button>'
        '</div>'
        f'<a class="card-read-link" href="{esc_path}">阅读报告 →</a>'
        '</div>'
        '</article>'
    )


def render_index_html(
    essays: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    latest_date: str,
) -> str:
    total = len(essays)
    five_star = [e for e in essays if e["stars"] == 5]
    featured = five_star[:3] if len(five_star) >= 3 else essays[:3]
    featured_chips = "\n".join(
        f'        <a class="featured-chip" href="{html.escape(e["path"], quote=True)}">'
        f'{html.escape(e["title"], quote=False)}</a>'
        for e in featured
    )

    cat_counts: dict[str, int] = {}
    for e in essays:
        cat_counts[e["category"]] = cat_counts.get(e["category"], 0) + 1

    static_cat_pills = [
        f'        <button type="button" class="cat-pill" data-cat="all" aria-pressed="true">'
        f'全部主题 <span class="cat-count">{total}</span></button>'
    ]
    for c in categories:
        static_cat_pills.append(
            f'        <button type="button" class="cat-pill" data-cat="{html.escape(c["slug"], quote=True)}" '
            f'aria-pressed="false">{html.escape(c["zh"], quote=False)} '
            f'<span class="cat-count">{cat_counts.get(c["slug"], 0)}</span></button>'
        )

    static_cards = "\n".join("        " + render_static_card_html(e) for e in essays)

    json_ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": SITE_TITLE,
        "description": f"{total} 篇 AI 深度研究报告、证据核查与交互可视化索引，覆盖模型格局、Agent 工程、一人公司与产品机会。",
        "url": f"{PAGES_BASE}/",
        "inLanguage": "zh-CN",
        "dateModified": latest_date,
        "publisher": {
            "@type": "Organization",
            "name": "zturnsgo",
            "url": SITE_URL,
        },
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": total,
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": i,
                    "name": e["title"],
                    "url": e["url"],
                }
                for i, e in enumerate(essays, 1)
            ],
        },
    }
    json_ld_str = json.dumps(json_ld, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/"
    )

    meta_desc = (
        f"AI Research Gallery 收录 {total} 篇经证据核查的静态 HTML 研究报告、技术拆解与可视化，"
        f"涵盖 {len(categories)} 大主题，支持全文检索、主题筛选、RSS 订阅与离线阅读。"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{CSP_POLICY}">
  <title>{SITE_TITLE} — {total} 篇 AI 深度研究与证据核查索引</title>
  <meta name="description" content="{html.escape(meta_desc, quote=True)}">
  <link rel="canonical" href="{PAGES_BASE}/">
  <link rel="icon" type="image/svg+xml" href="./assets/favicon.svg">
  <link rel="alternate" type="application/rss+xml" title="{SITE_TITLE} RSS" href="./feed.xml">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{SITE_TITLE}">
  <meta property="og:title" content="{SITE_TITLE} — {total} 篇 AI 深度研究与证据核查索引">
  <meta property="og:description" content="{html.escape(meta_desc, quote=True)}">
  <meta property="og:url" content="{PAGES_BASE}/">
  <meta name="twitter:card" content="summary">
  <meta name="twitter:title" content="{SITE_TITLE}">
  <meta name="twitter:description" content="{html.escape(meta_desc, quote=True)}">
  <script src="./assets/theme-init.js"></script>
  <link rel="stylesheet" href="./assets/gallery.css">
  <script type="application/ld+json">{json_ld_str}</script>
</head>
<body>
  <a class="skip-link" href="#mainContent">跳到研究目录</a>

  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="./index.html" aria-label="{SITE_TITLE} 首页">
        <img class="brand-icon" src="./assets/favicon.svg" alt="" width="28" height="28">
        <span class="brand-name">{SITE_TITLE}</span>
      </a>
      <nav class="header-nav" aria-label="站点主导航">
        <a class="nav-link nav-link-cta" href="{SITE_URL}" target="_blank" rel="noopener noreferrer">zturnsgo.com</a>
        <a class="nav-link" href="{TOOLFORGE_URL}" target="_blank" rel="noopener noreferrer">Agent-Toolforge</a>
        <a class="nav-link" href="./feed.xml">RSS</a>
        <a class="nav-link" href="./llms.txt">llms.txt</a>
        <a class="nav-link" href="{REPO_URL}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <button type="button" class="theme-btn" id="themeToggle" aria-pressed="false" aria-label="切换深色或浅色主题">
          <span id="themeToggleText">切换深色</span>
        </button>
      </nav>
    </div>
  </header>

  <div class="container">
    <div class="status-banner" id="offlineBanner" role="status" aria-live="polite" hidden>
      <span>当前处于离线模式：站内目录与本地报告可继续浏览，外部链接需联网后访问。</span>
    </div>

    <div class="status-banner status-banner-error" id="errorBanner" role="alert" hidden>
      <span id="errorMessage">目录索引加载失败，已保留搜索词并切换为静态目录。</span>
      <div class="status-banner-actions">
        <button type="button" class="btn btn-sm" id="retryFetchBtn">重试加载目录</button>
      </div>
    </div>

    <div class="status-banner" id="permissionBanner" role="status" aria-live="polite" hidden>
      <span id="permissionText">当前环境权限受限，请手动操作。</span>
      <div class="status-banner-actions">
        <input type="text" class="permission-copy-input" id="permissionCopyInput" readonly aria-label="手动复制链接" hidden>
        <button type="button" class="btn btn-sm" id="permissionDismissBtn">关闭</button>
      </div>
    </div>
  </div>

  <section class="hero">
    <div class="container">
      <p class="hero-eyebrow">OPEN RESEARCH PUBLICATION · UPDATED {latest_date}</p>
      <h1 class="hero-title">AI 深度研究、事实核查与可交互可视化目录</h1>
      <p class="hero-desc">
        收录 {total} 篇独立静态 HTML 研究页，覆盖前沿模型、Agent 工作流、一人公司商业模式与产品机会验证。每篇研究尽量标明来源边界与证据等级，可零依赖离线阅读。
      </p>

      <div class="hero-metrics" aria-label="研究库统计概览">
        <div class="metric-card">
          <span class="metric-value">{total}</span>
          <span class="metric-label">篇静态 HTML 研究报告</span>
        </div>
        <div class="metric-card">
          <span class="metric-value">{len(categories)}</span>
          <span class="metric-label">大核心研究主题分类</span>
        </div>
        <div class="metric-card">
          <span class="metric-value">{len(five_star)}</span>
          <span class="metric-label">篇 ★★★★★ 重点推荐</span>
        </div>
        <div class="metric-card">
          <span class="metric-value">100%</span>
          <span class="metric-label">开源静态归档 · 支持 RSS / llms.txt</span>
        </div>
      </div>

      <div class="featured-strip">
        <span class="featured-label">推荐起点：</span>
{featured_chips}
      </div>
    </div>
  </section>

  <main id="mainContent" class="container">
    <section class="controls-section" aria-label="搜索与筛选">
      <div class="search-row">
        <div class="search-box">
          <label class="sr-only" for="searchInput">搜索研究标题、摘要或日期</label>
          <input
            type="search"
            id="searchInput"
            class="search-input"
            placeholder="搜索标题、主题、人物或年份（按 / 聚焦，Esc 清空）"
            autocomplete="off"
            spellcheck="false"
          >
          <button type="button" class="search-clear-btn" id="searchClearBtn" aria-label="清空搜索关键词" hidden>×</button>
          <kbd class="search-kbd" aria-hidden="true">/</kbd>
        </div>

        <div class="filter-selects">
          <label class="sr-only" for="starFilter">按星级筛选</label>
          <select id="starFilter" class="control-select" aria-label="按推荐星级筛选">
            <option value="0">全部星级 (3–5★)</option>
            <option value="5">仅 5★ 必读</option>
            <option value="4">4★ 及以上</option>
            <option value="3">3★ 及以上</option>
          </select>

          <label class="sr-only" for="sortSelect">排序方式</label>
          <select id="sortSelect" class="control-select" aria-label="排序方式">
            <option value="date-desc">最新优先</option>
            <option value="date-asc">最早优先</option>
            <option value="stars-desc">高星优先</option>
            <option value="title-asc">标题 A–Z</option>
          </select>

          <button type="button" class="btn" id="savedToggleBtn" aria-pressed="false">仅看收藏 (0)</button>
        </div>
      </div>

      <div class="category-bar" id="categoryBar" role="group" aria-label="按主题分类筛选">
{chr(10).join(static_cat_pills)}
      </div>

      <div class="results-bar">
        <div class="results-summary">
          <span id="resultsCount" aria-live="polite">共 {total} 篇研究报告</span>
        </div>
        <div class="reset-wrap">
          <span class="reset-hint" id="resetHint">当前未启用筛选条件</span>
          <button type="button" class="btn btn-sm" id="resetFiltersBtn" disabled aria-disabled="true" title="当前未启用筛选条件">重置筛选</button>
        </div>
      </div>
    </section>

    <div class="loading-grid" id="loadingState" role="status" aria-busy="false" aria-label="正在加载研究目录" hidden>
      <div class="skeleton-card" aria-hidden="true"></div>
      <div class="skeleton-card" aria-hidden="true"></div>
      <div class="skeleton-card" aria-hidden="true"></div>
      <div class="skeleton-card" aria-hidden="true"></div>
      <div class="skeleton-card" aria-hidden="true"></div>
      <div class="skeleton-card" aria-hidden="true"></div>
    </div>

    <section class="empty-state" id="emptyState" aria-live="polite" hidden>
      <h2 class="empty-title">没有找到匹配的研究报告</h2>
      <p class="empty-desc" id="emptyDesc">当前筛选条件下暂无结果，点击下方按钮即可恢复全部研究目录。</p>
      <button type="button" class="btn btn-primary" id="emptyResetBtn">重置全部筛选</button>
    </section>

    <section class="catalog-grid" id="catalogGrid" aria-label="研究报告列表">
{static_cards}
    </section>

    <div class="pagination-bar" id="paginationBar" hidden>
      <span class="pagination-status" id="paginationStatus">当前显示 24 / {total} 篇</span>
      <div class="pagination-actions">
        <button type="button" class="btn btn-primary" id="loadMoreBtn">加载更多 (+24)</button>
        <button type="button" class="btn" id="showAllBtn">展开全部</button>
      </div>
    </div>
  </main>

  <footer class="ecosystem-section">
    <div class="container">
      <h2 class="ecosystem-heading">延伸阅读与开源工具生态</h2>
      <p class="ecosystem-sub">把深度研究转化为可复用的工程实践与个人 AI 工作台。</p>

      <div class="ecosystem-grid">
        <a class="eco-card" href="{SITE_URL}" target="_blank" rel="noopener noreferrer">
          <span class="eco-card-title">zturnsgo.com →</span>
          <span class="eco-card-desc">作者主站：AI 一人公司实践、产品拆解专栏与最新公开项目入口。</span>
        </a>
        <a class="eco-card" href="{TOOLFORGE_URL}" target="_blank" rel="noopener noreferrer">
          <span class="eco-card-title">Agent-Toolforge →</span>
          <span class="eco-card-desc">开源 AI Agent 工程工具链、Skill 模板与自动化质量门禁集合。</span>
        </a>
        <a class="eco-card" href="./feed.xml">
          <span class="eco-card-title">RSS 2.0 订阅 (feed.xml) →</span>
          <span class="eco-card-desc">通过 RSS 阅读器跟踪新发布的研究页，也提供面向 AI 检索的 llms.txt。</span>
        </a>
      </div>

      <div class="footer-meta">
        <span>© {latest_date[:4]} {SITE_TITLE} · MIT License · Contact: <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a></span>
        <div class="footer-links">
          <a href="./sitemap.xml">Sitemap</a>
          <a href="./llms.txt">llms.txt</a>
          <a href="./feed.xml">RSS</a>
          <a href="{REPO_URL}" target="_blank" rel="noopener noreferrer">GitHub Source</a>
        </div>
      </div>
    </div>
  </footer>

  <script src="./assets/gallery.js" defer></script>
</body>
</html>
"""


def render_404_html() -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{CSP_POLICY}">
  <title>404 — 页面未找到 | {SITE_TITLE}</title>
  <meta name="description" content="请求的 AI Research Gallery 研究页面不存在，请返回主目录检索。">
  <link rel="icon" type="image/svg+xml" href="{PAGES_SUBPATH}/assets/favicon.svg">
  <script src="{PAGES_SUBPATH}/assets/theme-init.js"></script>
  <link rel="stylesheet" href="{PAGES_SUBPATH}/assets/gallery.css">
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="{PAGES_SUBPATH}/">
        <img class="brand-icon" src="{PAGES_SUBPATH}/assets/favicon.svg" alt="" width="28" height="28">
        <span class="brand-name">{SITE_TITLE}</span>
      </a>
      <nav class="header-nav" aria-label="快捷导航">
        <a class="nav-link" href="{PAGES_SUBPATH}/">研究目录</a>
        <a class="nav-link" href="{SITE_URL}" target="_blank" rel="noopener noreferrer">zturnsgo.com</a>
        <a class="nav-link" href="{TOOLFORGE_URL}" target="_blank" rel="noopener noreferrer">Agent-Toolforge</a>
      </nav>
    </div>
  </header>

  <main class="container notfound-main">
    <p class="notfound-code">404</p>
    <h1 class="notfound-title">未找到该研究页面</h1>
    <p class="notfound-desc">链接可能已调整或拼写有误（GitHub Pages 路径区分大小写，请确认路径为 {PAGES_SUBPATH}/）。</p>
    <div class="notfound-actions">
      <a class="btn btn-primary" href="{PAGES_SUBPATH}/">返回研究目录</a>
      <a class="btn" href="{PAGES_BASE}/">在线首页</a>
      <a class="btn" href="{SITE_URL}" target="_blank" rel="noopener noreferrer">访问 zturnsgo.com</a>
    </div>
  </main>
</body>
</html>
"""


def render_readme(
    essays: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    latest_date: str,
) -> str:
    total = len(essays)
    by_cat: dict[str, list[dict[str, Any]]] = {c["slug"]: [] for c in categories}
    for e in essays:
        by_cat[e["category"]].append(e)

    lines = [
        f"# {SITE_TITLE}",
        "",
        f"[![Research Reports](https://img.shields.io/badge/Reports-{total}-1d4ed8.svg)]({PAGES_BASE}/)",
        f"[![Categories](https://img.shields.io/badge/Categories-{len(categories)}-0f766e.svg)]({PAGES_BASE}/)",
        f"[![GitHub Pages](https://img.shields.io/badge/Live-GitHub%20Pages-171715.svg)]({PAGES_BASE}/)",
        f"[![License: MIT](https://img.shields.io/badge/License-MIT-b45309.svg)](LICENSE)",
        "",
        "A searchable static library of evidence-checked HTML research reports, explainers, and interactive visualizations on AI models, agent workflows, solo businesses, and product evaluation.",
        "",
        f"收录 **{total} 篇** 独立静态 HTML 研究报告、事实核查与可视化分析，覆盖 **{len(categories)} 个主题**，支持站内搜索、主题/星级筛选、深浅色切换、RSS 订阅与离线阅读。",
        "",
        "## Start Here / 从这里开始",
        "",
        f"- **Browse online / 在线阅读：** [{PAGES_BASE}/]({PAGES_BASE}/)",
        f"- **Recommended entry / 推荐起点：** [AI Agent Engineering 四层对比：Prompt - Context - Harness - Loop]({PAGES_BASE}/ai-tools-workflows/20260612-prompt-context-harness-loop.html)",
        f"- **RSS & AI Directory / 订阅与机器索引：** [`feed.xml`]({PAGES_BASE}/feed.xml) · [`llms.txt`]({PAGES_BASE}/llms.txt) · [`sitemap.xml`]({PAGES_BASE}/sitemap.xml)",
        f"- **Ecosystem / 延伸生态：** [zturnsgo.com]({SITE_URL}) · [Agent-Toolforge]({TOOLFORGE_URL}) · Contact: `{CONTACT_EMAIL}`",
        "",
        f"**{total} reports / {total} 份报告，{len(categories)} 个分类（更新至 {latest_date}）。** Stars (3–5) indicate author-estimated reusability for general readers.",
        "",
        "## Quickstart & Local Preview / 本地预览与校验",
        "",
        "```bash",
        f"git clone {REPO_URL}.git",
        f"cd {REPO_NAME}",
        "python3 -m http.server 8000",
        "```",
        "",
        "Then open `http://127.0.0.1:8000/` in your browser. To rebuild or verify site outputs and run automated checks:",
        "",
        "```bash",
        "PYTHONDONTWRITEBYTECODE=1 python3 scripts/build_site.py --check",
        "PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_*.py' -v",
        "```",
        "",
        "## Directory Structure / 目录结构",
        "",
        "| Path | Reports | Topic / 主题 |",
        "| --- | :---: | --- |",
        "| [`index.html`](index.html) | — | Searchable static publication hub / 可检索静态研究首页 |",
    ]

    for c in categories:
        cnt = len(by_cat[c["slug"]])
        lines.append(f"| [`{c['slug']}/`]({c['slug']}/) | {cnt} | {c['en']} / {c['zh']} |")

    lines.extend(
        [
            "| [`assets/`](assets/) | — | Shared CSS/JS, `catalog.json`, SVG icon & extracted images |",
            "| [`scripts/build_site.py`](scripts/build_site.py) | — | Zero-dependency stdlib static site generator (`--check` supported) |",
            "| [`tests/test_gallery.py`](tests/test_gallery.py) | — | Automated integrity, privacy, SEO & a11y verification suite |",
            "| [`llms.txt`](llms.txt) / [`feed.xml`](feed.xml) / [`sitemap.xml`](sitemap.xml) | — | GEO/AI directory, RSS 2.0 feed & XML sitemap |",
            "",
        ]
    )

    for c in categories:
        cat_essays = sorted(
            by_cat[c["slug"]],
            key=lambda x: (x["date"], x["stars"], x["path"]),
            reverse=True,
        )
        lines.append(f"## {c['en']} / {c['zh']}")
        lines.append("")
        lines.append("| Date | Page | ★ |")
        lines.append("|---|---|---|")
        for e in cat_essays:
            safe_title = e["title"].replace("|", "\\|")
            lines.append(f"| {e['date']} | [{safe_title}]({e['path']}) | {'★' * e['stars']} |")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_sitemap(essays: list[dict[str, Any]], latest_date: str) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        "  <url>",
        f"    <loc>{xml_escape(PAGES_BASE + '/')}</loc>",
        f"    <lastmod>{latest_date}</lastmod>",
        "    <priority>1.0</priority>",
        "  </url>",
    ]
    for e in essays:
        prio = "0.9" if e["stars"] == 5 else ("0.8" if e["stars"] == 4 else "0.7")
        lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(e['url'])}</loc>",
                f"    <lastmod>{e['date']}</lastmod>",
                f"    <priority>{prio}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def render_robots_txt() -> str:
    return (
        "# AI Research Gallery robots.txt\n"
        f"# Structured AI/GEO directory: {PAGES_BASE}/llms.txt\n"
        "User-agent: *\n"
        "Allow: /\n\n"
        f"Sitemap: {PAGES_BASE}/sitemap.xml\n"
    )


def render_llms_txt(
    essays: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    latest_date: str,
) -> str:
    by_cat: dict[str, list[dict[str, Any]]] = {c["slug"]: [] for c in categories}
    for e in essays:
        by_cat[e["category"]].append(e)

    lines = [
        f"# {SITE_TITLE}",
        "",
        f"> A curated static library of {len(essays)} evidence-checked AI research reports, technical guides, business-model teardowns, and interactive visualizations (updated {latest_date}).",
        "",
        "## Core Links",
        "",
        f"- [Publication Home]({PAGES_BASE}/): Searchable index of all {len(essays)} research pages across {len(categories)} categories.",
        f"- [RSS 2.0 Feed]({PAGES_BASE}/feed.xml): Chronological syndication feed of research reports.",
        f"- [XML Sitemap]({PAGES_BASE}/sitemap.xml): Canonical URL map for crawlers.",
        f"- [GitHub Repository]({REPO_URL}): Open-source MIT static archive.",
        f"- [zturnsgo.com]({SITE_URL}): Author's main publication and solo-builder hub.",
        f"- [Agent-Toolforge]({TOOLFORGE_URL}): Open-source AI agent engineering toolkit.",
        "",
    ]

    for c in categories:
        cat_essays = sorted(
            by_cat[c["slug"]],
            key=lambda x: (x["date"], x["stars"], x["path"]),
            reverse=True,
        )
        lines.append(f"## {c['en']} / {c['zh']} ({len(cat_essays)})")
        lines.append("")
        for e in cat_essays:
            stars_txt = "★" * e["stars"]
            lines.append(
                f"- [{e['title']}]({e['url']}): {e['date']} | {stars_txt} | {e['description']}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def date_to_rfc2822(date_str: str) -> str:
    d = dt.datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    return email.utils.format_datetime(d)


def render_feed_xml(essays: list[dict[str, Any]], latest_date: str) -> str:
    last_build = date_to_rfc2822(latest_date)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{xml_escape(SITE_TITLE)}</title>",
        f"    <link>{xml_escape(PAGES_BASE + '/')}</link>",
        f"    <description>{xml_escape(f'{len(essays)} 篇经证据核查的 AI 深度研究报告与交互可视化索引（zturnsgo.com 生态）')}</description>",
        "    <language>zh-CN</language>",
        f"    <lastBuildDate>{last_build}</lastBuildDate>",
        f'    <atom:link href="{xml_escape(PAGES_BASE + "/feed.xml")}" rel="self" type="application/rss+xml"/>',
    ]
    for e in essays:
        pub_date = date_to_rfc2822(e["date"])
        lines.extend(
            [
                "    <item>",
                f"      <title>{xml_escape(e['title'])}</title>",
                f"      <link>{xml_escape(e['url'])}</link>",
                f'      <guid isPermaLink="true">{xml_escape(e["url"])}</guid>',
                f"      <pubDate>{pub_date}</pubDate>",
                f"      <category>{xml_escape(e['categoryZh'])}</category>",
                f"      <description>{xml_escape(e['description'])}</description>",
                "    </item>",
            ]
        )
    lines.extend(["  </channel>", "</rss>"])
    return "\n".join(lines) + "\n"


def run_build(check_only: bool = False) -> int:
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    categories: list[dict[str, Any]] = meta["categories"]
    ratings: dict[str, int] = meta["ratings"]
    cat_map = {c["slug"]: c for c in categories}

    essays: list[dict[str, Any]] = []
    planned_writes: dict[Path, str] = {}

    for c in categories:
        cat_dir = ROOT / c["slug"]
        if not cat_dir.is_dir():
            raise FileNotFoundError(f"Missing category directory: {cat_dir}")
        for html_file in sorted(cat_dir.glob("*.html")):
            rel = html_file.relative_to(ROOT).as_posix()
            stars = int(ratings.get(rel, 3))
            rec, has_desc, has_icon = extract_essay_metadata(html_file, c, stars)
            essays.append(rec)
            raw = html_file.read_text(encoding="utf-8")
            updated = build_essay_updated_html(raw, rec, has_desc, has_icon)
            if updated != raw:
                planned_writes[html_file] = updated

    essays.sort(key=lambda x: (x["date"], x["stars"], x["path"]), reverse=True)
    latest_date = max(e["date"] for e in essays)

    cat_counts: dict[str, int] = {}
    for e in essays:
        cat_counts[e["category"]] = cat_counts.get(e["category"], 0) + 1

    catalog_payload = {
        "siteTitle": SITE_TITLE,
        "pagesBase": PAGES_BASE,
        "repoUrl": REPO_URL,
        "siteUrl": SITE_URL,
        "toolforgeUrl": TOOLFORGE_URL,
        "updated": latest_date,
        "totalEssays": len(essays),
        "categories": [
            {
                "slug": c["slug"],
                "en": c["en"],
                "zh": c["zh"],
                "desc": c["desc"],
                "count": cat_counts.get(c["slug"], 0),
            }
            for c in categories
        ],
        "essays": essays,
    }

    generated_targets: dict[Path, str] = {
        ROOT / "assets" / "catalog.json": json.dumps(
            catalog_payload, ensure_ascii=False, indent=2
        )
        + "\n",
        ROOT / "index.html": render_index_html(essays, categories, latest_date),
        ROOT / "404.html": render_404_html(),
        ROOT / "README.md": render_readme(essays, categories, latest_date),
        ROOT / "sitemap.xml": render_sitemap(essays, latest_date),
        ROOT / "robots.txt": render_robots_txt(),
        ROOT / "llms.txt": render_llms_txt(essays, categories, latest_date),
        ROOT / "feed.xml": render_feed_xml(essays, latest_date),
    }

    for path, content in generated_targets.items():
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            planned_writes[path] = content

    if check_only:
        if planned_writes:
            print(f"DRIFT DETECTED: {len(planned_writes)} file(s) out of sync:", file=sys.stderr)
            for p in sorted(planned_writes):
                print(f"  - {p.relative_to(ROOT).as_posix()}", file=sys.stderr)
            return 1
        print(f"OK: {len(essays)} essays and all generated site files are up-to-date.")
        return 0

    for path, content in sorted(planned_writes.items()):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    print(
        f"Built {SITE_TITLE}: {len(essays)} essays across {len(cat_map)} categories; "
        f"updated {len(planned_writes)} file(s)."
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Build AI Research Gallery static site.")
    ap.add_argument(
        "--check",
        action="store_true",
        help="Verify generated files are up-to-date without modifying disk.",
    )
    args = ap.parse_args()
    return run_build(check_only=args.check)


if __name__ == "__main__":
    raise SystemExit(main())
