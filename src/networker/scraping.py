#!/usr/bin/env python3
"""Scrape reactions/comments/metrics on your own LinkedIn posts.

Outputs columns:
- PostLink
- PostUrn
- ReactorName
- ReactorProfileUrl
- ReactionType
- Date
- PostImpressions
"""

from __future__ import annotations

import argparse
import csv
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _log(message: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {message}")


def _load_backend(backend: str):
    if backend == "patchright":
        try:
            from patchright.sync_api import sync_playwright  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SystemExit(
                "Patchright backend selected but import failed. "
                "Install patchright first (see README)."
            ) from exc
        return sync_playwright

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "Playwright backend selected but import failed. "
            "Install playwright first (see README)."
        ) from exc
    return sync_playwright


def _sleep_ms(delay_ms_min: int, delay_ms_max: int) -> int:
    if delay_ms_max <= 0:
        return 0
    ms = random.randint(delay_ms_min, delay_ms_max)
    if ms > 0:
        time.sleep(ms / 1000)
    return ms


def _normalize_post_url(url: str) -> tuple[str, str]:
    text = (url or "").strip()
    text = text.split("?", 1)[0]
    urn = ""
    m = re.search(r"/feed/update/(urn:li:(?:activity|ugcPost):\d+)", text)
    if m:
        urn = m.group(1)
        return f"https://www.linkedin.com/feed/update/{urn}/", urn

    m = re.search(r"(urn:li:(?:activity|ugcPost):\d+)", text)
    if m:
        urn = m.group(1)
        return f"https://www.linkedin.com/feed/update/{urn}/", urn

    return text, urn


def _collect_post_links_from_activity(page: Any, activity_url: str, max_posts: int) -> list[str]:
    _log(f"Loading activity page: {activity_url}")
    page.goto(activity_url, wait_until="domcontentloaded", timeout=45000)
    if "login" in page.url.lower() or "checkpoint" in page.url.lower():
        raise RuntimeError("Session not authenticated; redirected to login/checkpoint")

    links: list[str] = []
    seen: set[str] = set()

    for i in range(30):
        candidates = page.evaluate(
            """() => {
                const vals = new Set();
                for (const a of document.querySelectorAll("a[href]")) {
                    const href = a.href || '';
                    if (href.includes('/feed/update/') || href.includes('/posts/')) vals.add(href);
                }

                const attrNames = ['data-urn', 'data-id', 'data-activity-urn', 'data-entity-urn'];
                for (const el of document.querySelectorAll('[data-urn],[data-id],[data-activity-urn],[data-entity-urn]')) {
                    for (const name of attrNames) {
                        const v = el.getAttribute(name);
                        if (v) vals.add(v);
                    }
                }

                // Fallback: scan HTML chunks for URNs.
                const html = document.body ? document.body.innerHTML : '';
                const urnMatches = html.match(/urn:li:(activity|ugcPost):\\d+/g) || [];
                for (const m of urnMatches) vals.add(m);

                return Array.from(vals);
            }"""
        )
        for value in candidates or []:
            normalized, _ = _normalize_post_url(value or "")
            if not normalized or "/feed/update/" not in normalized:
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            links.append(normalized)
            if max_posts > 0 and len(links) >= max_posts:
                _log(f"Collected post links: {len(links)}")
                return links

        page.mouse.wheel(0, 2500)
        page.wait_for_timeout(1200)
        if i % 2 == 0:
            _log(f"Scanning activity feed... collected {len(links)} links so far")

    _log(f"Collected post links: {len(links)}")
    return links if max_posts <= 0 else links[:max_posts]


def _build_activity_fallback_map(page: Any) -> dict[str, dict[str, str]]:
    try:
        rows = page.evaluate(
            """() => {
                const out = [];
                const cards = Array.from(document.querySelectorAll('div.feed-shared-update-v2, article, div[data-urn]'));
                for (const card of cards) {
                    const text = (card.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!text) continue;

                    let urn = '';
                    const attrs = ['data-urn', 'data-id', 'data-activity-urn', 'data-entity-urn'];
                    for (const a of attrs) {
                        const v = card.getAttribute(a);
                        if (v && /urn:li:(activity|ugcPost):\\d+/i.test(v)) {
                            const m = v.match(/urn:li:(activity|ugcPost):\\d+/i);
                            if (m) urn = m[0];
                        }
                    }

                    if (!urn) {
                        const links = card.querySelectorAll("a[href*='/feed/update/'], a[href*='/posts/']");
                        for (const a of links) {
                            const h = a.href || '';
                            const m = h.match(/urn:li:(activity|ugcPost):\\d+/i);
                            if (m) {
                                urn = m[0];
                                break;
                            }
                        }
                    }
                    if (!urn) continue;
                    let dateText = '';
                    const dateCandidates = [
                      card.querySelector('time'),
                      card.querySelector("a[href*='/feed/update/'] span[aria-hidden='true']"),
                      card.querySelector("span.update-components-actor__sub-description")
                    ].filter(Boolean);
                    for (const d of dateCandidates) {
                      if (!d) continue;
                      const dt = (d.getAttribute && d.getAttribute('datetime')) || '';
                      const txt = (d.textContent || '').replace(/\\s+/g, ' ').trim();
                      if (dt) { dateText = dt; break; }
                      if (txt) {
                        const m = txt.match(/(\\d+\\s*(?:m|min|h|d|w|wk|mo|y))/i);
                        if (m) { dateText = m[1]; break; }
                      }
                    }
                    out.push({ urn, text, dateText });
                }
                return out;
            }"""
        )
    except Exception:
        return {}

    fallback: dict[str, dict[str, str]] = {}
    for row in rows or []:
        urn = (row.get("urn") or "").strip()
        text = (row.get("text") or "").strip()
        date_text = (row.get("dateText") or "").strip()
        if not urn or not text:
            continue

        impressions = ""
        reactions = ""
        comments = ""
        m = re.search(r"([\d,. ]+)\s+impressions\b", text, flags=re.IGNORECASE)
        if m:
            impressions = _normalize_count_text(m.group(1) or "")
        m = re.search(r"([\d,. ]+)\s+(reactions?|likes?|j['’]aime?s?)\b", text, flags=re.IGNORECASE)
        if m:
            reactions = _normalize_count_text(m.group(1) or "")
        if not reactions:
            m = re.search(r"\band\s+([\d,. ]+)\s+others\b", text, flags=re.IGNORECASE)
            if not m:
                m = re.search(r"\bet\s+([\d,. ]+)\s+autres\b", text, flags=re.IGNORECASE)
            if m:
                raw = _normalize_count_text(m.group(1) or "")
                try:
                    reactions = str(int(raw.replace(",", "")) + 1)
                except Exception:
                    reactions = raw
        m = re.search(r"([\d,. ]+)\s+(comments?|commentaires?)\b", text, flags=re.IGNORECASE)
        if m:
            comments = _normalize_count_text(m.group(1) or "")

        fallback[urn] = {
            "PostImpressions": impressions,
            "PostReactions": reactions,
            "PostComments": comments,
            "PostContent": text,
            "PostDate": date_text,
        }
    return fallback


