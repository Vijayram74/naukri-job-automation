"""
Filter and rank scraped Naukri jobs.

Pipeline:
  1. Parse posting dates with hourly precision
  2. Data-role relevance gate — drop non-data titles
  3. Hard gate — exclude jobs requiring >5 years experience
  4. Score by weighted formula: skills (0.50) + recency (0.25) + experience (0.15) + freshness (0.10)
  5. Apply seniority penalty (not hard exclusion)
  6. Exclude previously applied jobs (from persistent history)
  7. Rank by final_score DESC → select top N
"""

import os
import re
from datetime import datetime, timedelta

import pandas as pd

from config import get_config
from history import is_already_applied, load_applied_set
from utils import init_utf8

init_utf8()


# ── Date parsing with hourly precision ───────────────────────────────────


def parse_hours_ago(date_str) -> float:
    """
    Parse Naukri relative date strings to exact/fractional hours elapsed.
    Lower number = more recently posted.
    """
    if not date_str or pd.isna(date_str):
        return 72.0  # Default: assume ~3 days ago for missing dates

    s = str(date_str).strip().lower()

    try:
        if s in ("just now", "few seconds ago", "moment ago"):
            return 0.1
        elif s == "today":
            return 4.0
        elif s == "yesterday":
            return 24.0
        elif "hour" in s:
            m = re.search(r"(\d+)", s)
            return float(m.group(1)) if m else 1.0
        elif "day" in s:
            m = re.search(r"(\d+)", s)
            days = int(m.group(1)) if m else 1
            return float(days * 24)
        elif "week" in s:
            m = re.search(r"(\d+)", s)
            weeks = int(m.group(1)) if m else 1
            return float(weeks * 7 * 24)
        elif "month" in s:
            m = re.search(r"(\d+)", s)
            months = int(m.group(1)) if m else 1
            return float(months * 30 * 24)
        else:
            return 72.0  # Unknown format — assume ~3 days
    except Exception:
        return 72.0


