"""
Naukri job scraper with multi-page pagination.

Collects job listings from Naukri.com across multiple roles, locations,
and result pages.  Uses shared auth and centralized config.
"""

import os
import random
import time
from playwright.sync_api import sync_playwright
import pandas as pd
import re

from config import get_config
from auth import login_to_naukri
from utils import (
    init_utf8,
    build_slug,
    log,
    STEALTH_BROWSER_ARGS,
    STEALTH_IGNORE_DEFAULT_ARGS,
    apply_stealth,
)

init_utf8()



def extract_jobs(page):
    """
    Extract job data from the current Naukri search results page.

    Tries multiple CSS selectors to handle Naukri's frequent layout changes.
    Returns a list of dicts with keys: title, company, location, experience,
    posted_date, url.
    """
    jobs = []
    try:
        # Try multiple selectors for job cards
        selectors = [
            "div.cust-job-tuple",
            "article[data-job-id]",
            "div[class*='job'][class*='tuple']",
            "div.jobTuple",
        ]

        cards = None
        for selector in selectors:
            try:
                cards = page.locator(selector)
                if cards.count() > 0:
                    break
            except Exception:
                continue

        if cards is None or cards.count() == 0:
            return jobs

        for i in range(min(cards.count(), 50)):
            try:
                card = cards.nth(i)
                title = company = location = experience = link = posted_date = ""

                try:
                    title = card.locator("a.title").inner_text(timeout=1000).strip()
                except Exception:
                    pass

                try:
                    company = card.locator("a.comp-name").inner_text(timeout=1000).strip()
                except Exception:
                    pass

                try:
                    location = card.locator("span.locWdth").inner_text(timeout=500).strip()
                except Exception:
                    pass

                try:
                    experience = card.locator("span.expwdth").inner_text(timeout=500).strip()
                except Exception:
                    pass

                try:
                    link = card.locator("a.title").get_attribute("href", timeout=1000)
                except Exception:
                    pass

                # Try to extract posting date
                try:
                    posted_date = card.locator("span.posted").inner_text(timeout=500).strip()
                except Exception:
                    try:
                        posted_date = card.locator("span.postedDate").inner_text(timeout=500).strip()
                    except Exception:
                        try:
                            card_text = card.inner_text(timeout=1000)
                            date_match = re.search(
                                r"\b(?:today|yesterday|just now|few seconds ago|\d+\s+(?:hour|day|week|month)s?\s+ago)\b",
                                card_text,
                                re.IGNORECASE,
                            )
                            posted_date = date_match.group(0) if date_match else "3 days ago"
                        except Exception:
                            posted_date = "3 days ago"

                # Try to extract skills tags or snippet from card
                description = ""
                try:
                    # Naukri card tags: ul.tags-gt li or span.tag-li or .row6
                    tag_nodes = card.locator("ul.tags-gt li, span.tag-li, div[class*='tag'] li, span[class*='tag']")
                    if tag_nodes.count() > 0:
                        tag_texts = [
                            tag_nodes.nth(t).inner_text(timeout=300).strip()
                            for t in range(min(tag_nodes.count(), 10))
                        ]
                        description = " ".join(t for t in tag_texts if t)
                except Exception:
                    pass

                if not description:
                    try:
                        # Job snippet on card
                        snippet = card.locator("span.job-desc, div.dang-inner-html, div[class*='job-desc']").inner_text(timeout=500).strip()
                        if snippet:
                            description = snippet
                    except Exception:
                        pass

                # Detect external-only jobs from the card itself.
                # Naukri shows badges like "Apply on Company Website" / "company site"
                # on search cards — we can read these without visiting the job page.
                apply_type = "direct"
                try:
                    card_text_lower = card.inner_text(timeout=800).lower()
                    external_signals = [
                        "apply on company website",
                        "apply on company site",
                        "company site",
                        "apply on employer",
                        "apply externally",
                    ]
                    if any(sig in card_text_lower for sig in external_signals):
                        apply_type = "external"
                except Exception:
                    pass

                # Only add if we got at least title and company
                if title and company:
                    jobs.append({
                        "title": title,
                        "company": company,
                        "location": location,
                        "experience": experience,
                        "posted_date": posted_date,
                        "url": link if link else "",
                        "description": description,
                        "apply_type": apply_type,
                    })
            except Exception:
                continue

    except Exception as e:
        print(f"  Error in extract_jobs: {e}")

    return jobs


def build_search_url(role: str, location: str, page_num: int = 1) -> str:
    """
    Build a Naukri search URL.

    Page 1: /data-analyst-jobs-in-bangalore
    Page 2: /data-analyst-jobs-in-bangalore-2
    """
    slug = build_slug(role)
    loc_slug = build_slug(location)
    url = f"https://www.naukri.com/{slug}-jobs-in-{loc_slug}"
    if page_num > 1:
        url += f"-{page_num}"
    return url