def _open_reactors_dialog(page: Any) -> bool:
    candidates = [
        "button.social-details-social-counts__reactions-count",
        "a.social-details-social-counts__reactions-count",
        "span.social-details-social-counts__reactions-count",
        "button[aria-label*='reactions' i]",
        "button[aria-label*='reaction' i]",
        "button[aria-label*='reacted' i]",
        "a[aria-label*='reactions' i]",
        "a[aria-label*='reaction' i]",
        "div[role='button'][aria-label*='reactions' i]",
    ]
    for selector in candidates:
        loc = page.locator(selector)
        if loc.count() == 0:
            continue
        try:
            loc.first.click(timeout=5000)
            page.wait_for_selector("div.artdeco-modal", timeout=8000)
            return True
        except Exception:
            continue

    # Fallback: click element that visually contains "reaction(s)" text.
    clicked = page.evaluate(
        """() => {
            const regex = /(\\d+[\\d,.]*\\s*)?(reactions?|likes?)/i;
            const nodes = Array.from(document.querySelectorAll("button, a, span, div[role='button']"));
            for (const node of nodes) {
                const t = (node.textContent || '').replace(/\\s+/g, ' ').trim();
                if (!t || !regex.test(t)) continue;
                const target = node.closest("button, a, div[role='button']") || node;
                if (target instanceof HTMLElement) {
                    target.click();
                    return true;
                }
            }
            return false;
        }"""
    )
    if clicked:
        try:
            page.wait_for_selector("div.artdeco-modal", timeout=8000)
            return True
        except Exception:
            return False
    return False


def _prime_reaction_controls(page: Any) -> None:
    # Some post variants render social controls only after scrolling into view.
    try:
        page.mouse.wheel(0, 900)
        page.wait_for_timeout(500)
        page.mouse.wheel(0, -450)
        page.wait_for_timeout(500)
    except Exception:
        pass


def _post_id_from_urn(post_urn: str) -> str:
    parts = (post_urn or "").strip().split(":")
    return parts[-1] if parts else ""


def _collect_reactors_from_activity_card(
    activity_page: Any,
    post_urn: str,
    max_reactors_per_post: int,
    activity_url: str = "",
) -> list[dict[str, str]]:
    if not post_urn:
        return []
    post_id = _post_id_from_urn(post_urn)

    def _try_click() -> bool:
        return bool(
            activity_page.evaluate(
                """(payload) => {
            const postUrn = payload.postUrn || '';
            const postId = payload.postId || '';
            const selectors = [
              `[data-urn*="${postUrn}"]`,
              `[data-activity-urn*="${postUrn}"]`,
              `[data-entity-urn*="${postUrn}"]`,
              `a[href*="${postUrn}"]`,
              postId ? `[data-urn*="${postId}"]` : '',
              postId ? `[data-activity-urn*="${postId}"]` : '',
              postId ? `[data-entity-urn*="${postId}"]` : '',
              postId ? `a[href*="${postId}"]` : ''
            ];
            let cards = [];
            for (const sel of selectors) {
                if (!sel) continue;
                const el = document.querySelector(sel);
                if (el) {
                    const card = el.closest('article, div.feed-shared-update-v2, div[data-urn], li') || el;
                    cards.push(card);
                }
            }

            // Fallback: scan visible cards by post id presence in text/html.
            if (!cards.length && postId) {
                const allCards = Array.from(document.querySelectorAll('article, div.feed-shared-update-v2, div[data-urn], li'));
                for (const c of allCards) {
                    const html = (c.innerHTML || '');
                    if (html.includes(postId)) cards.push(c);
                }
            }
            if (!cards.length) return false;

            for (const card of cards) {
                if (card instanceof HTMLElement) card.scrollIntoView({block: 'center'});

                const targets = card.querySelectorAll(
                  "button.social-details-social-counts__reactions-count, a.social-details-social-counts__reactions-count, span.social-details-social-counts__reactions-count, button[aria-label*='reaction' i], a[aria-label*='reaction' i], div[role='button'][aria-label*='reaction' i], button[aria-label*='like' i], a[aria-label*='like' i], button[aria-label*='others' i], a[aria-label*='others' i]"
                );
                for (const t of targets) {
                    if (t instanceof HTMLElement) {
                        t.click();
                        return true;
                    }
                }

                // Text-based fallback inside the card.
                const textTargets = card.querySelectorAll("button, a, span, div[role='button']");
                const rx = /(\\d+[\\d,. ]*\\s*)?(reactions?|likes?|and\\s+\\d+[\\d,. ]*\\s+others|et\\s+\\d+[\\d,. ]*\\s+autres)/i;
                for (const t of textTargets) {
                    const txt = (t.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!txt || !rx.test(txt)) continue;
                    if (t instanceof HTMLElement) {
                        t.click();
                        return true;
                    }
                }
            }
            return false;
        }""",
                {"postUrn": post_urn, "postId": post_id},
            )
        )

    clicked = _try_click()
    if not clicked and activity_url:
        try:
            activity_page.goto(activity_url, wait_until="domcontentloaded", timeout=45000)
            activity_page.wait_for_timeout(1000)
        except Exception:
            pass
        clicked = _try_click()
    # Last chance: scroll/retry a few times for lazy cards.
    if not clicked:
        for _ in range(4):
            try:
                activity_page.mouse.wheel(0, 2200)
                activity_page.wait_for_timeout(900)
            except Exception:
                pass
            clicked = _try_click()
            if clicked:
                break
    if not clicked:
        return []

    try:
        activity_page.wait_for_selector("div.artdeco-modal", timeout=8000)
    except Exception:
        return []

    reactors = _collect_reactors_from_open_dialog(activity_page, max_reactors_per_post)
    _close_dialog(activity_page)
    return reactors


