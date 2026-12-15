"""Teste locale pentru reordonare, scorul provizoriu si interactiuni (fara Recombee).

Rulare: python3 -m pytest
"""
import pytest
from recombee_api_client.api_requests import AddBookmark, AddDetailView, AddPurchase, AddRating

from recombee.fallback_scoring import score_local
from recombee.recommender import build_interaction, profile_values, rerank

PROFILE = {"target_role": "Data Analyst", "skills": ["SQL", "python", "excel"], "country": "Romania",
           "accepts_remote": True, "schedule": ["Full-time"], "min_salary": 0}


def rec(item_id, skills, title_short="Data Analyst"):
    return {"id": item_id, "values": {"skills": skills, "title_short": title_short}}


def test_fallback_counts_and_missing():
    result = score_local(PROFILE, {"skills": ["sql", "python", "tableau", "r"]})
    assert result["matched"] == 2
    assert result["total"] == 4
    assert result["missing"] == ["r", "tableau"]
    assert result["score"] == pytest.approx(2 / 5)   # |{sql,python}| / |{sql,python,excel,tableau,r}|
    assert result["no_skills"] is False


def test_fallback_job_without_skills():
    result = score_local(PROFILE, {"skills": []})
    assert result == {"score": 0.0, "matched": 0, "total": 0, "missing": [], "no_skills": True}


def test_rerank_orders_by_local_score_and_keeps_top_k():
    recomms = [rec("a", ["java"]), rec("b", ["sql", "python", "excel"]), rec("c", ["sql"])]
    ranked = rerank(recomms, PROFILE, score_local, top_k=2)
    assert [job.item_id for job in ranked] == ["b", "c"]
    assert [job.recombee_rank for job in ranked] == [2, 3]


def test_rerank_tie_keeps_recombee_order():
    recomms = [rec("x", ["sql"]), rec("y", ["sql"])]
    assert [job.item_id for job in rerank(recomms, PROFILE, score_local)] == ["x", "y"]


def test_profile_values_normalizes():
    values = profile_values(PROFILE, is_synthetic=True)
    assert values["skills"] == ["excel", "python", "sql"]
    assert values["min_salary"] is None
    assert values["is_synthetic"] is True


@pytest.mark.parametrize("action, cls", [
    ("view", AddDetailView), ("bookmark", AddBookmark), ("apply", AddPurchase),
    ("like", AddRating), ("dislike", AddRating),
])
def test_build_interaction_types(action, cls):
    assert isinstance(build_interaction("u", "job-1", action, "recomm-1"), cls)


def test_unknown_action():
    with pytest.raises(ValueError):
        build_interaction("u", "job-1", "share")
