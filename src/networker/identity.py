"""Identity and LinkedIn URL normalization helpers."""

from __future__ import annotations

import re
from urllib.parse import urlparse


def normalize_text(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


def normalize_url(url: str) -> str:
    text = (url or "").strip()
    if not text:
        return ""
    text = text.replace("http://", "https://")
    if not text.startswith("https://"):
        text = "https://" + text.lstrip("/")
    text = text.split("?", 1)[0].split("#", 1)[0]
    return text.rstrip("/")


def normalize_url_key(url: str) -> str:
    norm = normalize_url(url)
    if not norm:
        return ""
    parsed = urlparse(norm)
    return f"{parsed.netloc.lower()}{parsed.path.lower().rstrip('/')}"


def extract_linkedin_handle(url: str) -> str:
    norm = normalize_url(url).lower()
    m = re.search(r"/in/([^/?#]+)", norm)
    return m.group(1).strip() if m else ""


def parse_profile_urls(value: str) -> list[str]:
    urls: list[str] = []
    for raw in re.split(r"[,;]", value or ""):
        cleaned = normalize_url(raw)
        if cleaned:
            urls.append(cleaned)
    return urls


def looks_like_member_id_handle(handle: str) -> bool:
    h = (handle or "").strip().lower()
    return h.startswith("aco") and len(h) >= 12


def person_key(name: str, profile_url: str) -> str:
    handle = extract_linkedin_handle(profile_url)
    if handle and not looks_like_member_id_handle(handle):
        return f"h:{handle}"
    nm = normalize_text(name)
    return f"n:{nm}" if nm else ""


def resolve_person_key(name: str, profile_url: str, network_by_name: dict[str, set[str]]) -> tuple[str, str]:
    key = person_key(name, profile_url)
    if key.startswith("h:"):
        return key, "handle_exact"
    nm = normalize_text(name)
    if not nm:
        return key, "unknown"
    candidates = network_by_name.get(nm, set())
    if len(candidates) == 1:
        return next(iter(candidates)), "name_unique"
    if len(candidates) > 1:
        return key, "name_ambiguous"
    return key, "name_unmatched"