def _normalize_reaction_type(text: str) -> str:
    t = (text or "").strip().lower()
    if not t:
        return "UNKNOWN"
    mapping = {
        "like": "LIKE",
        "j'aime": "LIKE",
        "j’aime": "LIKE",
        "celebrate": "CELEBRATE",
        "bravo": "CELEBRATE",
        "love": "LOVE",
        "insightful": "INSIGHTFUL",
        "soutien": "SUPPORT",
        "support": "SUPPORT",
        "funny": "FUNNY",
        "intéressant": "INSIGHTFUL",
        "interessant": "INSIGHTFUL",
        "drôle": "FUNNY",
        "drole": "FUNNY",
    }
    for key, value in mapping.items():
        if key in t:
            return value
    # If we cannot classify, keep short uppercase tokenized value for debugging.
    compact = re.sub(r"\s+", " ", t).strip()
    if len(compact) <= 24 and re.search(r"[a-z]", compact):
        return compact.upper()
    return "UNKNOWN"


def _normalize_count_text(text: str) -> str:
    v = re.sub(r"\s+", "", (text or "").strip())
    if not v:
        return ""
    return v


def _parse_reaction_count_from_label(text: str) -> str:
    t = (text or "").strip().lower()
    if not t:
        return ""

    # Direct numeric forms: "12 reactions", "12 likes", "12 j'aime".
    m = re.search(r"([\d,. ]+)\s+(reactions?|likes?|j['’]aime?s?)\b", t, flags=re.IGNORECASE)
    if m:
        return _normalize_count_text(m.group(1) or "")

    # "Name and 11 others" / "Nom et 11 autres" => 12
    m = re.search(r"\band\s+([\d,. ]+)\s+others\b", t, flags=re.IGNORECASE)
    if not m:
        m = re.search(r"\bet\s+([\d,. ]+)\s+autres\b", t, flags=re.IGNORECASE)
    if m:
        raw = _normalize_count_text(m.group(1) or "")
        try:
            return str(int(raw.replace(",", "")) + 1)
        except Exception:
            return raw
    return ""


def _collect_reactors_from_open_dialog(page: Any, max_reactors_per_post: int) -> list[dict[str, str]]:
    modal_content_candidates = [
        "div.artdeco-modal__content",
        "div.artdeco-modal",
    ]
    container = None
    for selector in modal_content_candidates:
        loc = page.locator(selector)
        if loc.count() > 0:
            container = loc.first
            break
    if container is None:
        return []

    results: dict[tuple[str, str, str], dict[str, str]] = {}
    previous_count = -1
    stagnant_rounds = 0

    while True:
        rows = page.evaluate(
            """() => {
                const root = document.querySelector('div.artdeco-modal') || document;
                const list = [];
                const items = root.querySelectorAll('li, div.artdeco-entity-lockup');
                for (const item of items) {
                    const profileLinkEl = item.querySelector("a[href*='/in/']");
                    const profileUrl = profileLinkEl ? profileLinkEl.href : '';
                    const nameEl = item.querySelector('span[dir=\"ltr\"], span[aria-hidden=\"true\"], a[href*=\"/in/\"] span');
                    const name = nameEl ? nameEl.textContent || '' : '';
                    const reactionIcon = item.querySelector('img[alt], img[src*=\"reactions\"], use[href*=\"reaction\"], span[aria-label*=\"reaction\" i], span[aria-label]');
                    let reactionType = '';
                    if (reactionIcon && reactionIcon.getAttribute) {
                        reactionType = reactionIcon.getAttribute('alt') || reactionIcon.getAttribute('aria-label') || '';
                    }
                    if (!reactionType && reactionIcon) {
                        const cls = reactionIcon.getAttribute('class') || '';
                        const dataTest = reactionIcon.getAttribute('data-test-icon') || '';
                        reactionType = `${cls} ${dataTest}`.trim();
                    }
                    if (!reactionType && item.textContent) {
                        const t = item.textContent;
                        const m = t.match(/(Like|Celebrate|Love|Insightful|Support|Funny|J'aime|J’aime|Bravo|Soutien|Drôle|Drole|Intéressant|Interessant)/i);
                        if (m) reactionType = m[1];
                    }
                    if (!reactionType) {
                        const html = (item.innerHTML || '').toLowerCase();
                        if (/(\\blike\\b|j['’]aime)/.test(html)) reactionType = 'LIKE';
                        else if (/(celebrate|bravo)/.test(html)) reactionType = 'CELEBRATE';
                        else if (/(\\blove\\b|ador)/.test(html)) reactionType = 'LOVE';
                        else if (/(insightful|intéressant|interessant)/.test(html)) reactionType = 'INSIGHTFUL';
                        else if (/(support|soutien)/.test(html)) reactionType = 'SUPPORT';
                        else if (/(funny|drôle|drole)/.test(html)) reactionType = 'FUNNY';
                    }
                    const cleanName = (name || '').replace(/\\s+/g, ' ').trim();
                    const cleanReaction = (reactionType || '').replace(/\\s+/g, ' ').trim();
                    if (cleanName || profileUrl) {
                        list.push({
                            ReactorName: cleanName,
                            ReactorProfileUrl: profileUrl || '',
                            ReactionType: cleanReaction || 'UNKNOWN'
                        });
                    }
                }
                return list;
            }"""
        )

        for row in rows or []:
            name = (row.get("ReactorName") or "").strip()
            profile_url = (row.get("ReactorProfileUrl") or "").strip()
            reaction_type = _normalize_reaction_type((row.get("ReactionType") or "UNKNOWN").strip())
            if reaction_type == "UNKNOWN":
                reaction_type = "LIKE"
            # Deduplicate by person+reaction within the same post, prefer rows with profile URL.
            key = (name.lower(), reaction_type.lower())
            current = results.get(key)
            candidate = {
                "ReactorName": name,
                "ReactorProfileUrl": profile_url,
                "ReactionType": reaction_type,
            }
            if current is None:
                results[key] = candidate
            else:
                # Prefer non-UNKNOWN reaction labels and keep profile URL when available.
                if current.get("ReactionType") == "UNKNOWN" and reaction_type != "UNKNOWN":
                    results[key] = candidate
                if not current.get("ReactorProfileUrl") and profile_url:
                    results[key] = candidate
            if max_reactors_per_post > 0 and len(results) >= max_reactors_per_post:
                _log(f"Reached max reactors per post: {max_reactors_per_post}")
                return list(results.values())[:max_reactors_per_post]

        current_count = len(results)
        if current_count == previous_count:
            stagnant_rounds += 1
        else:
            stagnant_rounds = 0
        previous_count = current_count
        if stagnant_rounds >= 3:
            break

        _log(f"Reactions dialog scrolling... currently {len(results)} unique reactors")
        try:
            container.hover(timeout=1000)
            page.mouse.wheel(0, 1800)
        except Exception:
            pass
        page.wait_for_timeout(1000)

    return list(results.values())


