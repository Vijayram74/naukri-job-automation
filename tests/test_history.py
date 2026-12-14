import os
import pytest
from history import (
    normalize_url,
    normalize_text,
    record_applied_job,
    is_already_applied,
    load_applied_set,
)


def test_normalize_url():
    url = "https://www.naukri.com/job-listings-data-analyst-12345?src=search&sid=abc#section"
    normalized = normalize_url(url)
    assert normalized == "https://www.naukri.com/job-listings-data-analyst-12345"


def test_normalize_text():
    assert normalize_text("  Senior  Data Analyst! (Python & SQL)  ") == "senior data analyst python sql"


def test_record_and_check_applied(tmp_path):
    history_csv = str(tmp_path / "applied_history.csv")
    url = "https://www.naukri.com/job-listings-test-1"
    company = "Alpha Analytics"
    title = "Junior Data Analyst"

    # Initially not applied
    assert is_already_applied(url, company, title, history_path=history_csv) is False

    # Record application (url, title, company, status, notes, history_path)
    record_applied_job(url, title, company, status="applied", history_path=history_csv)
    assert os.path.exists(history_csv)

    # Now should be detected as applied by URL
    assert is_already_applied(url, company, title, history_path=history_csv) is True

    # Also detected with URL query parameters attached
    assert is_already_applied(url + "?src=seo", company, title, history_path=history_csv) is True

    # Preloaded set test
    urls, pairs = load_applied_set(history_csv)
    assert len(urls) >= 1
    assert normalize_url(url) in urls
    assert is_already_applied(url, company, title, applied_urls=urls, applied_pairs=pairs) is True