def format_recency(hours: float) -> str:
    """Return a human-readable recency label."""
    if hours < 1:
        return "< 1 hr ago"
    elif hours < 24:
        return f"{int(hours)}h ago"
    elif hours < 48:
        return "1 day ago"
    else:
        days = int(hours // 24)
        return f"{days} days ago"


# ── Relevance gate ────────────────────────────────────────────────────────


def is_data_role(title: str, keywords: list) -> bool:
    """Return True if the job title matches at least one data-role keyword."""
    title_lower = str(title).lower()
    return any(kw in title_lower for kw in keywords)


# ── Experience parsing ────────────────────────────────────────────────────


def parse_max_experience(exp_str: str) -> float:
    """
    Parse Naukri experience strings and return the maximum years required.
    Examples: '0-1 Yrs' -> 1.0, '2-5 Yrs' -> 5.0, 'Fresher' -> 0.0
    Returns NaN for unparseable strings (unknown experience).
    """
    if not exp_str or pd.isna(exp_str):
        return float("nan")
    s = str(exp_str).strip().lower()
    if "fresher" in s:
        return 0.0
    m = re.search(r"(\d+)\s*[-–to]+\s*(\d+)", s)
    if m:
        return float(m.group(2))
    m = re.search(r"(\d+)", s)
    if m:
        return float(m.group(1))
    return float("nan")


# ── Improved Scoring ─────────────────────────────────────────────────────


def score_job(row, skill_weights: dict, seniority_keywords: list,
              candidate_skills: set = None,
              max_hours: float = 168.0,
              w_skill: float = 0.50, w_recency: float = 0.25,
              w_experience: float = 0.15, w_freshness: float = 0.10):
    """
    Score a job on 0-100 using a configurable weighted formula:
      final = skill_norm*w_skill + recency*w_recency
              + experience*w_experience + freshness*w_freshness
              - seniority_penalty

    Parameters
    ----------
    candidate_skills : set, optional
        Lowercase skill keys the candidate actually has.  Skills found in the
        job text that are NOT in this set are counted as ``missing_skills``.
        Pass None to skip missing-skills computation.

    Returns
    -------
    tuple[float, list[str], list[str]]
        (score, matched_skills, missing_skills)
    """
    title = str(row["title"]).lower()
    experience = str(row.get("experience", "")).lower()
    hours_ago = float(row.get("hours_ago", 72.0))
    description = str(row.get("description", "")).lower()
    full_text = " ".join([
        title,
        str(row.get("company", "")).lower(),
        str(row.get("location", "")).lower(),
        description,
    ])

    # 1. Skill keyword matches (raw score, capped at 60)
    skill_raw = 0
    matched = []
    for skill, pts in skill_weights.items():
        if skill in full_text:
            skill_raw += pts
            matched.append(skill)
    skill_raw = min(skill_raw, 60)
    skill_norm = (skill_raw / 60.0) * 100  # Normalize to 0-100

    # Compute missing skills: in job text but not in the candidate's skill set
    if candidate_skills:
        missing = [s for s in matched if s not in candidate_skills]
    else:
        missing = []

    # 2. Recency score: 100 for just posted, 0 for >= max_hours
    recency = max(0, 100 - (hours_ago / max_hours) * 100)

    # 3. Experience score
    if "fresher" in experience or "0-" in experience or "0 -" in experience:
        exp_score = 100
    elif "1-" in experience or "1 -" in experience:
        exp_score = 80
    elif "2-" in experience or "2 -" in experience:
        exp_score = 60
    elif "3-" in experience or "3 -" in experience:
        exp_score = 40
    else:
        exp_score = 20  # Unknown or higher

    # 4. Freshness bonus
    if hours_ago < 4:  # Today
        freshness = 100
    elif hours_ago < 24:  # Yesterday
        freshness = 75
    elif hours_ago < 72:  # < 3 days
        freshness = 50
    else:
        freshness = 0

    # 5. Seniority penalty (reduced from 15 to 10 since we no longer hard-exclude)
    penalty = 10 if any(kw in title for kw in seniority_keywords) else 0

    # Weighted combination using configurable weights
    final = (
        w_skill * skill_norm +
        w_recency * recency +
        w_experience * exp_score +
        w_freshness * freshness
        - penalty
    )

    return max(0, min(round(final, 1), 100)), matched, missing


def recommendation_label(score: float) -> str:
    if score >= 55:
        return "HIGH PRIORITY"
    elif score >= 35:
        return "REVIEW"
    else:
        return "LOW PRIORITY"


# ── Main filter function ─────────────────────────────────────────────────


def filter_jobs(config=None):
    """
    Read scraped jobs CSV, apply data-role gate, exclude already applied jobs,
    score with improved weighted formula, and write top N.
    """
    if config is None:
        config = get_config()

    fc = config.filter
    input_csv = config.paths.scraped_jobs
    output_csv = config.paths.top_jobs
    history_csv = config.paths.applied_history

    if not os.path.exists(input_csv):
        print(f"✗ Input file {input_csv} not found. Run scraper first.")
        return

    # Load
    df = pd.read_csv(input_csv)
    print(f"📂 Total jobs in CSV: {len(df)}")

    # Step 1 — Recency filter with hourly precision
    df["hours_ago"] = df["posted_date"].apply(parse_hours_ago)
    df["days_ago"] = df["hours_ago"].apply(lambda h: round(h / 24.0, 1))

    max_hours = fc.max_days_old * 24
    recent = df[df["hours_ago"] <= max_hours].copy()
    if recent.empty:
        print(f"\n✗ No jobs posted within the last {fc.max_days_old} days ({max_hours} hours).")
        print("  Re-run scraping to refresh posting dates.")
        return

    print(f"📅 Jobs from last {fc.max_days_old} days: {len(recent)}")

    # Step 2 — Data-role relevance gate
    data = recent[recent["title"].apply(
        lambda t: is_data_role(t, fc.data_role_keywords)
    )].copy()

    dropped_non_data = len(recent) - len(data)
    if dropped_non_data > 0:
        print(f"🚫 Dropped {dropped_non_data} non-data-role jobs")

    if data.empty:
        print("\n✗ No data-related jobs found in recent listings.")
        print("  Broaden search roles or data_role_keywords in config.yaml.")
        return

    print(f"🎯 Data-related jobs remaining: {len(data)}")

    # Step 3 — Drop external-apply-only jobs (redirect to company site)
    if "apply_type" in data.columns:
        ext_count = (data["apply_type"].str.lower() == "external").sum()
        if ext_count > 0:
            data = data[data["apply_type"].str.lower() != "external"].copy()
            print(f"🚫 Dropped {ext_count} external-apply-only jobs (company site redirect)")
    if data.empty:
        print("\n✗ No direct-apply jobs remain after filtering external redirects.")
        return

    # Step 4 — Hard gate: exclude jobs requiring >5 years experience
    # NaN (unknown experience) passes through — only drop confirmed >5yr
    data["max_exp"] = data["experience"].apply(parse_max_experience)
    over_exp = data[data["max_exp"] > 5]
    if len(over_exp) > 0:
        data = data[~(data["max_exp"] > 5)].copy()
        print(f"🚫 Dropped {len(over_exp)} jobs requiring >5 years experience")

    # Step 4 — Score skills & relevance with improved formula
    candidate_skills = set(getattr(config.profile, "candidate_skills", []))
    results = data.apply(
        lambda row: score_job(row, fc.skill_weights, fc.seniority_penalty_keywords,
                              candidate_skills=candidate_skills,
                              max_hours=max_hours,
                              w_skill=fc.weight_skill, w_recency=fc.weight_recency,
                              w_experience=fc.weight_experience, w_freshness=fc.weight_freshness),
        axis=1,
    )
    data["match_score"] = results.apply(lambda x: x[0])
    data["matched_skills"] = results.apply(
        lambda x: ", ".join(x[1]) if x[1] else ""
    )
    data["missing_skills"] = results.apply(
        lambda x: ", ".join(x[2]) if x[2] else ""
    )
    data["recommendation"] = data["match_score"].apply(recommendation_label)

    # Step 5 — Check against previously applied history and exclude duplicates
    applied_urls, applied_pairs = load_applied_set(history_csv)
    initial_candidates = len(data)
    data["already_applied"] = data.apply(
        lambda r: is_already_applied(
            url=str(r.get("url", "")),
            company=str(r.get("company", "")),
            title=str(r.get("title", "")),
            applied_urls=applied_urls,
            applied_pairs=applied_pairs,
        ),
        axis=1,
    )
    data = data[~data["already_applied"]].copy()
    excluded_count = initial_candidates - len(data)
    if excluded_count > 0:
        print(f"♻️  Excluded {excluded_count} previously applied jobs from shortlist")

    if data.empty:
        print("\n✓ All recent matching jobs have already been applied to!")
        return

    # Step 6 — Rank by final_score DESC (single sort, not dual-key)
    data = data.sort_values(by=["match_score"], ascending=[False])
    data["recency_display"] = data["hours_ago"].apply(format_recency)

    # Select top N (default 50)
    top = data.head(fc.top_n).copy()

    # Prepare output
    cols = [
        "title", "company", "location", "experience",
        "posted_date", "recency_display", "hours_ago",
        "match_score", "matched_skills", "missing_skills", "recommendation", "url",
    ]
    if "description" in top.columns:
        cols.append("description")
    out = top[[c for c in cols if c in top.columns]].reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))

    os.makedirs(os.path.dirname(output_csv) or ".", exist_ok=True)
    out.to_csv(output_csv, index=False, encoding="utf-8")

    # Display
    print(f"\n✓ Top {len(out)} data-role jobs saved to {output_csv}")
    print(
        f"\n{'Rank':<5} {'Title':<33} {'Company':<20} "
        f"{'Recency':<12} {'Score':<6} {'Priority':<14}"
    )
    print("=" * 95)
    for _, row in out.iterrows():
        print(
            f"{row['rank']:<5} {str(row['title'])[:31]:<33} "
            f"{str(row['company'])[:18]:<20} "
            f"{str(row['recency_display']):<12} "
            f"{row['match_score']:<6} {row['recommendation']:<14}"
        )

    print(f"\n📋 Summary:")
    print(f"  • Total in CSV:            {len(df)}")
    print(f"  • Recent ({fc.max_days_old} days):          {len(recent)}")
    print(f"  • Non-data roles dropped:  {dropped_non_data}")
    print(f"  • Already applied excluded:{excluded_count}")
    print(f"  • Eligible jobs ranked:    {len(data)}")
    print(f"  • Top {len(out)} selected")
    print(f"  • Avg match score:         {out['match_score'].mean():.1f}")
    print(f"  • HIGH PRIORITY jobs:      "
          f"{sum(out['recommendation'] == 'HIGH PRIORITY')}")
    print(f"  • REVIEW jobs:             "
          f"{sum(out['recommendation'] == 'REVIEW')}")

    # ── Skill Gap Report ──────────────────────────────────────────────────
    _print_skill_gap(data["missing_skills"], label="all eligible jobs")