def _close_dialog(page: Any) -> None:
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    except Exception:
        pass


def _collect_comments_from_post(page: Any, max_comments_per_post: int) -> list[dict[str, str]]:
    # Open comments section where needed.
    comment_button_candidates = [
        "button[aria-label*='leave a comment' i]",
        "button[aria-label*='comment on' i]",
        "button.comments-comment-box__submit-button",
        "button[aria-label*='comment' i]",
        "a[aria-label*='comment' i]",
        "button.social-details-social-counts__comments",
        "a.social-details-social-counts__comments",
        "span.social-details-social-counts__comments",
    ]
    opened = False
    for selector in comment_button_candidates:
        loc = page.locator(selector)
        if loc.count() > 0:
            try:
                loc.first.click(timeout=3000)
                page.wait_for_timeout(800)
                opened = True
                break
            except Exception:
                pass
    if not opened:
        opened = bool(
            page.evaluate(
                """() => {
                    const regex = /(\\d+[\\d,.]*\\s*)?comments?/i;
                    const nodes = Array.from(document.querySelectorAll("button, a, span, div[role='button']"));
                    for (const node of nodes) {
                        const t = (node.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (!t || !regex.test(t)) continue;
                        const target = node.closest("button, a, div[role='button']") || node;
                        if (target instanceof HTMLElement) {
                            target.click();
                            return true;
                        }
                    }
                    return false;
                }"""
            )
        )
        if opened:
            page.wait_for_timeout(800)

    comments: dict[tuple[str, str, str], dict[str, str]] = {}
    previous_count = -1
    stagnant_rounds = 0

    while True:
        rows = page.evaluate(
            """() => {
                const out = [];
                const nodes = document.querySelectorAll(
                  'article.comments-comment-item, li.comments-comment-item, div.comments-comment-item, article[data-id*="comment"], div[data-id*="comment"], li[data-id*="comment"]'
                );
                for (const n of nodes) {
                    const profileEl = n.querySelector("a[href*='/in/']");
                    const profileUrl = profileEl ? profileEl.href : '';
                    const nameEl = n.querySelector("a[href*='/in/'] span[aria-hidden='true'], a[href*='/in/'] span");
                    const name = nameEl ? nameEl.textContent || '' : '';
                    const bodyEl = n.querySelector(
                      "span.comments-comment-item__main-content, div.comments-comment-item-content-body, span.break-words, div[dir='ltr'], span.update-components-text, div.update-components-text"
                    );
                    const commentText = bodyEl ? bodyEl.textContent || '' : '';
                    const tsEl = n.querySelector("time");
                    const dateText = tsEl
                      ? (tsEl.getAttribute("datetime") || tsEl.textContent || '')
                      : '';
                    const cleanName = (name || '').replace(/\\s+/g, ' ').trim();
                    const cleanText = (commentText || '').replace(/\\s+/g, ' ').trim();
                    const cleanDate = (dateText || '').replace(/\\s+/g, ' ').trim();
                    if (cleanName || profileUrl || cleanText) {
                      out.push({
                        CommenterName: cleanName,
                        CommenterProfileUrl: profileUrl || '',
                        CommentText: cleanText,
                        CommentDate: cleanDate
                      });
                    }
                }
                return out;
            }"""
        )

        for row in rows or []:
            name = (row.get("CommenterName") or "").strip()
            profile_url = (row.get("CommenterProfileUrl") or "").strip()
            comment_text = (row.get("CommentText") or "").strip()
            comment_date = (row.get("CommentDate") or "").strip()
            key = (name.lower(), profile_url.lower(), comment_text.lower())
            comments[key] = {
                "CommenterName": name,
                "CommenterProfileUrl": profile_url,
                "CommentText": comment_text,
                "CommentDate": comment_date,
            }
            if max_comments_per_post > 0 and len(comments) >= max_comments_per_post:
                _log(f"Reached max comments per post: {max_comments_per_post}")
                return list(comments.values())[:max_comments_per_post]

        # Try loading more comments.
        load_more_candidates = [
            "button.comments-comments-list__load-more-comments-button",
            "button[aria-label*='more comments' i]",
            "button[aria-label*='load more' i]",
        ]
        clicked_more = False
        for selector in load_more_candidates:
            loc = page.locator(selector)
            if loc.count() > 0:
                try:
                    loc.first.click(timeout=1500)
                    clicked_more = True
                    break
                except Exception:
                    pass

        current_count = len(comments)
        if current_count == previous_count and not clicked_more:
            stagnant_rounds += 1
        else:
            stagnant_rounds = 0
        previous_count = current_count
        if stagnant_rounds >= 3:
            break

        _log(f"Comments loading... currently {len(comments)} unique comments")
        try:
            page.mouse.wheel(0, 1800)
        except Exception:
            pass
        page.wait_for_timeout(900)

    return list(comments.values())