def search_jobs_paginated(page, role: str, location: str,
                          max_pages: int = 3, delay: int = 3):
    """
    Search for a role across multiple result pages.

    Parameters
    ----------
    page : playwright Page
    role : str
        Job role to search (e.g. "Data Analyst").
    location : str
        City name (e.g. "Bangalore").
    max_pages : int
        How many result pages to scrape (default 3).
    delay : int
        Seconds to wait between page loads.

    Returns
    -------
    list[dict]
        Aggregated job listings across all pages.
    """
    all_jobs = []
    consecutive_empty = 0

    for page_num in range(1, max_pages + 1):
        url = build_search_url(role, location, page_num)
        print(f"  \U0001f4c4 Page {page_num}/{max_pages} \u2014 {role} | {location}")

        jobs = []
        last_err = None
        for attempt in range(3):  # retry up to 3x with backoff
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                # Add ±20% jitter to appear more human-like
                jittered_ms = int(delay * 1000 * random.uniform(0.80, 1.20))
                page.wait_for_timeout(jittered_ms)
                jobs = extract_jobs(page)
                last_err = None
                break
            except Exception as e:
                last_err = e
                err_str = str(e).lower()
                if any(k in err_str for k in ("disconnected", "net::err", "timeout", "connection")):
                    wait_s = (attempt + 1) * 5
                    print(f"     \u26a0\ufe0f Network error (attempt {attempt+1}/3), retrying in {wait_s}s...")
                    time.sleep(wait_s)
                else:
                    break  # non-network error - don't retry

        if last_err is not None:
            print(f"     \u2717 Page {page_num} failed after retries: {last_err}")
            break

        if not jobs:
            consecutive_empty += 1
            print(f"     No results on page {page_num}")
            if consecutive_empty >= 2:
                break
            continue

        consecutive_empty = 0
        all_jobs.extend(jobs)
        print(f"     \u2713 {len(jobs)} jobs extracted (total: {len(all_jobs)})")

    return all_jobs


def scrape(config=None):
    """
    Main scraping entry point.

    Scrapes Naukri for all configured roles × locations × pages,
    deduplicates, and saves to CSV. Title filtering is handled by the
    scoring/ranking stage, not during scraping.
    """
    if config is None:
        config = get_config()

    roles = config.search.roles
    locations = config.search.locations
    max_pages = config.search.pages_per_role
    delay = config.search.delay_between_searches
    output_path = config.paths.scraped_jobs

    print(f"🔍 Scraping Naukri: {len(roles)} roles × "
          f"{len(locations)} locations × {max_pages} pages")
    print(f"   Output: {output_path}\n")

    with sync_playwright() as p:
        browser = p.chromium.launch_persistent_context(
            config.browser.profile_dir,
            headless=config.browser.headless,
            viewport={
                "width": config.browser.viewport_width,
                "height": config.browser.viewport_height,
            },
            args=STEALTH_BROWSER_ARGS,
            ignore_default_args=STEALTH_IGNORE_DEFAULT_ARGS,
        )
        apply_stealth(browser)
        page = browser.pages[0] if browser.pages else browser.new_page()

        # Login
        login_to_naukri(
            page,
            email=config.naukri_email,
            password=config.naukri_password,
        )

        all_jobs = []
        for role in roles:
            for location in locations:
                try:
                    jobs = search_jobs_paginated(
                        page, role, location,
                        max_pages=max_pages, delay=delay,
                    )
                    all_jobs.extend(jobs)
                except Exception as e:
                    print(f"  ✗ Search failed for {role} in {location}: {e}")

        if getattr(config.search, "scrape_full_description", False) and all_jobs:
            temp_df = pd.DataFrame(all_jobs).drop_duplicates(subset=["company", "title"])
            temp_df = enrich_job_descriptions(
                page, temp_df,
                max_jobs=getattr(config.search, "max_description_scrapes", 50),
            )
            all_jobs = temp_df.to_dict(orient="records")

        browser.close()

    # --- Post-processing ---
    df = pd.DataFrame(all_jobs)
    if df.empty:
        print("\n✗ No jobs collected.")
        return

    total_raw = len(df)

    # Deduplicate (no hard title exclusion — handled by scoring penalty)
    df = df.drop_duplicates(subset=["company", "title"])

    # Save
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    df.to_csv(output_path, index=False, encoding="utf-8")

    print(f"\n📊 Scraping complete:")
    print(f"   Raw listings:  {total_raw}")
    print(f"   After dedup:   {len(df)}")
    print(f"   Saved to:      {output_path}")


