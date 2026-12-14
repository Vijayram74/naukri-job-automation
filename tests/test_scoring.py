import math
import pytest
from filter_top_jobs import (
    parse_hours_ago,
    format_recency,
    is_data_role,
    parse_max_experience,
    score_job,
    recommendation_label,
)
from config import get_config


def test_parse_hours_ago():
    assert parse_hours_ago("just now") == 0.1
    assert parse_hours_ago("today") == 4.0
    assert parse_hours_ago("yesterday") == 24.0
    assert parse_hours_ago("2 Hours Ago") == 2.0
    assert parse_hours_ago("3 Days Ago") == 72.0
    assert parse_hours_ago("1 Week Ago") == 168.0
    assert parse_hours_ago(None) == 72.0


def test_format_recency():
    assert format_recency(0.5) == "< 1 hr ago"
    assert format_recency(5.0) == "5h ago"
    assert format_recency(36.0) == "1 day ago"
    assert format_recency(96.0) == "4 days ago"


def test_is_data_role():
    keywords = ["data analyst", "business analyst", "data engineer"]
    assert is_data_role("Junior Data Analyst", keywords) is True
    assert is_data_role("Lead Business Analyst", keywords) is True
    assert is_data_role("Senior Data Engineer", keywords) is True
    assert is_data_role("Frontend React Developer", keywords) is False
    assert is_data_role("Furniture Designer", keywords) is False


def test_parse_max_experience():
    assert parse_max_experience("0-1 Yrs") == 1.0
    assert parse_max_experience("2-5 Yrs") == 5.0
    assert parse_max_experience("Fresher") == 0.0
    assert parse_max_experience("3+ years") == 3.0
    assert math.isnan(parse_max_experience(None))


def test_score_job():
    config = get_config()
    job1 = {
        "title": "Junior Data Analyst - Python, SQL",
        "company": "Analytics Corp",
        "location": "Bangalore",
        "experience": "0-2 Yrs",
        "hours_ago": 2.0,
    }
    score1, matched1, missing1 = score_job(
        job1,
        skill_weights=config.filter.skill_weights,
        seniority_keywords=config.filter.seniority_penalty_keywords,
        candidate_skills=set(config.profile.candidate_skills),
    )
    assert score1 > 40
    assert "data analyst" in matched1
    assert isinstance(missing1, list)  # missing_skills is always a list

    # Senior job receives penalty
    job2 = {
        "title": "Senior Lead Principal Data Analyst",
        "company": "Analytics Corp",
        "location": "Bangalore",
        "experience": "0-2 Yrs",
        "hours_ago": 2.0,
    }
    score2, _, _ = score_job(
        job2,
        skill_weights=config.filter.skill_weights,
        seniority_keywords=config.filter.seniority_penalty_keywords,
    )
    assert score2 < score1

    # Without candidate_skills, missing list should be empty
    score3, matched3, missing3 = score_job(
        job1,
        skill_weights=config.filter.skill_weights,
        seniority_keywords=config.filter.seniority_penalty_keywords,
        candidate_skills=None,
    )
    assert missing3 == []
    assert matched3 == matched1  # matched is unaffected by candidate_skills


def test_recommendation_label():
    assert recommendation_label(60) == "HIGH PRIORITY"
    assert recommendation_label(40) == "REVIEW"
    assert recommendation_label(20) == "LOW PRIORITY"