def _extract_post_impressions(page: Any) -> str:
    # Best-effort parsing from visible text; LinkedIn surfaces this differently by account/view.
    try:
        body_text = page.inner_text("body", timeout=4000)
    except Exception:
        return ""

    patterns = [
        r"([\d,.]+)\s+impressions\b",
        r"impressions[:\s]+([\d,.]+)\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, body_text, flags=re.IGNORECASE)
        if m:
            return (m.group(1) or "").strip()
    return ""


def _extract_post_reaction_comment_counts(page: Any) -> tuple[str, str]:
    try:
        counters = page.evaluate(
            """() => {
                const out = { reactions: '', comments: '' };
                const reactionEls = document.querySelectorAll(
                  '.social-details-social-counts__reactions-count, button[aria-label*="reaction" i], a[aria-label*="reaction" i]'
                );
                for (const el of reactionEls) {
                    const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                    const a = (el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                    if (t && !out.reactions) out.reactions = t;
                    if (a && !out.reactions) out.reactions = a;
                }
                const commentEls = document.querySelectorAll(
                  '.social-details-social-counts__comments, button[aria-label*="comment" i], a[aria-label*="comment" i]'
                );
                for (const el of commentEls) {
                    const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                    const a = (el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                    if (t && !out.comments) out.comments = t;
                    if (a && !out.comments) out.comments = a;
                }
                return out;
            }"""
        )
    except Exception:
        return "", ""

    reaction_label = (counters or {}).get("reactions", "") if isinstance(counters, dict) else ""
    comment_label = (counters or {}).get("comments", "") if isinstance(counters, dict) else ""

    reaction_count = _parse_reaction_count_from_label(reaction_label)
    comment_count = ""
    m = re.search(r"([\d,. ]+)\s+(comments?|commentaires?)\b", comment_label, flags=re.IGNORECASE)
    if m:
        comment_count = _normalize_count_text(m.group(1) or "")

    return reaction_count, comment_count


def _extract_post_content(page: Any) -> str:
    # Best effort: grab the main post text block and normalize whitespace.
    try:
        text = page.evaluate(
            """() => {
                const selectors = [
                  'div.update-components-text',
                  'span.break-words',
                  'div.feed-shared-update-v2__description',
                  'article div[dir="ltr"]'
                ];
                for (const sel of selectors) {
                    const nodes = Array.from(document.querySelectorAll(sel));
                    for (const n of nodes) {
                        const t = (n.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (!t) continue;
                        if (t.length < 20) continue;
                        if (/^(like|comment|repost|send|view analytics)$/i.test(t)) continue;
                        return t;
                    }
                }
                return '';
            }"""
        )
    except Exception:
        return ""
    return (text or "").strip()


def _extract_post_date(page: Any, scraped_at_utc: str) -> tuple[str, str]:
    raw = ""
    approx = ""
    try:
        raw = page.evaluate(
            """() => {
                const selectors = [
                  "a[href*='/feed/update/'] time",
                  "time",
                  "a[aria-label*='hour' i], a[aria-label*='day' i], a[aria-label*='week' i], a[aria-label*='month' i], a[aria-label*='year' i]"
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (!el) continue;
                    const dt = (el.getAttribute && el.getAttribute('datetime')) || '';
                    const txt = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (dt) return dt;
                    if (txt) return txt;
                }
                return '';
            }"""
        )
    except Exception:
        raw = ""

    raw = (raw or "").strip()
    if raw:
        if re.search(r"\d{4}-\d{2}-\d{2}", raw):
            approx = raw
        else:
            approx = _approx_date_from_relative(raw, scraped_at_utc)
    return raw, approx


def _is_repost(page: Any) -> bool:
    """Best-effort repost detection from page DOM hints."""
    try:
        return bool(
            page.evaluate(
                """() => {
                    // Explicit reshare/repost structural hints.
                    const structural = document.querySelector(
                      "[class*='reshare'], [class*='repost'], [data-reshare-context]"
                    );
                    if (structural) return true;

                    // Check header/subtitle nodes where LinkedIn usually labels reposts.
                    const selectors = [
                      "[class*='supplementary']",
                      "[class*='actor__sub-description']",
                      "[class*='feed-shared-actor__sub-description']",
                      "[class*='update-components-actor__sub-description']",
                      "span[aria-label*='repost' i]",
                      "span[aria-label*='reshare' i]"
                    ];
                    const texts = [];
                    for (const sel of selectors) {
                      for (const el of document.querySelectorAll(sel)) {
                        const t = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (t) texts.push(t.toLowerCase());
                      }
                    }

                    const patterns = [
                      /\\breposted\\b/i,
                      /\\brepost\\b/i,
                      /\\breshared\\b/i,
                      /republi/i,
                      /partag[ée]/i
                    ];
                    return texts.some(t => patterns.some(rx => rx.test(t)));
                }"""
            )
        )
    except Exception:
        return False


def _approx_date_from_relative(text: str, scraped_at_utc: str) -> str:
    value = (text or "").strip().lower()
    if not value:
        return ""

    try:
        ref = datetime.strptime(scraped_at_utc, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
    except Exception:
        ref = datetime.now(timezone.utc)

    m = re.match(r"^\s*(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks|mo|mon|month|months|y|yr|yrs|year|years)\s*$", value)
    if not m:
        # If already absolute or unknown format, keep original text.
        return ""

    n = int(m.group(1))
    unit = m.group(2)
    if unit in {"m", "min", "mins", "minute", "minutes"}:
        dt = ref - timedelta(minutes=n)
    elif unit in {"h", "hr", "hrs", "hour", "hours"}:
        dt = ref - timedelta(hours=n)
    elif unit in {"d", "day", "days"}:
        dt = ref - timedelta(days=n)
    elif unit in {"w", "wk", "wks", "week", "weeks"}:
        dt = ref - timedelta(weeks=n)
    elif unit in {"mo", "mon", "month", "months"}:
        dt = ref - timedelta(days=n * 30)
    else:  # years
        dt = ref - timedelta(days=n * 365)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _read_input_post_links(path: Path) -> list[str]:
    if not path.exists():
        raise SystemExit(f"Input post links file not found: {path}")
    if path.suffix.lower() == ".csv":
        rows = list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))
        links: list[str] = []
        for row in rows:
            link = (row.get("PostLink") or row.get("post_link") or row.get("Link") or "").strip()
            if link:
                links.append(link)
        return links
    links = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text:
            links.append(text)
    return links


