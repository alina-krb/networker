"""Shared analytics helpers."""

from __future__ import annotations

import re
from collections import Counter

from networker.identity import normalize_text, normalize_url


SENIORITY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("founder", ("founder", "co-founder", "entrepreneur", "owner")),
    ("c_level", ("ceo", "cto", "cfo", "coo", "cmo", "chief")),
    ("vp", ("vp", "vice president", "svp", "evp")),
    ("director", ("director", "head of")),
    ("manager", ("manager", "lead", "principal")),
    ("senior_ic", ("senior", "staff", "expert", "specialist", "consultant")),
    ("junior", ("intern", "junior", "student", "assistant", "trainee")),
]

FUNCTION_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("legal", ("legal", "law", "counsel", "attorney", "jurist", "compliance")),
    ("engineering", ("engineer", "developer", "software", "architect", "devops", "backend", "frontend")),
    ("product", ("product", "pm ", "product manager")),
    ("marketing", ("marketing", "brand", "content", "growth", "seo", "communication")),
    ("sales", ("sales", "account executive", "business development", "partnership")),
    ("finance", ("finance", "invest", "analyst", "accounting", "controller", "cfo")),
    ("data_ai", ("data", "ai", "machine learning", "ml", "analytics", "scientist")),
    ("operations", ("operations", "ops", "supply chain", "program manager")),
    ("hr", ("talent", "recruit", "people ops", "human resources")),
]

COUNTRY_HINTS = (
    "france",
    "united states",
    "usa",
    "canada",
    "germany",
    "uk",
    "united kingdom",
    "india",
    "spain",
    "italy",
    "netherlands",
    "belgium",
    "switzerland",
)

COUNTRY_STOPWORDS = {
    "mba",
    "phd",
    "m.sc",
    "b.sc",
    "ai",
    "ml",
}

COUNTRY_ALIASES = {
    "france": "france",
    "francais": "france",
    "françe": "france",
    "united states": "united states",
    "usa": "united states",
    "u.s.a": "united states",
    "us": "united states",
    "united kingdom": "united kingdom",
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "germany": "germany",
    "deutschland": "germany",
    "canada": "canada",
    "india": "india",
    "pakistan": "pakistan",
    "israel": "israel",
    "spain": "spain",
    "espana": "spain",
    "españa": "spain",
    "italy": "italy",
    "italia": "italy",
    "netherlands": "netherlands",
    "holland": "netherlands",
    "belgium": "belgium",
    "belgique": "belgium",
    "switzerland": "switzerland",
    "suisse": "switzerland",
}

CITY_TO_COUNTRY = {
    "paris": "france",
    "lyon": "france",
    "marseille": "france",
    "berlin": "germany",
    "munich": "germany",
    "hamburg": "germany",
    "london": "united kingdom",
    "manchester": "united kingdom",
    "new york": "united states",
    "san francisco": "united states",
    "los angeles": "united states",
    "austin": "united states",
    "boston": "united states",
    "chicago": "united states",
    "toronto": "canada",
    "montreal": "canada",
    "vancouver": "canada",
    "mumbai": "india",
    "bangalore": "india",
    "bengaluru": "india",
    "delhi": "india",
    "hyderabad": "india",
    "tel aviv": "israel",
}

REGION_TO_COUNTRY = {
    "ile-de-france": "france",
    "ile de france": "france",
    "bavaria": "germany",
    "california": "united states",
    "new york state": "united states",
    "england": "united kingdom",
    "scotland": "united kingdom",
}


def classify_by_keywords(text: str, rules: list[tuple[str, tuple[str, ...]]], default: str = "other") -> str:
    hay = normalize_text(text)
    if not hay:
        return default
    padded = f" {hay} "
    for label, keywords in rules:
        for kw in keywords:
            if f" {normalize_text(kw)} " in padded:
                return label
    return default


def parse_followers_count(raw: str) -> int:
    text = normalize_text(raw).replace(",", "")
    if not text:
        return 0
    m = re.search(r"(\d+(?:\.\d+)?)\s*([kmb])?", text, flags=re.IGNORECASE)
    if not m:
        return 0
    value = float(m.group(1))
    suffix = (m.group(2) or "").lower()
    if suffix == "k":
        value *= 1_000
    elif suffix == "m":
        value *= 1_000_000
    elif suffix == "b":
        value *= 1_000_000_000
    return int(value)


