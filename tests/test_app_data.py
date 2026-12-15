"""Teste locale pentru datele aplicatiei si listele fara reordonare (fara Recombee).

Rulare: python3 -m pytest
"""
from datetime import timezone

from app.data import FALLBACK_SKILLS, countries, newest_jobs, skills_vocab, to_datetime
from recombee.fallback_scoring import score_local
from recombee.recommender import _in_order, _optional

CATALOG = [
    {"itemId": "a", "country": "Romania", "skills": ["sql", "python"], "posted_at": 1_700_000_000},
    {"itemId": "b", "country": "Romania", "skills": ["sql"], "posted_at": "2023-12-01T10:00:00Z"},
    {"itemId": "c", "country": "Germany", "skills": ["spark"], "posted_at": None},
    {"itemId": "d", "country": None, "skills": [], "posted_at": 1_600_000_000},
]


def test_optional_drops_none():
    assert _optional(filter=None, booster="x") == {"booster": "x"}


def test_in_order_keeps_recombee_order_and_scores_only_with_profile():
    response = {"recommId": "r1", "recomms": [
        {"id": "x", "values": {"skills": ["java"]}},
        {"id": "y", "values": {"skills": ["sql"]}},
    ]}
    with_profile = _in_order(response, {"skills": ["sql"]}, score_local, "fallback")
    assert [j.item_id for j in with_profile.jobs] == ["x", "y"]
    assert with_profile.jobs[1].score == 1.0
    assert with_profile.recomm_id == "r1"

    anonymous = _in_order(response, None, None, None)
    assert all(j.score is None and j.missing == [] for j in anonymous.jobs)


def test_skills_vocab_from_catalog_by_frequency(tmp_path, monkeypatch):
    monkeypatch.setattr("app.data.VOCAB_FILE", tmp_path / "missing.csv")
    assert skills_vocab(CATALOG)[0] == "sql"
    assert skills_vocab([]) == FALLBACK_SKILLS


def test_skills_vocab_from_csv(tmp_path, monkeypatch):
    vocab_file = tmp_path / "skills_vocab.csv"
    vocab_file.write_text("skill,category\nPython,programming\nsql,databases\npython,programming\n")
    monkeypatch.setattr("app.data.VOCAB_FILE", vocab_file)
    assert skills_vocab(CATALOG) == ["python", "sql"]


def test_countries_skips_missing():
    assert countries(CATALOG) == ["Germany", "Romania"]


def test_to_datetime_number_and_iso():
    assert to_datetime(0).tzinfo == timezone.utc
    assert to_datetime("2023-12-01T10:00:00Z").year == 2023
    assert to_datetime("2023-12-01T10:00:00").tzinfo == timezone.utc   # fara fus -> UTC
    assert to_datetime(None) is None
    assert to_datetime("nu e data") is None


def test_newest_jobs_by_country_and_date():
    jobs = newest_jobs(CATALOG, "Romania")
    assert [j.item_id for j in jobs] == ["b", "a"]        # 2023-12 inainte de 2023-11
    assert "itemId" not in jobs[0].values
    assert [j.item_id for j in newest_jobs(CATALOG, "Germany")] == ["c"]   # fara data, tot apare