def _load_existing_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))


def scrape_post_engagement(
    output_csv: Path,
    comments_output_csv: Path,
    metrics_output_csv: Path,
    storage_state: Path,
    backend: str,
    headless: bool,
    activity_url: str,
    input_post_links: Path | None,
    max_posts: int,
    max_reactors_per_post: int,
    max_comments_per_post: int,
    delay_ms_min: int,
    delay_ms_max: int,
    append: bool,
    resume: bool,
    include_reposts: bool,
) -> None:
    post_links: list[str]
    sync_playwright = _load_backend(backend)
    _log(
        "Starting scrape with "
        f"max_posts={max_posts}, max_reactors_per_post={max_reactors_per_post}, "
        f"max_comments_per_post={max_comments_per_post}, delay_range={delay_ms_min}-{delay_ms_max}ms"
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(storage_state=str(storage_state))
        page = context.new_page()
        activity_page = None

        if input_post_links is not None:
            post_links = _read_input_post_links(input_post_links)
            post_links = [_normalize_post_url(url)[0] for url in post_links]
            post_links = [url for url in post_links if url]
            if max_posts > 0:
                post_links = post_links[:max_posts]
            activity_fallback: dict[str, dict[str, str]] = {}
        else:
            post_links = _collect_post_links_from_activity(page, activity_url, max_posts)
            activity_fallback = _build_activity_fallback_map(page)
            activity_page = page
            if activity_fallback:
                _log(f"Prepared activity fallback for {len(activity_fallback)} post cards")
            page = context.new_page()

        if not post_links:
            raise SystemExit("No post links found. Try --input-post-links or adjust --activity-url.")

        existing_rows_out: list[dict[str, str]] = []
        existing_comments_out: list[dict[str, str]] = []
        existing_metrics_out: list[dict[str, str]] = []
        processed_urns: set[str] = set()
        if append or resume:
            existing_rows_out = _load_existing_rows(output_csv)
            existing_comments_out = _load_existing_rows(comments_output_csv)
            existing_metrics_out = _load_existing_rows(metrics_output_csv)
            processed_urns = {
                (r.get("PostUrn") or "").strip()
                for r in existing_metrics_out
                if (r.get("PostUrn") or "").strip()
            }
            _log(
                "Loaded existing outputs: "
                f"engagement={len(existing_rows_out)} comments={len(existing_comments_out)} "
                f"metrics={len(existing_metrics_out)}"
            )

        if resume and processed_urns:
            before = len(post_links)
            post_links = [
                link for link in post_links
                if _normalize_post_url(link)[1] not in processed_urns
            ]
            _log(f"Resume enabled: skipping {before - len(post_links)} already processed posts")

        _log(f"Collected {len(post_links)} posts to process")
        if not post_links:
            _log("No pending posts after resume filter")
            return

        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        rows_out: list[dict[str, str]] = list(existing_rows_out)
        comments_out: list[dict[str, str]] = list(existing_comments_out)
        metrics_out: list[dict[str, str]] = list(existing_metrics_out)
        for idx, post_link in enumerate(post_links, start=1):
            normalized_post_link, post_urn = _normalize_post_url(post_link)
            _log(f"[{idx}/{len(post_links)}] Visiting post: {normalized_post_link}")
            try:
                page.goto(normalized_post_link, wait_until="domcontentloaded", timeout=45000)
                if "login" in page.url.lower() or "checkpoint" in page.url.lower():
                    raise RuntimeError("Session not authenticated; redirected to login/checkpoint")

                if not include_reposts and _is_repost(page):
                    _log("  skipped: detected repost/reshare")
                    continue

                post_impressions = _extract_post_impressions(page)
                post_content = _extract_post_content(page)
                post_date, post_date_approx = _extract_post_date(page, now_utc)
                _log(f"  impressions: {post_impressions or 'n/a'}")
                _log(f"  content captured: {'yes' if post_content else 'no'}")
                _log(f"  post date captured: {post_date or 'n/a'}")
                page_reaction_count, page_comment_count = _extract_post_reaction_comment_counts(page)
                _log(
                    f"  page counters: reactions={page_reaction_count or 'n/a'} "
                    f"comments={page_comment_count or 'n/a'}"
                )

                reactors: list[dict[str, str]] = []
                # Card-first strategy: for some post variants, activity cards expose reactors
                # more reliably than the standalone feed/update page.
                if activity_page is not None and post_urn:
                    try:
                        card_reactors = _collect_reactors_from_activity_card(
                            activity_page=activity_page,
                            post_urn=post_urn,
                            max_reactors_per_post=max_reactors_per_post,
                            activity_url=activity_url,
                        )
                    except Exception as exc:
                        _log(f"  activity card fallback error: {exc}")
                        card_reactors = []
                    if card_reactors:
                        reactors = card_reactors
                        _log(f"  collected reactors from activity card: {len(reactors)}")

                if not reactors:
                    _prime_reaction_controls(page)
                    opened_reactors_modal = False
                    if _open_reactors_dialog(page):
                        opened_reactors_modal = True
                    else:
                        # Retry once after a short wait/scroll for lazy-rendered controls.
                        page.wait_for_timeout(1200)
                        try:
                            page.mouse.wheel(0, 600)
                        except Exception:
                            pass
                        if _open_reactors_dialog(page):
                            opened_reactors_modal = True

                    if opened_reactors_modal:
                        reactors = _collect_reactors_from_open_dialog(page, max_reactors_per_post)
                        _close_dialog(page)
                    else:
                        _log("  no reactions dialog found")
                _log(f"  reactors found: {len(reactors)}")

                for reactor in reactors:
                    rows_out.append(
                        {
                            "PostLink": normalized_post_link,
                            "PostUrn": post_urn,
                            "ReactorName": reactor.get("ReactorName", ""),
                            "ReactorProfileUrl": reactor.get("ReactorProfileUrl", ""),
                            "ReactionType": reactor.get("ReactionType", "UNKNOWN"),
                            "ReactionCount": "",
                            "IsAggregateOnly": "0",
                            "PostDate": post_date,
                            "PostDateApprox": post_date_approx,
                            "Date": now_utc,
                        }
                    )

                comments = _collect_comments_from_post(page, max_comments_per_post)
                _log(f"  comments found: {len(comments)}")
                for comment in comments:
                    comments_out.append(
                        {
                            "PostLink": normalized_post_link,
                            "PostUrn": post_urn,
                            "CommenterName": comment.get("CommenterName", ""),
                            "CommenterProfileUrl": comment.get("CommenterProfileUrl", ""),
                            "CommentText": comment.get("CommentText", ""),
                            "CommentDate": comment.get("CommentDate", ""),
                            "CommentDateApprox": _approx_date_from_relative(comment.get("CommentDate", ""), now_utc),
                            "PostDate": post_date,
                            "PostDateApprox": post_date_approx,
                            "ScrapedAt": now_utc,
                        }
                    )

                if post_urn and post_urn in activity_fallback:
                    fb = activity_fallback[post_urn]
                    if not post_impressions:
                        post_impressions = fb.get("PostImpressions", "")
                    if not page_reaction_count:
                        page_reaction_count = fb.get("PostReactions", "")
                    if not page_comment_count:
                        page_comment_count = fb.get("PostComments", "")
                    if not post_content:
                        post_content = fb.get("PostContent", "")
                    if not post_date:
                        post_date = fb.get("PostDate", "")
                        if post_date and not post_date_approx:
                            post_date_approx = _approx_date_from_relative(post_date, now_utc)
                    _log(
                        "  applied activity fallback: "
                        f"reactions={page_reaction_count or 'n/a'} "
                        f"comments={page_comment_count or 'n/a'}"
                    )

                # If modal did not open, keep one aggregate row so this post is still present
                # in Post_Engagement with at least total reaction count.
                if not reactors and page_reaction_count:
                    rows_out.append(
                        {
                            "PostLink": normalized_post_link,
                            "PostUrn": post_urn,
                            "ReactorName": "__AGGREGATE_ONLY__",
                            "ReactorProfileUrl": "",
                            "ReactionType": "AGGREGATE_ONLY",
                            "ReactionCount": page_reaction_count,
                            "IsAggregateOnly": "1",
                            "PostDate": post_date,
                            "PostDateApprox": post_date_approx,
                            "Date": now_utc,
                        }
                    )
                    _log(f"  added aggregate engagement row with ReactionCount={page_reaction_count}")

                metrics_out.append(
                    {
                        "PostLink": normalized_post_link,
                        "PostUrn": post_urn,
                        "PostImpressions": post_impressions,
                        "PostReactions": page_reaction_count or str(len(reactors)),
                        "PostComments": page_comment_count or str(len(comments)),
                        "PostContent": post_content,
                        "PostDate": post_date,
                        "PostDateApprox": post_date_approx,
                        "ScrapedAt": now_utc,
                    }
                )
            except Exception as exc:
                _log(f"  skip post: {exc}")
            finally:
                delay_used = _sleep_ms(delay_ms_min, delay_ms_max)
                if delay_used > 0:
                    _log(f"  delay {delay_used}ms")
            _log(
                f"Progress: processed {idx}/{len(post_links)} posts | "
                f"reactions={len(rows_out)} comments={len(comments_out)}"
            )

        context.close()
        browser.close()

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    comments_output_csv.parent.mkdir(parents=True, exist_ok=True)
    metrics_output_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "PostLink",
        "PostUrn",
        "ReactorName",
        "ReactorProfileUrl",
        "ReactionType",
        "ReactionCount",
        "IsAggregateOnly",
        "PostDate",
        "PostDateApprox",
        "Date",
    ]
    with output_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows_out)

    comment_fieldnames = [
        "PostLink",
        "PostUrn",
        "CommenterName",
        "CommenterProfileUrl",
        "CommentText",
        "CommentDate",
        "CommentDateApprox",
        "PostDate",
        "PostDateApprox",
        "ScrapedAt",
    ]
    with comments_output_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=comment_fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(comments_out)

    metrics_fieldnames = [
        "PostLink",
        "PostUrn",
        "PostImpressions",
        "PostReactions",
        "PostComments",
        "PostContent",
        "PostDate",
        "PostDateApprox",
        "ScrapedAt",
    ]
    with metrics_output_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=metrics_fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(metrics_out)

    unknown_reactions = sum(1 for r in rows_out if (r.get("ReactionType") or "").strip().upper() == "UNKNOWN")
    _log(f"Wrote {len(rows_out)} reaction rows to {output_csv}")
    _log(f"Wrote {len(comments_out)} comment rows to {comments_output_csv}")
    _log(f"Wrote {len(metrics_out)} post metric rows to {metrics_output_csv}")
    _log(f"UNKNOWN reactions: {unknown_reactions} / {len(rows_out)}")


