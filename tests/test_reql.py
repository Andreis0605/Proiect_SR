"""Teste locale pentru filtrul ReQL (nu ating Recombee, nu consuma cereri).

Rulare: python3 -m pytest
"""
from recombee.reql import build_booster, build_filter, job_matches

ANA = {
    "target_role": "Data Analyst",
    "skills": ["sql"],
    "country": "Romania",
    "accepts_remote": True,
    "schedule": ["Full-time"],
    "min_salary": 30000.0,
}
MIHAI = {**ANA, "target_role": "Data Engineer", "country": "Germany",
         "accepts_remote": False, "schedule": ["Full-time", "Contractor"], "min_salary": 60000.0}


def job(**kw):
    base = {"country": "Romania", "remote": False, "schedule": ["Full-time"], "salary_year": None,
            "title_short": "Data Analyst"}
    return {**base, **kw}


def test_filter_string_ana():
    assert build_filter(ANA) == (
        "('country' == \"Romania\" or 'remote' == true)"
        " and (\"Full-time\" in 'schedule')"
        " and ('salary_year' == null or 'salary_year' >= 30000.0)"
    )


def test_filter_string_mihai_no_remote_two_schedules():
    assert build_filter(MIHAI) == (
        "('country' == \"Germany\")"
        " and (\"Contractor\" in 'schedule' or \"Full-time\" in 'schedule')"
        " and ('salary_year' == null or 'salary_year' >= 60000.0)"
    )


def test_empty_profile_has_no_filter():
    assert build_filter({}) is None
    assert build_booster({}) is None


def test_booster():
    assert build_booster(ANA) == "if 'title_short' == \"Data Analyst\" then 2 else 1"


def test_quotes_are_escaped():
    assert '\\"' in build_filter({"country": 'Cote "d" Ivoire'})


def test_location():
    assert job_matches(ANA, job())                                         # in tara
    assert job_matches(ANA, job(country="United States", remote=True))     # remote, accepta remote
    assert not job_matches(ANA, job(country="United States"))              # alta tara, nu e remote
    assert not job_matches(MIHAI, job(country="Romania", remote=True))     # Mihai nu accepta remote


def test_schedule():
    assert not job_matches(ANA, job(schedule=["Part-time"]))
    assert not job_matches(ANA, job(schedule=[]))
    assert job_matches(MIHAI, job(country="Germany", schedule=["Contractor"]))


def test_salary_missing_passes():
    assert job_matches(ANA, job(salary_year=None))
    assert job_matches(ANA, job(salary_year=30000.0))
    assert not job_matches(ANA, job(salary_year=29999.0))


def test_zero_min_salary_means_no_condition():
    profile = {**ANA, "min_salary": 0}
    assert "salary_year" not in build_filter(profile)
    assert job_matches(profile, job(salary_year=1.0))