def scrape_job_description(page, url: str, timeout: int = 8000) -> str:
    """
    Navigate to a job listing URL and extract the full description text and key skills.

    Parameters
    ----------
    page : playwright Page
    url : str
        Direct URL to the job listing.
    timeout : int
        Max milliseconds to wait for page and selectors.

    Returns
    -------
    str
        Full text of job description, or empty string on failure.
    """
    if not url or not url.startswith("http"):
        return ""

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        page.wait_for_timeout(800)

        # Selectors for job description container on detail page
        selectors = [
            "section.job-desc-container",
            "div.styles_JDC__dang-inner-html",
            "div.dang-inner-html",
            "div[class*='job-desc']",
            "section[class*='job-desc']",
            "div.job-description",
        ]
        text = ""
        for selector in selectors:
            try:
                el = page.locator(selector).first
                if el.is_visible(timeout=1000):
                    t = el.inner_text().strip()
                    if len(t) > 30:
                        text = t
                        break
            except Exception:
                continue

        # Also grab key skills tags if available on detail page
        try:
            skills_locator = page.locator("div.key-skill a, div[class*='styles_key-skill'] a, a.chip")
            if skills_locator.count() > 0:
                skills = [
                    skills_locator.nth(k).inner_text().strip()
                    for k in range(skills_locator.count())
                ]
                skill_line = "Key Skills: " + ", ".join(s for s in skills if s)
                text = f"{text}\n{skill_line}" if text else skill_line
        except Exception:
            pass

        return text
    except Exception:
        return ""


def enrich_job_descriptions(page, df: pd.DataFrame, max_jobs: int = 50,
                            delay: float = 1.0, log_file: str = None) -> pd.DataFrame:
    """
    Visit each job's detail page and populate the full job description text.

    Parameters
    ----------
    page : playwright Page
    df : pd.DataFrame
        DataFrame of scraped jobs.
    max_jobs : int
        Maximum number of jobs to fetch full descriptions for.
    delay : float
        Delay in seconds between page visits.
    log_file : str, optional

    Returns
    -------
    pd.DataFrame
        Updated DataFrame with enriched 'description' column.
    """
    if df.empty or "url" not in df.columns:
        return df

    log(f"  📄 Enriching up to {min(len(df), max_jobs)} jobs with full descriptions...", log_file)
    descriptions = list(df.get("description", [""] * len(df)))

    for i in range(min(len(df), max_jobs)):
        url = str(df.iloc[i].get("url", ""))
        current_desc = str(descriptions[i]) if i < len(descriptions) else ""
        if url and url.startswith("http") and len(current_desc) < 50:
            try:
                full_desc = scrape_job_description(page, url)
                if full_desc:
                    descriptions[i] = full_desc
            except Exception:
                pass
            if delay > 0:
                page.wait_for_timeout(int(delay * 1000))

    df["description"] = descriptions
    return df


def scrape_single_role(page, role: str, locations: list,
                       max_pages: int = 4, delay: int = 3,
                       scrape_full_description: bool = False,
                       max_description_scrapes: int = 50,
                       log_file: str = None) -> pd.DataFrame:
    """
    Scrape a single role across all locations.

    Unlike scrape(), this does NOT write to disk — it returns a DataFrame
    for the pipeline orchestrator to consume.  Deduplicates by (company, title).

    Parameters
    ----------
    page : playwright Page
        Already-authenticated browser page.
    role : str
        Single job role (e.g. "Data Analyst").
    locations : list[str]
        Cities to search in.
    max_pages : int
        Result pages to scrape per location.
    delay : int
        Seconds between page loads.
    scrape_full_description : bool
        If True, visit individual job detail pages to extract full description.
    max_description_scrapes : int
        Max jobs per role to fetch full description for.
    log_file : str, optional

    Returns
    -------
    pd.DataFrame
        Deduplicated job listings with columns:
        title, company, location, experience, posted_date, url, description.
    """
    all_jobs = []
    for location in locations:
        try:
            jobs = search_jobs_paginated(
                page, role, location,
                max_pages=max_pages, delay=delay,
            )
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"  ✗ Search failed for {role} in {location}: {e}")

    df = pd.DataFrame(all_jobs)
    if df.empty:
        return df

    before = len(df)
    df = df.drop_duplicates(subset=["company", "title"])
    if len(df) < before:
        print(f"  ♻️  Removed {before - len(df)} duplicates "
              f"→ {len(df)} unique jobs for '{role}'")

    if scrape_full_description:
        df = enrich_job_descriptions(
            page, df,
            max_jobs=max_description_scrapes,
            delay=1.0,
            log_file=log_file,
        )

    return df


# Allow running standalone
if __name__ == "__main__":
    scrape()