def init_login(storage_state: Path, backend: str) -> None:
    sync_playwright = _load_backend(backend)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
        input("Log in to LinkedIn in the opened browser, then press Enter here to save session... ")
        storage_state.parent.mkdir(parents=True, exist_ok=True)
        context.storage_state(path=str(storage_state))
        print(f"Saved login state to {storage_state}")
        context.close()
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrape reactions/comments on your own LinkedIn posts.")
    parser.add_argument("--output", default="output/Post_Engagement.csv", help="Output CSV path")
    parser.add_argument("--comments-output", default="output/Post_Comments.csv", help="Comments output CSV path")
    parser.add_argument("--metrics-output", default="output/Post_Metrics.csv", help="Post metrics output CSV path")
    parser.add_argument("--storage-state", default=".secrets/linkedin_storage_state.json", help="Playwright/Patchright storage state JSON")
    parser.add_argument("--backend", choices=["playwright", "patchright"], default="playwright")
    parser.add_argument("--headless", action="store_true", help="Run browser headless")
    parser.add_argument("--activity-url", default="https://www.linkedin.com/me/recent-activity/all/", help="Activity page URL for collecting your post links")
    parser.add_argument("--input-post-links", default="", help="Optional txt/csv of post links instead of scanning activity page")
    parser.add_argument("--max-posts", type=int, default=20, help="Maximum posts to process (0 = no limit)")
    parser.add_argument("--max-reactors-per-post", type=int, default=0, help="Maximum reactors per post (0 = no limit)")
    parser.add_argument("--max-comments-per-post", type=int, default=0, help="Maximum comments per post (0 = no limit)")
    parser.add_argument("--delay-ms", type=int, default=None, help="Fixed delay between posts in ms (overrides min/max)")
    parser.add_argument("--delay-ms-min", type=int, default=4000, help="Minimum delay between posts in ms")
    parser.add_argument("--delay-ms-max", type=int, default=9000, help="Maximum delay between posts in ms")
    parser.add_argument("--append", action="store_true", help="Append new rows to existing output files")
    parser.add_argument("--resume", action="store_true", help="Resume by skipping posts already in metrics output (implies --append)")
    parser.add_argument("--include-reposts", action="store_true", help="Include reposts/reshares (default: skip reposts)")
    parser.add_argument("--init-login", action="store_true", help="Open browser for manual login and save session state")
    args = parser.parse_args()

    output_csv = Path(args.output).resolve()
    comments_output_csv = Path(args.comments_output).resolve()
    metrics_output_csv = Path(args.metrics_output).resolve()
    storage_state = Path(args.storage_state).resolve()
    input_post_links = Path(args.input_post_links).resolve() if args.input_post_links else None

    if args.init_login:
        init_login(storage_state, args.backend)
        return 0

    if not storage_state.exists():
        raise SystemExit(
            f"Storage state not found: {storage_state}\n"
            "Run with --init-login first."
        )
    if args.max_posts < 0:
        raise SystemExit("--max-posts must be >= 0")
    if args.max_reactors_per_post < 0:
        raise SystemExit("--max-reactors-per-post must be >= 0")
    if args.max_comments_per_post < 0:
        raise SystemExit("--max-comments-per-post must be >= 0")
    if args.delay_ms is not None and args.delay_ms < 0:
        raise SystemExit("--delay-ms must be >= 0")
    if args.delay_ms_min < 0 or args.delay_ms_max < 0:
        raise SystemExit("Delay values must be >= 0")
    if args.delay_ms_min > args.delay_ms_max:
        raise SystemExit("--delay-ms-min must be <= --delay-ms-max")
    delay_ms_min = args.delay_ms_min
    delay_ms_max = args.delay_ms_max
    if args.delay_ms is not None:
        delay_ms_min = args.delay_ms
        delay_ms_max = args.delay_ms

    scrape_post_engagement(
        output_csv=output_csv,
        comments_output_csv=comments_output_csv,
        metrics_output_csv=metrics_output_csv,
        storage_state=storage_state,
        backend=args.backend,
        headless=args.headless,
        activity_url=args.activity_url,
        input_post_links=input_post_links,
        max_posts=args.max_posts,
        max_reactors_per_post=args.max_reactors_per_post,
        max_comments_per_post=args.max_comments_per_post,
        delay_ms_min=delay_ms_min,
        delay_ms_max=delay_ms_max,
        append=args.append or args.resume,
        resume=args.resume,
        include_reposts=args.include_reposts,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