def follower_tier(count: int) -> str:
    if count >= 10_000:
        return "macro_10k_plus"
    if count >= 1_000:
        return "mid_1k_10k"
    if count > 0:
        return "micro_lt_1k"
    return "unknown"


def location_country(location: str) -> str:
    text = (location or "").strip()
    if not text:
        return "unknown"
    lower = normalize_text(text)
    if any(noise in lower for noise in ("cookie policy", "privacy policy", "terms", "sign in")):
        return "unknown"
    for alias, canonical in COUNTRY_ALIASES.items():
        if f" {alias} " in f" {lower} ":
            return canonical
    parts = [p.strip() for p in text.split(",") if p.strip()]
    normalized_parts = [normalize_text(p) for p in parts if normalize_text(p)]

    # Try direct aliases/regions/cities from any component.
    for part in normalized_parts:
        if part in COUNTRY_ALIASES:
            return COUNTRY_ALIASES[part]
        if part in REGION_TO_COUNTRY:
            return REGION_TO_COUNTRY[part]
        if part in CITY_TO_COUNTRY:
            return CITY_TO_COUNTRY[part]

    # Tail fallback.
    if not normalized_parts:
        return "unknown"
    tail = normalized_parts[-1]
    if not tail or len(tail) > 40 or any(x in tail for x in ("|", "/")) or tail in COUNTRY_STOPWORDS:
        return "unknown"
    if tail in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[tail]
    return "unknown"


def company_cluster(company: str, title_text: str) -> str:
    c = normalize_text(company)
    t = normalize_text(title_text)
    merged = f"{c} {t}".strip()
    if not merged:
        return "unknown"
    if any(k in merged for k in ("freelance", "self-employed", "independent", "solopreneur")):
        return "freelance"
    if any(k in merged for k in ("startup", "founder", "co-founder")):
        return "startup"
    if any(k in merged for k in ("inc", "corp", "group", "bank", "university", "government", "ministry")):
        return "corporate"
    return "other"


def identity_key(full_name: str, profile_url: str) -> str:
    url = normalize_url(profile_url)
    if url:
        return f"url:{url.lower()}"
    name = normalize_text(full_name)
    return f"name:{name}" if name else ""


TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("ai_agents", ("agent", "multi-agent", "agentic", "orchestrat", "autonomous")),
    ("rag_knowledge", ("rag", "retrieval", "knowledge base", "vector", "embedding")),
    ("ai_leadership", ("leadership", "executive", "enterprise ai", "organisation", "organization", "roadmap")),
    ("ai_tools", ("chatgpt", "gemini", "perplexity", "openai", "microsoft", "google workspace", "cursor", "bootcamp", "course", "curriculum")),
    ("event_personal", ("event", "hackathon", "tonight", "conference", "meetup")),
    ("startup_founder", ("startup", "fundrais", "venture", "seed round", "series a")),
]


def classify_topics(text: str, rules: list[tuple[str, tuple[str, ...]]] | None = None) -> list[str]:
    if rules is None:
        rules = TOPIC_RULES
    hay = normalize_text(text)
    if not hay:
        return []
    topics: list[str] = []
    for label, keywords in rules:
        for kw in keywords:
            if normalize_text(kw) in hay:
                topics.append(label)
                break
    return topics or ["other"]


def engagement_depth_score(comment_events: int, reacted_posts_count: int) -> int:
    return comment_events * 5 + reacted_posts_count * 2


def assign_tier(rank_pct: float) -> str:
    if rank_pct <= 0.05:
        return "superfan"
    if rank_pct <= 0.20:
        return "regular"
    if rank_pct <= 0.50:
        return "casual"
    return "passerby"


def safe_int(text: str) -> int:
    cleaned = (text or "").strip().replace(",", "")
    try:
        return int(cleaned)
    except Exception:
        return 0


def pct(count: int, total: int) -> str:
    if total == 0:
        return "0%"
    return f"{round(count / total * 100)}%"


def top_counter_lines(counter: Counter[str], top_n: int = 10) -> list[str]:
    lines: list[str] = []
    for label, count in counter.most_common(top_n):
        lines.append(f"- {label}: {count}")
    return lines
