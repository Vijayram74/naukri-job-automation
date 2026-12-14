"""
Unit tests for full job description scoring and skill enrichment.
"""

from config import get_config
from filter_top_jobs import score_job


def test_score_job_with_description_enrichment():
    config = get_config()
    skill_weights = config.filter.skill_weights
    seniority_keywords = config.filter.seniority_penalty_keywords
    candidate_skills = {"python", "sql", "excel"}

    # Job A: Generic title, but description specifies Power BI, SQL, Python
    job_with_desc = {
        "title": "Analyst",
        "company": "Tech Solutions",
        "location": "Bangalore",
        "experience": "0-2 years",
        "hours_ago": 2.0,
        "description": "Looking for an Analyst with strong SQL and Python skills, plus Power BI and Tableau experience.",
    }

    score, matched, missing = score_job(
        job_with_desc,
        skill_weights=skill_weights,
        seniority_keywords=seniority_keywords,
        candidate_skills=candidate_skills,
    )

    # Matched should find skills from description
    assert "sql" in matched
    assert "python" in matched
    assert "power bi" in matched

    # Missing skills should identify skills in description that candidate doesn't have
    assert "power bi" in missing
    assert "sql" not in missing
    assert "python" not in missing


def test_score_job_without_description():
    config = get_config()
    skill_weights = config.filter.skill_weights
    seniority_keywords = config.filter.seniority_penalty_keywords
    candidate_skills = {"python", "sql"}

    # Job without description column
    job_no_desc = {
        "title": "Junior Data Analyst",
        "company": "Corp",
        "location": "Pune",
        "experience": "0-1 years",
        "hours_ago": 5.0,
    }

    score, matched, missing = score_job(
        job_no_desc,
        skill_weights=skill_weights,
        seniority_keywords=seniority_keywords,
        candidate_skills=candidate_skills,
    )

    assert "data analyst" in matched
    assert isinstance(missing, list)
