"""
Persistent Applied Jobs History Manager.

Tracks all job applications across runs and days to prevent applying
to the same job multiple times and to exclude already-applied jobs
from the top-50 shortlist.
"""

import os
import re
import sys
from datetime import datetime
from typing import Optional, Set, Tuple
import pandas as pd

from utils import init_utf8

init_utf8()


# ── Module-level in-process cache ───────────────────────────────────────
# Populated on first load_applied_set() call and updated on every
# record_applied_job() call so the same process never sees stale data.
_cache_path: str = ""
_cache_urls: Set[str] = set()
_cache_pairs: Set[Tuple[str, str]] = set()


def normalize_url(url: str) -> str:
    """Normalize a Naukri job URL by stripping query params and tracking tokens."""
    if not url or not isinstance(url, str):
        return ""
    # Strip query parameters (?...) and anchors (#...)
    url = url.split("?")[0].split("#")[0].strip().lower()
    return url


def normalize_text(text: str) -> str:
    """Normalize text for reliable fuzzy/clean matching."""
    if not text or not isinstance(text, str):
        return ""
    # Strip non-alphanumeric except spaces, collapse multiple spaces
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(cleaned.split())


def get_default_history_path() -> str:
    """Get the default path to applied_history.csv."""
    from config import get_config
    return get_config().paths.applied_history


def load_applied_set(history_path: Optional[str] = None) -> Tuple[Set[str], Set[Tuple[str, str]]]:
    """
    Load applied history into fast in-memory sets.

    Returns the module-level cache if the same path was already loaded
    (avoids redundant disk reads within the same process).

    Returns
    -------
    tuple[set[str], set[tuple[str, str]]]
        - Set of normalized URLs
        - Set of (normalized_company, normalized_title) tuples
    """
    global _cache_path, _cache_urls, _cache_pairs
    path = history_path or get_default_history_path()

    # Return cached version if already loaded for this path
    if path == _cache_path and (_cache_urls or _cache_pairs or not os.path.exists(path)):
        return _cache_urls, _cache_pairs

    urls: Set[str] = set()
    pairs: Set[Tuple[str, str]] = set()

    if not os.path.exists(path):
        _cache_path, _cache_urls, _cache_pairs = path, urls, pairs
        return urls, pairs

    try:
        df = pd.read_csv(path, dtype=str)
        # Filter for applied / already_applied statuses
        eligible_statuses = {"applied", "already_applied", "confirmed"}
        if "status" in df.columns:
            mask = df["status"].str.lower().isin(eligible_statuses)
            df = df[mask]

        for _, row in df.iterrows():
            raw_url = str(row.get("url", ""))
            norm_u = normalize_url(raw_url)
            if norm_u:
                urls.add(norm_u)

            comp = normalize_text(str(row.get("company", "")))
            title = normalize_text(str(row.get("title", "")))
            if comp and title:
                pairs.add((comp, title))
    except Exception as e:
        print(f"⚠️  Error reading applied history from {path}: {e}")

    _cache_path, _cache_urls, _cache_pairs = path, urls, pairs
    return urls, pairs


def is_already_applied(url: str, company: str = "", title: str = "",
                       applied_urls: Optional[Set[str]] = None,
                       applied_pairs: Optional[Set[Tuple[str, str]]] = None,
                       history_path: Optional[str] = None) -> bool:
    """
    Check if a job has already been applied to.

    Checks both URL match and (company, title) match.
    """
    if applied_urls is None or applied_pairs is None:
        applied_urls, applied_pairs = load_applied_set(history_path)

    norm_u = normalize_url(url)
    if norm_u and norm_u in applied_urls:
        return True

    norm_c = normalize_text(company)
    norm_t = normalize_text(title)
    if norm_c and norm_t and (norm_c, norm_t) in applied_pairs:
        return True

    return False


def record_applied_job(url: str, title: str, company: str, status: str,
                       notes: str = "", history_path: Optional[str] = None) -> None:
    """
    Append an applied (or already_applied) job to the persistent history file.
    Also updates the module-level in-process cache so subsequent calls to
    is_already_applied() within the same run see this entry immediately.

    Uses direct CSV append (O(1)) instead of read-all → concat → rewrite (O(N²)).
    Header is written only if the file does not yet exist or is empty.
    """
    global _cache_urls, _cache_pairs
    path = history_path or get_default_history_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

    new_row = {
        "timestamp": datetime.now().isoformat(),
        "url": str(url).strip(),
        "title": str(title).strip(),
        "company": str(company).strip(),
        "status": str(status).strip(),
        "notes": str(notes).strip(),
    }

    # Update in-process cache immediately (prevents cross-batch duplicates)
    eligible_statuses = {"applied", "already_applied", "confirmed"}
    if status.lower() in eligible_statuses:
        norm_u = normalize_url(url)
        if norm_u:
            _cache_urls.add(norm_u)
        norm_c = normalize_text(company)
        norm_t = normalize_text(title)
        if norm_c and norm_t:
            _cache_pairs.add((norm_c, norm_t))

    # Append-only write — O(1), no read needed
    header_needed = not os.path.exists(path) or os.path.getsize(path) == 0
    pd.DataFrame([new_row]).to_csv(
        path, mode="a", index=False, encoding="utf-8", header=header_needed
    )


def get_history_summary(history_path: Optional[str] = None) -> dict:
    """Return summary counts of applied history."""
    path = history_path or get_default_history_path()
    if not os.path.exists(path):
        return {"total": 0, "applied": 0, "already_applied": 0}

    try:
        df = pd.read_csv(path, dtype=str)
        counts = df["status"].value_counts().to_dict() if "status" in df.columns else {}
        counts["total"] = len(df)
        return counts
    except Exception:
        return {"total": 0}


def seed_history_from_logs(history_path: Optional[str] = None) -> int:
    """
    Seed applied history from existing checkpoint.json and application_log.txt
    if history file doesn't exist yet.
    """
    from config import get_config
    cfg = get_config()
    target_path = history_path or cfg.paths.applied_history

    if os.path.exists(target_path) and os.path.getsize(target_path) > 50:
        return 0

    seeded = []
    seen_urls = set()

    # 1. From checkpoint.json
    cp_path = cfg.paths.checkpoint_file
    if os.path.exists(cp_path):
        import json
        try:
            with open(cp_path, "r", encoding="utf-8") as f:
                cp = json.load(f)
                jobs = cp.get("jobs", {})
                for u, info in jobs.items():
                    st = info.get("status", "")
                    if st in ("applied", "already_applied"):
                        norm_u = normalize_url(u)
                        if norm_u and norm_u not in seen_urls:
                            seen_urls.add(norm_u)
                            seeded.append({
                                "timestamp": info.get("timestamp") or datetime.now().isoformat(),
                                "url": u,
                                "title": info.get("title", ""),
                                "company": info.get("company", ""),
                                "status": st,
                                "notes": "seeded from checkpoint.json",
                            })
        except Exception:
            pass

    # 2. Write seeded entries
    if seeded:
        os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
        df = pd.DataFrame(seeded)
        df.to_csv(target_path, index=False, encoding="utf-8")
        print(f"📦 Seeded {len(seeded)} previous applied records into {target_path}")

    return len(seeded)
