#!/usr/bin/env python3
"""Scrape Luma event attendees and social links, then match to LinkedIn connections."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from networker.identity import normalize_text, normalize_url
from networker.io import load_rows, write_rows

SOCIAL_HINTS = ("linkedin.com", "x.com", "twitter.com", "github.com")
ATTENDEE_HINTS = ("attendee", "guest", "participant", "rsvp", "going")
NON_PERSON_NAME_PATTERNS = (
    "sign in",
    "explore events",
    "host your event",
    "location",
    "contact the host",
    "report event",
    "youre in",
    "you're in",
    "get ready for the event",
    "about event",
    "add to calendar",
    "invite a friend",
    "map data",
    "view larger map",
    "report a map error",
    "zoom in",
    "zoom out",
    "keyboard shortcuts",
    "move left",
    "move right",
    "move up",
    "move down",
)


def _iter_nodes(obj):
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def _extract_urls(value) -> list[str]:
    out: list[str] = []
    stack = [value]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            text = cur.strip()
            if text.startswith("http://") or text.startswith("https://"):
                out.append(text)
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return out


def _pick_name(node: dict) -> str:
    preferred_keys = (
        "name",
        "full_name",
        "fullname",
        "display_name",
        "displayName",
        "speaker_name",
        "title",
    )
    for key in preferred_keys:
        v = node.get(key)
        if isinstance(v, str):
            t = v.strip()
            if t and "http" not in t.lower() and len(t) <= 120:
                return t

    first = node.get("first_name") or node.get("firstName") or ""
    last = node.get("last_name") or node.get("lastName") or ""
    full = f"{str(first).strip()} {str(last).strip()}".strip()
    return full


def _extract_attendees_from_json(payload, source_url: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    source_lower = source_url.lower()
    source_has_hint = any(h in source_lower for h in ATTENDEE_HINTS)

    for node in _iter_nodes(payload):
        keys_lower = [str(k).lower() for k in node.keys()]
        node_has_hint = any(any(h in k for h in ATTENDEE_HINTS) for k in keys_lower)
        personish_key = any(
            k in keys_lower
            for k in (
                "first_name",
                "last_name",
                "firstname",
                "lastname",
                "display_name",
                "displayname",
                "avatar_url",
                "profile_image",
                "profile_image_url",
                "username",
                "user_id",
                "id",
            )
        )

        name = _pick_name(node)
        urls = [normalize_url(u) for u in _extract_urls(node) if normalize_url(u)]
        handle_candidates: list[str] = []
        linkedin_handle = str(node.get("linkedin_handle") or node.get("linkedinHandle") or "").strip()
        twitter_handle = str(node.get("twitter_handle") or node.get("twitterHandle") or "").strip()
        instagram_handle = str(node.get("instagram_handle") or node.get("instagramHandle") or "").strip()
        tiktok_handle = str(node.get("tiktok_handle") or node.get("tiktokHandle") or "").strip()
        youtube_handle = str(node.get("youtube_handle") or node.get("youtubeHandle") or "").strip()
        username = str(node.get("username") or "").strip()
        website = str(node.get("website") or "").strip()
        if linkedin_handle:
            if linkedin_handle.startswith("/in/"):
                handle_candidates.append(f"https://www.linkedin.com{linkedin_handle}")
            elif "linkedin.com" in linkedin_handle.lower():
                handle_candidates.append(linkedin_handle)
        if twitter_handle:
            h = twitter_handle.lstrip("@")
            if h:
                handle_candidates.append(f"https://x.com/{h}")
        if instagram_handle:
            h = instagram_handle.lstrip("@")
            if h:
                handle_candidates.append(f"https://www.instagram.com/{h}")
        if tiktok_handle:
            h = tiktok_handle.lstrip("@")
            if h:
                handle_candidates.append(f"https://www.tiktok.com/@{h}")
        if youtube_handle:
            h = youtube_handle.lstrip("@")
            if h:
                handle_candidates.append(f"https://www.youtube.com/@{h}")
        if username:
            h = username.lstrip("@")
            if h:
                handle_candidates.append(f"https://luma.com/{h}")
        if website:
            handle_candidates.append(website)
        for h in handle_candidates:
            nh = normalize_url(h)
            if nh:
                urls.append(nh)

        dedup_urls: list[str] = []
        seen_u: set[str] = set()
        for u in urls:
            if u in seen_u:
                continue
            seen_u.add(u)
            dedup_urls.append(u)
        urls = dedup_urls
        social_urls = [u for u in urls if any(h in u.lower() for h in SOCIAL_HINTS)]
        linkedin = next((u for u in urls if "linkedin.com/in/" in u.lower()), "")
        luma_profile = next((u for u in urls if "luma.com" in u.lower() and "/event/" not in u.lower()), "")

        if not name and not linkedin and not luma_profile:
            continue
        # Keep rows when the source or node hints at attendees OR the row is clearly person-like.
        if not source_has_hint and not node_has_hint and not linkedin and not personish_key:
            continue

        key = f"{normalize_text(name)}|{linkedin}|{luma_profile}"
        if key in seen:
            continue
        seen.add(key)

        rows.append(
            {
                "attendee_name": name,
                "attendee_luma_profile_url": luma_profile,
                "linkedin_url": linkedin,
                "social_urls": social_urls or urls,
            }
        )
    return rows


def _extract_attendees_from_bootstrap_scripts(page) -> tuple[list[dict[str, object]], int]:
    scripts = page.evaluate(
        """() => {
            const out = [];
            const nodes = Array.from(document.querySelectorAll('script'));
            for (const s of nodes) {
                const id = (s.id || '').toLowerCase();
                const type = (s.type || '').toLowerCase();
                const txt = (s.textContent || '').trim();
                if (!txt || txt.length < 20) continue;
                const hinted = /attendee|guest|participant|rsvp|going|__next_data__/i.test(id + ' ' + type + ' ' + txt.slice(0, 600));
                if (!hinted) continue;
                if (txt.length > 4_000_000) continue;
                out.push(txt);
            }
            return out;
        }"""
    )
    rows: list[dict[str, object]] = []
    max_guest_count = 0
    for raw in scripts or []:
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        for node in _iter_nodes(payload):
            gc = node.get("guest_count")
            if isinstance(gc, int) and gc > max_guest_count:
                max_guest_count = gc
        rows.extend(_extract_attendees_from_json(payload, source_url="bootstrap_script"))
    return rows, max_guest_count


def _load_backend(backend: str):
    if backend == "patchright":
        try:
            from patchright.sync_api import sync_playwright  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SystemExit(
                "Patchright backend selected but import failed. Install patchright first."
            ) from exc
        return sync_playwright

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "Playwright backend selected but import failed. Install playwright first."
        ) from exc
    return sync_playwright


def _collect_attendees_raw(page):
    return page.evaluate(
        """() => {
            const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
            const out = [];
            const rows = new Set();
            const overlayRoots = Array.from(
                document.querySelectorAll(
                    '[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]'
                )
            ).filter((el) => el instanceof HTMLElement && el.offsetParent !== null);
            const roots = overlayRoots.length > 0 ? overlayRoots : [];
            if (roots.length === 0) return out;

            // Primary path: rows that expose a LinkedIn profile link.
            for (const root of roots) {
              for (const a of root.querySelectorAll("a[href*='linkedin.com/in/']")) {
                const row = a.closest('li, article, tr, [role="listitem"], div') || a;
                rows.add(row);
              }
            }
            // Wider social footprint for pages that only expose X/GitHub/website.
            for (const root of roots) {
              for (const a of root.querySelectorAll("a[href*='x.com/'], a[href*='twitter.com/'], a[href*='github.com/']")) {
                const row = a.closest('li, article, tr, [role="listitem"], div') || a;
                rows.add(row);
              }
            }

            // Fallback path: attendee-like rows under sections labeled Attendees.
            for (const root of roots) {
              for (const el of root.querySelectorAll('section, div, aside')) {
                const sectionText = clean(el.innerText || '').toLowerCase();
                if (!sectionText || (!sectionText.includes('attendees') && !sectionText.includes('going') && !sectionText.includes('participants'))) continue;
                for (const row of el.querySelectorAll('li, article, tr, [role="listitem"], div')) {
                    const links = row.querySelectorAll('a[href]');
                    if (links.length === 0) continue;
                    const text = clean(row.innerText || '');
                    if (!text) continue;
                    rows.add(row);
                }
              }
            }
            // Generic modal row fallback: many Luma attendee modals render rows with avatar + text but no social links.
            for (const root of roots) {
              for (const row of root.querySelectorAll('li, [role="listitem"], article, tr, div, button, a')) {
                const text = clean(row.innerText || '');
                if (!text) continue;
                if (text.length > 180) continue;
                const hasAvatar = !!row.querySelector('img');
                const hasLinks = row.querySelectorAll('a[href]').length > 0;
                const lineCount = text.split(/\\n+/).filter(Boolean).length;
                if (!hasAvatar && !hasLinks && lineCount < 1) continue;
                rows.add(row);
              }
            }

            for (const row of rows) {
                const links = Array.from(row.querySelectorAll('a[href]'));
                const dataLinks = [];
                const attrs = ['data-href', 'data-url', 'href'];
                for (const attr of attrs) {
                    const v = row.getAttribute ? row.getAttribute(attr) : '';
                    if (v) dataLinks.push(v);
                }

                const social = [];
                let linkedin = '';
                let lumaProfile = '';
                const hrefs = [];
                for (const a of links) {
                    const href = a.href || a.getAttribute('href') || '';
                    if (!href) continue;
                    hrefs.push(href);
                }
                for (const href of dataLinks) hrefs.push(href);

                for (const href of hrefs) {
                    social.push(href);
                    if (!linkedin && /linkedin\.com\/in\//i.test(href)) linkedin = href;
                    if (!lumaProfile && /luma\.com\//i.test(href) && !/\?tk=/i.test(href) && (/\/user\/|\/usr-|\/@/i.test(href))) lumaProfile = href;
                }

                let name = '';
                const nameCandidates = [
                    row.querySelector('h1, h2, h3, h4, strong, b'),
                    row.querySelector('[data-testid*="name"]'),
                    row.querySelector('a[href^="/"], a[href*="luma.com"]'),
                ].filter(Boolean);

                for (const n of nameCandidates) {
                    const t = clean(n.textContent || '');
                    if (t && !/^attendees?$/i.test(t) && !/^linkedin$/i.test(t)) {
                        name = t;
                        break;
                    }
                }

                if (!name) {
                    const parts = clean(row.innerText || '').split(/\\n+/).map(clean).filter(Boolean);
                    for (const part of parts) {
                        if (/linkedin\.com|https?:\/\//i.test(part)) continue;
                        if (/^attendees?$/i.test(part) || /^participants?$/i.test(part) || /^going$/i.test(part)) continue;
                        if (/^you('|’)re in$/i.test(part) || /^get ready for the event$/i.test(part)) continue;
                        if (part.length < 2 || part.length > 120) continue;
                        name = part;
                        break;
                    }
                }
                if (!name) continue;
                if (/^attendees?$/i.test(name) || /^participants?$/i.test(name) || /^going$/i.test(name)) continue;

                out.push({
                    attendee_name: name,
                    attendee_luma_profile_url: lumaProfile,
                    linkedin_url: linkedin,
                    social_urls: Array.from(new Set(social)),
                });
            }

            return out;
        }"""
    )


def _collect_social_fallback(page):
    return page.evaluate(
        """() => {
            const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
            const out = [];
            const socialAnchors = Array.from(
                document.querySelectorAll(
                    "a[href*='linkedin.com/in/'], a[href*='x.com/'], a[href*='twitter.com/'], a[href*='github.com/']"
                )
            );
            for (const a of socialAnchors) {
                const href = a.href || '';
                const row = a.closest('li, article, tr, [role=\"listitem\"], section, div') || a;
                const links = Array.from(row.querySelectorAll('a[href]')).map((x) => x.href || '').filter(Boolean);

                let name = '';
                const cand = [
                    row.querySelector('h1, h2, h3, h4, strong, b'),
                    row.querySelector('[data-testid*=\"name\"]'),
                    row.querySelector(\"a[href*='luma.com'], a[href^='/']\"),
                ].filter(Boolean);
                for (const n of cand) {
                    const t = clean(n.textContent || '');
                    if (t && !/^attendees?$/i.test(t) && !/^participants?$/i.test(t) && !/^going$/i.test(t)) {
                        name = t;
                        break;
                    }
                }
                if (!name) {
                    const lines = clean(row.innerText || '').split(/\\n+/).map(clean).filter(Boolean);
                    for (const line of lines) {
                        if (/https?:\\/\\//i.test(line)) continue;
                        if (/linkedin|github|twitter|x\\.com/i.test(line)) continue;
                        if (/^attendees?$/i.test(line) || /^participants?$/i.test(line) || /^going$/i.test(line)) continue;
                        name = line;
                        break;
                    }
                }
                out.push({
                    attendee_name: name,
                    attendee_luma_profile_url: '',
                    linkedin_url: /linkedin\\.com\\/in\\//i.test(href) ? href : '',
                    social_urls: Array.from(new Set(links)),
                });
            }
            return out;
        }"""
    )


def _collect_names_from_dialog(page):
    return page.evaluate(
        """() => {
            const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
            const banned = [
              /^attendees?$/i, /^participants?$/i, /^going$/i, /^sign in$/i, /^you('|’)re in$/i,
              /^add to calendar$/i, /^invite a friend$/i, /^about event$/i, /^report event$/i
            ];
            const roots = Array.from(
                document.querySelectorAll(
                    '[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]'
                )
            ).filter((el) => el instanceof HTMLElement && el.offsetParent !== null);
            const out = [];
            const seen = new Set();
            for (const root of roots) {
                const candidates = Array.from(root.querySelectorAll('li, [role="listitem"], article, tr, div, button, a'));
                for (const row of candidates) {
                    const text = clean(row.innerText || '');
                    if (!text || text.length < 2 || text.length > 120) continue;
                    const lines = text.split(/\\n+/).map(clean).filter(Boolean);
                    let name = '';
                    for (const ln of lines) {
                        if (ln.length < 2 || ln.length > 80) continue;
                        if (/[0-9]/.test(ln)) continue;
                        if (ln.includes('http://') || ln.includes('https://')) continue;
                        if (banned.some((r) => r.test(ln))) continue;
                        // prefer 2-5 words for person names
                        const words = ln.split(' ').filter(Boolean);
                        if (words.length < 2 || words.length > 5) continue;
                        name = ln;
                        break;
                    }
                    if (!name) continue;

                    let lumaProfile = '';
                    const links = Array.from(row.querySelectorAll('a[href]'));
                    for (const a of links) {
                        const h = a.href || a.getAttribute('href') || '';
                        if (!h) continue;
                        if (/luma\\.com/i.test(h) && (/\\/user\\/|\\/usr-|\\/@/i.test(h))) {
                            lumaProfile = h;
                            break;
                        }
                    }
                    const key = `${name.toLowerCase()}|${lumaProfile}`;
                    if (seen.has(key)) continue;
                    seen.add(key);
                    out.push({
                        attendee_name: name,
                        attendee_luma_profile_url: lumaProfile,
                        linkedin_url: '',
                        social_urls: [],
                    });
                }
            }
            return out;
        }"""
    )


def _collect_names_generic(target):
    return target.evaluate(
        """() => {
            const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
            const out = [];
            const seen = new Set();
            const rows = Array.from(document.querySelectorAll('li, [role="listitem"], article, tr, div, a, button'));
            for (const row of rows) {
                const text = clean(row.innerText || '');
                if (!text || text.length > 140) continue;
                const lines = text.split(/\\n+/).map(clean).filter(Boolean);
                let name = '';
                for (const ln of lines) {
                    if (ln.length < 2 || ln.length > 80) continue;
                    if (/[0-9]/.test(ln)) continue;
                    if (/^attendees?$/i.test(ln) || /^participants?$/i.test(ln) || /^going$/i.test(ln)) continue;
                    const words = ln.split(' ').filter(Boolean);
                    if (words.length < 2 || words.length > 6) continue;
                    name = ln;
                    break;
                }
                if (!name) continue;

                let lumaProfile = '';
                let linkedin = '';
                const links = Array.from(row.querySelectorAll('a[href]'));
                const social = [];
                for (const a of links) {
                    const href = a.href || a.getAttribute('href') || '';
                    if (!href) continue;
                    social.push(href);
                    if (!lumaProfile && /luma\\.com/i.test(href) && (/\\/user\\/|\\/usr-|\\/@/i.test(href))) lumaProfile = href;
                    if (!linkedin && /linkedin\\.com\\/in\\//i.test(href)) linkedin = href;
                }
                const key = `${name.toLowerCase()}|${lumaProfile}|${linkedin}`;
                if (seen.has(key)) continue;
                seen.add(key);
                out.push({
                    attendee_name: name,
                    attendee_luma_profile_url: lumaProfile,
                    linkedin_url: linkedin,
                    social_urls: Array.from(new Set(social)),
                });
            }
            return out;
        }"""
    )


def _write_debug_dump(page, debug_dir: Path) -> None:
    debug_dir.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(debug_dir / "event_page.png"), full_page=True)
    except Exception:
        pass
    try:
        frames = [{"name": f.name, "url": f.url} for f in page.frames]
        (debug_dir / "frames.json").write_text(json.dumps(frames, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    try:
        html = page.content()
        (debug_dir / "event_page.html").write_text(html, encoding="utf-8")
    except Exception:
        pass
    try:
        modal_text = page.evaluate(
            """() => {
                const roots = Array.from(
                    document.querySelectorAll(
                        '[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]'
                    )
                ).filter((el) => el instanceof HTMLElement && el.offsetParent !== null);
                return roots.map((r) => (r.innerText || '').trim()).join('\\n\\n---\\n\\n');
            }"""
        )
        (debug_dir / "modal_text.txt").write_text(modal_text or "", encoding="utf-8")
    except Exception:
        pass
    try:
        candidates = page.evaluate(
            """() => {
                const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
                const roots = Array.from(
                    document.querySelectorAll(
                        '[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]'
                    )
                ).filter((el) => el instanceof HTMLElement && el.offsetParent !== null);
                const out = [];
                for (const root of roots) {
                    for (const el of root.querySelectorAll('li, [role="listitem"], article, tr, div, button, a, span, p')) {
                        const t = clean(el.innerText || '');
                        if (!t) continue;
                        if (t.length > 140) continue;
                        const links = Array.from(el.querySelectorAll('a[href]')).map((a) => a.href || a.getAttribute('href') || '').filter(Boolean);
                        out.push({
                            tag: (el.tagName || '').toLowerCase(),
                            cls: (el.className || '').toString().slice(0, 200),
                            text: t,
                            links: links.slice(0, 5),
                        });
                    }
                }
                return out.slice(0, 5000);
            }"""
        )
        (debug_dir / "modal_candidates.json").write_text(json.dumps(candidates or [], ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _is_attendees_overlay_visible(page) -> bool:
    try:
        if page.locator('[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]').count() > 0:
            return True
    except Exception:
        pass
    try:
        return bool(
            page.evaluate(
                """() => {
                    const all = Array.from(document.querySelectorAll('section, div'));
                    for (const el of all) {
                        if (!(el instanceof HTMLElement)) continue;
                        if (el.offsetParent === null) continue;
                        const txt = (el.innerText || '').toLowerCase();
                        if (!txt.includes('attendees') && !txt.includes('going') && !txt.includes('participants')) continue;
                        if (el.querySelectorAll('a[href]').length >= 10) return true;
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


def _click_going_block(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => {
                    const patterns = [/\\b\\d+\\s+going\\b/i, /and\\s+\\d+\\s+others/i, /\\bgoing\\b/i];
                    const nodes = Array.from(document.querySelectorAll('div, span, p, a, button'));
                    for (const n of nodes) {
                        const text = (n.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (!text || text.length > 180) continue;
                        if (!patterns.some((p) => p.test(text))) continue;

                        let target = n;
                        for (let i = 0; i < 6 && target.parentElement; i++) {
                            const parent = target.parentElement;
                            const style = window.getComputedStyle(parent);
                            if (parent.tagName === 'BUTTON' || parent.tagName === 'A' || parent.getAttribute('role') === 'button') {
                                target = parent;
                                break;
                            }
                            if (style.cursor === 'pointer' || parent.onclick) {
                                target = parent;
                                break;
                            }
                            target = parent;
                        }
                        if (!(target instanceof HTMLElement)) continue;
                        const r = target.getBoundingClientRect();
                        if (r.width < 12 || r.height < 12) continue;
                        target.click();
                        target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 }));
                        target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 }));
                        target.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 }));
                        return true;
                    }
                    return false;
                }"""
            )
        )
    except Exception:
        return False


def _open_attendees_if_needed(page) -> bool:
    selectors = [
        "button:has-text('Attendees')",
        "a:has-text('Attendees')",
        "button:has-text('attendees')",
        "a:has-text('attendees')",
        "button:has-text('View all attendees')",
        "a:has-text('View all attendees')",
        "button:has-text('See all attendees')",
        "a:has-text('See all attendees')",
        "button:has-text('Going')",
        "a:has-text('Going')",
        "button:has-text('Participants')",
        "a:has-text('Participants')",
    ]
    for selector in selectors:
        try:
            loc = page.locator(selector)
            if loc.count() > 0:
                loc.first.click(timeout=2500)
                page.wait_for_timeout(1200)
                if _is_attendees_overlay_visible(page):
                    return True
                return True
        except Exception:
            continue

    # Luma common pattern: click the "449 Going" or "X others" text row.
    text_patterns = [
        re.compile(r"^\s*\d+\s+going\s*$", re.IGNORECASE),
        re.compile(r"and\s+\d+\s+others", re.IGNORECASE),
        re.compile(r"^\s*going\s*$", re.IGNORECASE),
    ]
    for pattern in text_patterns:
        try:
            loc = page.get_by_text(pattern)
            if loc.count() > 0:
                loc.first.click(timeout=3000)
                page.wait_for_timeout(1200)
                if _is_attendees_overlay_visible(page):
                    return True
                return True
        except Exception:
            continue
    # Final fallback using text regex click.
    clicked = page.evaluate(
        """() => {
            const patterns = [
                /view\\s+all\\s+attendees?/i,
                /see\\s+all\\s+attendees?/i,
                /show\\s+all\\s+attendees?/i,
                /^attendees?$/i,
                /^going$/i,
                /^participants?$/i
            ];
            const nodes = Array.from(document.querySelectorAll('button, a, div[role=\"button\"], span'));
            for (const n of nodes) {
                const t = (n.textContent || '').replace(/\\s+/g, ' ').trim();
                if (!t) continue;
                if (!patterns.some((p) => p.test(t))) continue;
                const target = n.closest('button, a, div[role=\"button\"]') || n;
                if (target instanceof HTMLElement) {
                    target.click();
                    return true;
                }
            }
            return false;
        }"""
    )
    if clicked:
        page.wait_for_timeout(1200)
        if _is_attendees_overlay_visible(page):
            return True
        return True
    return False


def _scroll_to_load(page, rounds: int, max_attendees: int) -> None:
    stable_rounds = 0
    prev_count = 0

    for _ in range(rounds):
        current = len(_collect_attendees_raw(page))
        frame_current = 0
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            try:
                frame_current += len(_collect_names_generic(frame) or [])
            except Exception:
                continue
        current += frame_current
        if max_attendees > 0 and current >= max_attendees:
            return

        if current <= prev_count:
            stable_rounds += 1
        else:
            stable_rounds = 0

        if stable_rounds >= 4:
            return

        prev_count = current
        for frame in page.frames:
            try:
                frame.evaluate(
                    """() => {
                        const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [aria-modal="true"], [data-state="open"], [class*="modal"], [class*="dialog"]'));
                        let scrolled = false;
                        for (const d of dialogs) {
                            const scrollers = Array.from(d.querySelectorAll('div, ul, section, main'));
                            for (const s of scrollers) {
                                if (s.scrollHeight > s.clientHeight + 50) {
                                    s.scrollTo({ top: s.scrollHeight, behavior: 'instant' });
                                    scrolled = true;
                                }
                            }
                        }
                        if (!scrolled) {
                            for (const s of Array.from(document.querySelectorAll('div, ul, section, main'))) {
                                if (s.scrollHeight > s.clientHeight + 80) {
                                    s.scrollTo({ top: s.scrollHeight, behavior: 'instant' });
                                    scrolled = true;
                                }
                            }
                        }
                        if (!scrolled) {
                            window.scrollTo(0, document.body.scrollHeight);
                        }
                    }"""
                )
            except Exception:
                continue
        page.wait_for_timeout(1200)


def _classify_links(social_urls: list[str]) -> tuple[str, str, str, str]:
    linkedin = ""
    x_url = ""
    github = ""
    websites: list[str] = []
    for raw in social_urls:
        u = normalize_url(raw)
        if not u:
            continue
        host = urlparse(u).netloc.lower()
        if "linkedin.com" in host and "/in/" in u.lower():
            if not linkedin:
                linkedin = u
            continue
        if host in {"x.com", "twitter.com", "www.x.com", "www.twitter.com"}:
            if not x_url:
                x_url = u
            continue
        if "github.com" in host:
            if not github:
                github = u
            continue
        if "luma.com" in host:
            continue
        websites.append(u)

    deduped_websites: list[str] = []
    seen = set()
    for w in websites:
        if w in seen:
            continue
        seen.add(w)
        deduped_websites.append(w)
    return linkedin, x_url, github, ";".join(deduped_websites)


def _enrich_rows_from_luma_profiles(context, rows: list[dict[str, object]], max_profile_scrapes: int) -> None:
    profile_to_indexes: dict[str, list[int]] = defaultdict(list)
    for idx, row in enumerate(rows):
        profile = normalize_url(str(row.get("attendee_luma_profile_url") or ""))
        if not profile:
            continue
        lower = profile.lower()
        if "luma.com" not in lower:
            continue
        if "/user/" not in lower and "/usr-" not in lower and "/@" not in lower:
            continue
        profile_to_indexes[profile].append(idx)

    if not profile_to_indexes:
        return

    targets = list(profile_to_indexes.keys())[: max(0, max_profile_scrapes)]
    for profile_url in targets:
        page = context.new_page()
        try:
            page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(900)
            links = page.evaluate(
                """() => {
                    const vals = new Set();
                    for (const a of document.querySelectorAll('a[href]')) {
                        const h = a.href || a.getAttribute('href') || '';
                        if (!h) continue;
                        vals.add(h);
                    }
                    return Array.from(vals);
                }"""
            )
        except Exception:
            links = []
        finally:
            page.close()

        cleaned = [normalize_url(str(u)) for u in (links or []) if normalize_url(str(u))]
        external = [u for u in cleaned if "luma.com" not in u.lower()]
        linkedin = next((u for u in cleaned if "linkedin.com/in/" in u.lower()), "")
        for idx in profile_to_indexes.get(profile_url, []):
            row = rows[idx]
            existing = [normalize_url(str(u)) for u in (row.get("social_urls") or []) if normalize_url(str(u))]
            merged: list[str] = []
            seen = set()
            for u in existing + external:
                if u in seen:
                    continue
                seen.add(u)
                merged.append(u)
            row["social_urls"] = merged
            if linkedin and not str(row.get("linkedin_url") or "").strip():
                row["linkedin_url"] = linkedin


def _looks_like_person(name: str, linkedin: str, luma_profile: str, social_urls: list[str]) -> bool:
    if linkedin:
        return True
    luma = (luma_profile or "").lower()
    if "/user/" in luma or "/usr-" in luma:
        return True
    nm = normalize_text(name)
    if not nm:
        return False
    if any(bad in nm for bad in NON_PERSON_NAME_PATTERNS):
        return False
    if any(ch.isdigit() for ch in nm):
        return False
    words = [w for w in nm.split() if w]
    if len(words) < 2:
        return False
    if len(words) > 5:
        return False
    if len(social_urls) > 0:
        return True
    # Accept name-only rows from attendee modal when they look like person names.
    return True


def _read_connections(connections_csv: Path) -> list[dict[str, str]]:
    rows = load_rows(connections_csv, required_columns=["First Name", "Last Name", "URL"])
    if rows:
        out = []
        for row in rows:
            full_name = (f"{(row.get('First Name') or '').strip()} {(row.get('Last Name') or '').strip()}").strip()
            out.append(
                {
                    "full_name": full_name,
                    "profile_url": (row.get("URL") or "").strip(),
                    "company": (row.get("Company") or "").strip(),
                    "position": (row.get("Position") or "").strip(),
                    "connected_on": (row.get("Connected On") or "").strip(),
                }
            )
        return out

    return []


def _build_connection_maps(connections: list[dict[str, str]]):
    by_url: dict[str, dict[str, str]] = {}
    by_name: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in connections:
        url = normalize_url(row.get("profile_url", ""))
        if url:
            by_url[url] = row
        name_key = normalize_text(row.get("full_name", ""))
        if name_key:
            by_name[name_key].append(row)
    return by_url, by_name


def scrape_event_attendees(
    event_url: str,
    output_csv: Path,
    connections_csv: Path | None,
    backend: str,
    headless: bool,
    max_attendees: int,
    scroll_rounds: int,
    storage_state: Path | None,
    max_profile_scrapes: int,
    debug_dump_dir: Path | None,
) -> tuple[int, int]:
    sync_playwright = _load_backend(backend)

    connection_by_url: dict[str, dict[str, str]] = {}
    connection_by_name: dict[str, list[dict[str, str]]] = {}
    if connections_csv and connections_csv.exists():
        c = _read_connections(connections_csv)
        connection_by_url, connection_by_name = _build_connection_maps(c)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context_kwargs = {}
        if storage_state and storage_state.exists():
            context_kwargs["storage_state"] = str(storage_state)
        context = browser.new_context(**context_kwargs)
        page = context.new_page()
        api_rows: list[dict[str, object]] = []
        api_debug = {"hits": 0, "rows": 0}
        api_payload_dumps: list[dict[str, object]] = []

        def _on_response(response):
            try:
                url = response.url or ""
                lower = url.lower()
                content_type = (response.headers or {}).get("content-type", "").lower()
                if "json" not in content_type and "graphql" not in lower:
                    return
                payload = response.json()
                api_debug["hits"] += 1
                if debug_dump_dir and len(api_payload_dumps) < 25:
                    api_payload_dumps.append(
                        {
                            "url": url,
                            "content_type": content_type,
                            "payload": payload,
                        }
                    )
                rows = _extract_attendees_from_json(payload, source_url=url)
                if rows:
                    api_rows.extend(rows)
                    api_debug["rows"] += len(rows)
            except Exception:
                return

        context.on("response", _on_response)

        page.goto(event_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2000)

        opened = _open_attendees_if_needed(page)
        print(f"Attendees panel click attempted: {'yes' if opened else 'no'}")
        if not _is_attendees_overlay_visible(page):
            clicked_going = _click_going_block(page)
            if clicked_going:
                page.wait_for_timeout(1500)
        dialog_visible = _is_attendees_overlay_visible(page)
        print(f"Attendees dialog visible: {'yes' if dialog_visible else 'no'}")
        if debug_dump_dir:
            _write_debug_dump(page, debug_dump_dir)
            print(f"Debug dump written: {debug_dump_dir}")
        seed_rows = _collect_attendees_raw(page)
        print(f"Attendee rows detected before scroll: {len(seed_rows)}")
        _scroll_to_load(page, rounds=scroll_rounds, max_attendees=max_attendees)
        raw_rows = _collect_attendees_raw(page)
        print(f"Attendee rows detected after scroll: {len(raw_rows)}")
        if not raw_rows:
            frame_rows_total = 0
            for frame in page.frames:
                try:
                    if frame == page.main_frame:
                        continue
                    fr = _collect_names_generic(frame)
                    frame_rows_total += len(fr or [])
                    if fr:
                        raw_rows.extend(fr)
                except Exception:
                    continue
            print(f"Frame attendee rows detected: {frame_rows_total}")
        if not raw_rows and dialog_visible:
            name_only_rows = _collect_names_from_dialog(page)
            print(f"Dialog name-only rows detected: {len(name_only_rows)}")
            if name_only_rows:
                raw_rows = name_only_rows
        if not raw_rows and dialog_visible:
            fallback_rows = _collect_social_fallback(page)
            print(f"Fallback social rows detected: {len(fallback_rows)}")
            raw_rows = fallback_rows
        print(f"API attendee payload hits: {api_debug['hits']}")
        print(f"API attendee rows extracted: {api_debug['rows']}")
        if debug_dump_dir and api_payload_dumps:
            try:
                debug_dump_dir.mkdir(parents=True, exist_ok=True)
                (debug_dump_dir / "api_payloads.json").write_text(
                    json.dumps(api_payload_dumps, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                print(f"API payload dump written: {debug_dump_dir / 'api_payloads.json'}")
            except Exception:
                pass
        if api_rows:
            raw_rows.extend(api_rows)
        boot_rows, boot_guest_count = _extract_attendees_from_bootstrap_scripts(page)
        print(f"Bootstrap attendee rows extracted: {len(boot_rows)}")
        if boot_guest_count > 0:
            print(f"Bootstrap guest_count hint: {boot_guest_count}")
        if boot_rows:
            raw_rows.extend(boot_rows)
        _enrich_rows_from_luma_profiles(context, raw_rows, max_profile_scrapes=max_profile_scrapes)
        print("Luma profile enrichment attempted")

        context.close()
        browser.close()

    dedup: dict[str, dict[str, str]] = {}
    for row in raw_rows:
        name = (row.get("attendee_name") or "").strip()
        luma_profile = normalize_url(row.get("attendee_luma_profile_url") or "")
        social_urls = [normalize_url(u) for u in (row.get("social_urls") or []) if normalize_url(u)]

        linkedin, x_url, github_url, websites = _classify_links(social_urls)
        linkedin = normalize_url(linkedin or row.get("linkedin_url") or "")
        if not _looks_like_person(name, linkedin, luma_profile, social_urls):
            continue

        key = linkedin or luma_profile or normalize_text(name)
        if not key:
            continue

        existing = dedup.get(key)
        if existing:
            existing_social = set((existing.get("all_social_urls") or "").split(";")) if existing.get("all_social_urls") else set()
            for u in social_urls:
                existing_social.add(u)
            existing["all_social_urls"] = ";".join(sorted(u for u in existing_social if u))
            if not existing.get("attendee_name") and name:
                existing["attendee_name"] = name
            if not existing.get("attendee_luma_profile_url") and luma_profile:
                existing["attendee_luma_profile_url"] = luma_profile
            if not existing.get("linkedin_url") and linkedin:
                existing["linkedin_url"] = linkedin
            if not existing.get("x_url") and x_url:
                existing["x_url"] = x_url
            if not existing.get("github_url") and github_url:
                existing["github_url"] = github_url
            if not existing.get("website_urls") and websites:
                existing["website_urls"] = websites
            continue

        dedup[key] = {
            "event_url": event_url,
            "attendee_name": name,
            "attendee_luma_profile_url": luma_profile,
            "linkedin_url": linkedin,
            "x_url": x_url,
            "github_url": github_url,
            "website_urls": websites,
            "all_social_urls": ";".join(sorted(set(social_urls))),
            "in_network": "0",
            "matched_by": "",
            "connection_full_name": "",
            "connection_company": "",
            "connection_position": "",
            "connection_connected_on": "",
            "scraped_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    rows_out = list(dedup.values())
    rows_out = [r for r in rows_out if _looks_like_person(r.get("attendee_name", ""), r.get("linkedin_url", ""), r.get("attendee_luma_profile_url", ""), [x for x in (r.get("all_social_urls", "") or "").split(";") if x])]

    for row in rows_out:
        linkedin_url = normalize_url(row.get("linkedin_url", ""))
        attendee_name = normalize_text(row.get("attendee_name", ""))
        match = None
        matched_by = ""

        if linkedin_url and linkedin_url in connection_by_url:
            match = connection_by_url[linkedin_url]
            matched_by = "linkedin_url"
        elif attendee_name and attendee_name in connection_by_name and len(connection_by_name[attendee_name]) == 1:
            match = connection_by_name[attendee_name][0]
            matched_by = "name_unique"

        if match:
            row["in_network"] = "1"
            row["matched_by"] = matched_by
            row["connection_full_name"] = match.get("full_name", "")
            row["connection_company"] = match.get("company", "")
            row["connection_position"] = match.get("position", "")
            row["connection_connected_on"] = match.get("connected_on", "")

    rows_out.sort(
        key=lambda r: (
            0 if r.get("in_network") == "1" else 1,
            normalize_text(r.get("attendee_name", "")),
        )
    )

    if max_attendees > 0:
        rows_out = rows_out[:max_attendees]

    fieldnames = [
        "event_url",
        "attendee_name",
        "attendee_luma_profile_url",
        "linkedin_url",
        "x_url",
        "github_url",
        "website_urls",
        "all_social_urls",
        "in_network",
        "matched_by",
        "connection_full_name",
        "connection_company",
        "connection_position",
        "connection_connected_on",
        "scraped_at_utc",
    ]
    write_rows(output_csv, rows_out, fieldnames)
    in_network_count = sum(1 for row in rows_out if row.get("in_network") == "1")
    if boot_guest_count > 0 and len(rows_out) > 0 and boot_guest_count >= len(rows_out) * 3:
        print(
            "Warning: Luma shows a much larger guest_count than extracted rows. "
            "This usually means only public/featured guests are visible to the current browser session. "
            "Use --storage-state with a logged-in Luma session to access more attendees."
        )
    return len(rows_out), in_network_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrape Luma event attendees and social links.")
    parser.add_argument("--event-url", required=True, help="Luma event URL, e.g. https://luma.com/xyz?tk=...")
    parser.add_argument("--output", default="output/event_attendees.csv")
    parser.add_argument("--connections-csv", default="Data/Connections.csv")
    parser.add_argument("--no-match-connections", action="store_true")
    parser.add_argument("--backend", choices=["playwright", "patchright"], default="playwright")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--max-attendees", type=int, default=0, help="0 means all discovered attendees")
    parser.add_argument("--scroll-rounds", type=int, default=36)
    parser.add_argument("--max-profile-scrapes", type=int, default=120)
    parser.add_argument("--storage-state", default="", help="Optional browser storage state JSON")
    parser.add_argument(
        "--debug-dump-dir",
        default="",
        help="Optional directory to dump page/modal HTML + screenshot + candidate rows for selector debugging.",
    )
    args = parser.parse_args()

    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    connections_csv: Path | None = None
    if not args.no_match_connections:
        candidate = Path(args.connections_csv).resolve()
        if candidate.exists():
            connections_csv = candidate
        else:
            print(f"Warning: connections CSV not found, matching disabled: {candidate}")

    storage_state = Path(args.storage_state).resolve() if args.storage_state else None
    if storage_state and not storage_state.exists():
        print(f"Warning: storage state not found, ignoring: {storage_state}")
        storage_state = None
    if not storage_state:
        auto_state = Path(".secrets/luma_storage_state.json").resolve()
        if auto_state.exists():
            storage_state = auto_state
            print(f"Using detected Luma storage state: {storage_state}")
        else:
            print(
                "No Luma storage state detected. If results are partial, run:\n"
                "  python3 src/save_luma_storage_state.py\n"
                "and then rerun this command."
            )
    debug_dump_dir = Path(args.debug_dump_dir).resolve() if args.debug_dump_dir else None

    total, in_network = scrape_event_attendees(
        event_url=args.event_url.strip(),
        output_csv=out,
        connections_csv=connections_csv,
        backend=args.backend,
        headless=args.headless,
        max_attendees=max(args.max_attendees, 0),
        scroll_rounds=max(args.scroll_rounds, 1),
        storage_state=storage_state,
        max_profile_scrapes=max(args.max_profile_scrapes, 0),
        debug_dump_dir=debug_dump_dir,
    )
    print(f"Wrote {out}")
    print(f"Attendees discovered: {total}")
    if connections_csv:
        print(f"In your network: {in_network}")
        print(f"Outside your network: {max(total - in_network, 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
