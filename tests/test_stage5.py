"""Teste locale pentru Etapa 5: alfa, combinarea scorurilor, noutatea, evidenta locala, GDPR.
Nu atinge Recombee (clientul e inlocuit cu unul fals).

Rulare: python3 -m pytest
"""
import pytest
from recombee_api_client.exceptions import ResponseException

from recombee.fallback_scoring import score_local
from recombee.recommender import (
    alpha_for,
    delete_user_data,
    novelty_scores,
    recombee_position_scores,
    rerank,
)
from recombee.user_store import UserStore

DAY = 86_400
PROFILE = {"target_role": "Data Analyst", "skills": ["sql", "python"], "country": "Romania",
           "accepts_remote": False, "schedule": ["Full-time"], "min_salary": 0}


# -- alfa ------------------------------------------------------------------- #
@pytest.mark.parametrize("n, expected", [(0, 1.0), (10, 0.5), (30, 0.25), (90, 0.1)])
def test_alpha_values(n, expected):
    assert alpha_for(n) == pytest.approx(expected)


def test_alpha_negative_n_is_zero():
    assert alpha_for(-5) == 1.0


# -- S_recombee ------------------------------------------------------------- #
def test_position_scores_min_max():
    scores = recombee_position_scores(200)
    assert scores[0] == 1.0 and scores[-1] == 0.0
    assert scores == sorted(scores, reverse=True)
    assert recombee_position_scores(1) == [1.0]
    assert recombee_position_scores(0) == []


# -- noutate ---------------------------------------------------------------- #
def test_novelty_relative_to_newest_candidate():
    t0 = 1_700_000_000
    values = [{"posted_at": t0}, {"posted_at": t0 - 15 * DAY}, {"posted_at": t0 - 40 * DAY}, {}]
    assert novelty_scores(values) == pytest.approx([1.0, 0.5, 0.0, 0.0])


def test_novelty_iso_strings_and_no_dates():
    values = [{"posted_at": "2023-12-31T00:00:00Z"}, {"posted_at": "2023-12-16T00:00:00+00:00"}]
    assert novelty_scores(values) == pytest.approx([1.0, 0.5])
    assert novelty_scores([{}, {}]) == [0.0, 0.0]


# -- combinarea ------------------------------------------------------------- #
def recs():
    # Recombee pune "weak" primul; profilul se potriveste cel mai bine cu "strong"
    return [
        {"id": "weak", "values": {"skills": ["java", "c++"]}},
        {"id": "mid", "values": {"skills": ["sql", "excel"]}},
        {"id": "strong", "values": {"skills": ["sql", "python"]}},
    ]


def test_alpha_one_orders_by_profile():
    assert [j.item_id for j in rerank(recs(), PROFILE, score_local, alpha=1.0)] == ["strong", "mid", "weak"]


def test_alpha_zero_keeps_recombee_order():
    assert [j.item_id for j in rerank(recs(), PROFILE, score_local, alpha=0.0)] == ["weak", "mid", "strong"]


def test_final_score_formula():
    jobs = {j.item_id: j for j in rerank(recs(), PROFILE, score_local, alpha=0.5)}
    # mid: S_local = 1/3 (Jaccard), S_recombee = 0.5 (pozitia 2 din 3)
    assert jobs["mid"].s_recombee == pytest.approx(0.5)
    assert jobs["mid"].final == pytest.approx(0.5 * (1 / 3) + 0.5 * 0.5)


def test_novelty_boost_breaks_ties():
    same = [{"id": "old", "values": {"skills": ["sql"], "posted_at": 0}},
            {"id": "new", "values": {"skills": ["sql"], "posted_at": 10 * DAY}}]
    assert [j.item_id for j in rerank(same, PROFILE, score_local, alpha=1.0)] == ["old", "new"]
    boosted = rerank(same, PROFILE, score_local, alpha=1.0, novelty_weight=0.05)
    assert [j.item_id for j in boosted] == ["new", "old"]


# -- evidenta locala -------------------------------------------------------- #
def test_store_keeps_only_profile_fields_and_persists(tmp_path):
    path = tmp_path / "users.json"
    store = UserStore(path)
    store.save_profile("u1", {**PROFILE, "cv": "text din CV", "email": "x@y.z"})
    assert store.add_interaction("u1") == 1
    assert store.add_interaction("u1", 2) == 3

    reloaded = UserStore(path)
    assert reloaded.n_interactions("u1") == 3
    assert set(reloaded.profile("u1")) == {"target_role", "skills", "country", "accepts_remote",
                                           "schedule", "min_salary"}
    assert "text din CV" not in path.read_text()


def test_store_unknown_user(tmp_path):
    store = UserStore(tmp_path / "users.json")
    assert store.get("nimeni") is None
    assert store.n_interactions("nimeni") == 0
    assert store.delete("nimeni") is False


# -- GDPR ------------------------------------------------------------------- #
class FakeClient:
    def __init__(self, status=None):
        self.status, self.sent = status, []

    def send(self, request):
        self.sent.append(request)
        if self.status:
            raise ResponseException(request, self.status, "eroare simulata")
        return "ok"


def test_delete_removes_remote_and_local(tmp_path):
    store = UserStore(tmp_path / "users.json")
    store.save_profile("u1", PROFILE)
    rc = FakeClient()
    assert delete_user_data(rc, "u1", store) == {"recombee": True, "local": True}
    assert len(rc.sent) == 1
    assert UserStore(tmp_path / "users.json").get("u1") is None


def test_delete_missing_in_recombee_still_deletes_local(tmp_path):
    store = UserStore(tmp_path / "users.json")
    store.save_profile("u1", PROFILE)
    assert delete_user_data(FakeClient(status=404), "u1", store) == {"recombee": False, "local": True}


def test_delete_other_errors_are_raised(tmp_path):
    with pytest.raises(ResponseException):
        delete_user_data(FakeClient(status=500), "u1", UserStore(tmp_path / "users.json"))
