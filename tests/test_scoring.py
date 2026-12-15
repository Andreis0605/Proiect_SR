"""Teste pentru scoring/scoring.py (fara Recombee).

Rulare: python3 -m pytest
"""
import pytest

from recombee.profiles import DEMO_PROFILES
from scoring.scoring import load_idf, score_local

ANA = DEMO_PROFILES["demo-ana"]
MIHAI = DEMO_PROFILES["demo-mihai"]

# IDF mic, ca sa se poata calcula de mana
IDF = {"sql": 0.5, "python": 0.5, "excel": 1.5, "tableau": 1.5, "airflow": 3.0, "spark": 2.0}


def job(**kw):
    base = {"title": "Data Analyst", "title_short": "Data Analyst", "skills": [],
            "country": "Romania", "remote": False, "schedule": ["Full-time"], "salary_year": None}
    base.update(kw)
    return base


PROFILE = {"target_role": "Data Analyst", "skills": ["sql", "python", "tableau"], "country": "Romania",
           "accepts_remote": True, "schedule": ["Full-time"], "min_salary": 0}


def test_perfect_match_is_one():
    r = score_local(PROFILE, job(skills=["sql", "python", "tableau"]), IDF)
    assert r["score"] == pytest.approx(1.0)
    assert (r["matched"], r["total"], r["missing"]) == (3, 3, [])


def test_weighted_coverage_uses_idf():
    r = score_local(PROFILE, job(skills=["sql", "python", "tableau", "airflow"]), IDF)
    # acoperire = (0.5 + 0.5 + 1.5) / (0.5 + 0.5 + 1.5 + 3.0); relevanta = 1 (foloseste tot ce am)
    assert r["parts"]["coverage"] == pytest.approx(2.5 / 5.5)
    assert r["parts"]["relevance"] == pytest.approx(1.0)
    assert r["parts"]["skill"] == pytest.approx(2 * (2.5 / 5.5) / (2.5 / 5.5 + 1))
    assert (r["matched"], r["total"]) == (3, 4)


def test_job_using_more_of_my_skills_wins():
    # jobul care cere doar sql si python nu trebuie sa bata unul care imi foloseste toate competentele
    p = {**PROFILE, "skills": ["sql", "python", "spark", "airflow"]}
    mic = score_local(p, job(skills=["sql", "python"]), IDF)
    bogat = score_local(p, job(skills=["sql", "python", "spark", "airflow", "excel"]), IDF)
    assert mic["parts"]["coverage"] > bogat["parts"]["coverage"]
    assert bogat["score"] > mic["score"]


def test_missing_rare_skill_costs_more():
    lipsa_rara = score_local(PROFILE, job(skills=["sql", "python", "tableau", "airflow"]), IDF)
    lipsa_comuna = score_local({**PROFILE, "skills": ["python", "tableau", "airflow"]},
                               job(skills=["sql", "python", "tableau", "airflow"]), IDF)
    assert lipsa_comuna["score"] > lipsa_rara["score"]


def test_missing_sorted_by_idf():
    r = score_local(PROFILE, job(skills=["sql", "excel", "airflow", "spark"]), IDF)
    assert r["missing"] == ["airflow", "spark", "excel"]


def test_synonyms():
    r = score_local({**PROFILE, "skills": ["PowerBI", "golang"]}, job(skills=["power bi", "go"]), IDF)
    assert r["matched"] == 2


def test_title():
    same = score_local(PROFILE, job(skills=["sql"]), IDF)["parts"]["title"]
    senior = score_local(PROFILE, job(skills=["sql"], title_short="Senior Data Analyst",
                                      title="Senior Data Analyst"), IDF)["parts"]["title"]
    other = score_local(PROFILE, job(skills=["sql"], title_short="Cloud Engineer",
                                     title="Cloud Engineer"), IDF)["parts"]["title"]
    assert same == 1.0
    assert 0 < senior < same
    assert other == 0.0


def test_attributes():
    ok = score_local(PROFILE, job(skills=["sql"]), IDF)["parts"]["attributes"]
    remote = score_local(PROFILE, job(skills=["sql"], country="Germany", remote=True), IDF)["parts"]["attributes"]
    abroad = score_local(PROFILE, job(skills=["sql"], country="Germany"), IDF)["parts"]["attributes"]
    assert ok == remote == 1.0
    assert abroad < ok


def test_salary():
    p = {**PROFILE, "min_salary": 50000}
    high = score_local(p, job(skills=["sql"], salary_year=60000.0), IDF)["parts"]["attributes"]
    unknown = score_local(p, job(skills=["sql"], salary_year=float("nan")), IDF)["parts"]["attributes"]
    low = score_local(p, job(skills=["sql"], salary_year=30000.0), IDF)["parts"]["attributes"]
    assert high > unknown > low


def test_job_without_skills():
    r = score_local(PROFILE, job(skills=[]), IDF)
    assert r["no_skills"] is True
    assert (r["matched"], r["total"], r["missing"]) == (0, 0, [])
    assert r["score"] == pytest.approx(0.25 + 0.10)  # doar titlu + atribute


def test_numpy_arrays_from_parquet():
    np = pytest.importorskip("numpy")
    r = score_local(PROFILE, job(skills=np.array(["sql", "python"]), schedule=np.array(["Full-time"])), IDF)
    assert r["matched"] == 2


def test_ana_prefers_analyst_job():
    analyst = job(skills=["sql", "excel", "tableau", "power bi"])
    engineer = job(title="Data Engineer", title_short="Data Engineer", skills=["python", "spark", "airflow", "aws"])
    assert score_local(ANA, analyst, load_idf())["score"] > score_local(ANA, engineer, load_idf())["score"]


def test_mihai_prefers_engineer_job():
    engineer = job(title="Data Engineer", title_short="Data Engineer", country="Germany",
                   skills=["python", "spark", "airflow", "kafka"], schedule=["Full-time"])
    analyst = job(country="Germany", skills=["excel", "tableau", "sql"])
    assert score_local(MIHAI, engineer)["score"] > score_local(MIHAI, analyst)["score"]


def test_score_in_range():
    for skills in ([], ["sql"], ["rust", "haskell"], ["sql", "python", "tableau"]):
        assert 0.0 <= score_local(ANA, job(skills=skills))["score"] <= 1.0