# ── Reusable in-memory filter for pipeline ───────────────────────────────


def _print_skill_gap(missing_skills_series: "pd.Series", label: str = "jobs",
                     top_n: int = 10) -> None:
    """
    Aggregate and print the most common missing skills across a batch of jobs.

    Parameters
    ----------
    missing_skills_series : pd.Series
        Each value is a comma-separated string of missing skill keys (may be empty).
    label : str
        Human-readable label for the log message (e.g. role name or "all eligible jobs").
    top_n : int
        Number of top missing skills to display.
    """
    from collections import Counter
    counts: Counter = Counter()
    for entry in missing_skills_series.dropna():
        if entry:
            for skill in str(entry).split(", "):
                if skill.strip():
                    counts[skill.strip()] += 1

    if not counts:
        return

    total_jobs = missing_skills_series.notna().sum()
    print(f"\n  📉 Skill Gap Report ({label}, {total_jobs} jobs scored):")
    print(f"  {'Skill':<22} Missing in")
    print(f"  {'-'*22} {'-------'}")
    for skill, count in counts.most_common(top_n):
        pct = (count / total_jobs * 100) if total_jobs else 0
        print(f"  {skill:<22} {count} jobs ({pct:.0f}%)")
    print()


def filter_eligible_jobs(df: pd.DataFrame, config=None,
                         exclude_urls: set = None,
                         top_n: int = 50) -> pd.DataFrame:
    """
    Filter and rank jobs from a DataFrame, returning the top N eligible.

    Unlike filter_jobs(), this function:
      - Works on an in-memory DataFrame (no file I/O)
      - Accepts an exclude_urls set to skip already-processed jobs
      - Returns the ranked DataFrame instead of writing to CSV

    Parameters
    ----------
    df : pd.DataFrame
        Raw scraped jobs (title, company, location, experience, posted_date, url).
    config : Config, optional
    exclude_urls : set, optional
        URLs to exclude (already processed in this cycle).
    top_n : int
        Maximum number of top jobs to return.

    Returns
    -------
    pd.DataFrame
        Ranked eligible jobs with scoring columns, or empty DataFrame.
    """
    if config is None:
        config = get_config()

    fc = config.filter
    history_csv = config.paths.applied_history

    if df.empty:
        return pd.DataFrame()

    # Work on a copy
    data = df.copy()

    # Step 1 — Exclude already-processed URLs from this pipeline cycle
    if exclude_urls:
        before = len(data)
        data = data[~data["url"].isin(exclude_urls)].copy()
        excluded = before - len(data)
        if excluded > 0:
            print(f"  ♻️  Excluded {excluded} already-processed jobs")

    if data.empty:
        return pd.DataFrame()

    # Step 2 — Recency filter
    data["hours_ago"] = data["posted_date"].apply(parse_hours_ago)
    data["days_ago"] = data["hours_ago"].apply(lambda h: round(h / 24.0, 1))

    max_hours = fc.max_days_old * 24
    data = data[data["hours_ago"] <= max_hours].copy()
    if data.empty:
        return pd.DataFrame()

    # Step 3 — Data-role relevance gate
    data = data[data["title"].apply(
        lambda t: is_data_role(t, fc.data_role_keywords)
    )].copy()
    if data.empty:
        return pd.DataFrame()

    # Step 4 — Drop external-apply-only jobs (tagged during scraping)
    if "apply_type" in data.columns:
        before_ext = len(data)
        data = data[data["apply_type"].str.lower() != "external"].copy()
        dropped_ext = before_ext - len(data)
        if dropped_ext > 0:
            print(f"  Skipped {dropped_ext} external-apply-only jobs")
    if data.empty:
        return pd.DataFrame()

    # Step 5 — Experience gate (>5yr)
    data["max_exp"] = data["experience"].apply(parse_max_experience)
    data = data[~(data["max_exp"] > 5)].copy()

    # Step 6 — Exclude already-applied (from persistent history)
    applied_urls, applied_pairs = load_applied_set(history_csv)
    data["already_applied"] = data.apply(
        lambda r: is_already_applied(
            url=str(r.get("url", "")),
            company=str(r.get("company", "")),
            title=str(r.get("title", "")),
            applied_urls=applied_urls,
            applied_pairs=applied_pairs,
        ),
        axis=1,
    )
    data = data[~data["already_applied"]].copy()

    if data.empty:
        return pd.DataFrame()

    # Step 6 — Score & rank
    candidate_skills = set(getattr(config.profile, "candidate_skills", []))
    results = data.apply(
        lambda row: score_job(
            row, fc.skill_weights, fc.seniority_penalty_keywords,
            candidate_skills=candidate_skills,
            max_hours=max_hours,
            w_skill=fc.weight_skill, w_recency=fc.weight_recency,
            w_experience=fc.weight_experience, w_freshness=fc.weight_freshness,
        ),
        axis=1,
    )
    data["match_score"] = results.apply(lambda x: x[0])
    data["matched_skills"] = results.apply(
        lambda x: ", ".join(x[1]) if x[1] else ""
    )
    data["missing_skills"] = results.apply(
        lambda x: ", ".join(x[2]) if x[2] else ""
    )
    data["recommendation"] = data["match_score"].apply(recommendation_label)
    data["recency_display"] = data["hours_ago"].apply(format_recency)

    # Step 7 — Rank and take top N
    data = data.sort_values(by=["match_score"], ascending=[False])
    top = data.head(top_n).copy()
    top.insert(0, "rank", range(1, len(top) + 1))

    return top


if __name__ == "__main__":
    filter_jobs()
