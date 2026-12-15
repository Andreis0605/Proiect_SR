"""MVP-ul de recomandare (Etapa 3): Recombee alege candidatii, noi reordonam.

Flux:
  1. save_profile       -> SetUserValues (profilul din chestionar)
  2. recommend          -> RecommendItemsToUser(200 candidati, filter, booster, cu proprietati)
                           -> score_local pentru fiecare candidat -> primii 10 dupa scor
  3. log_interaction    -> AddDetailView / AddBookmark / AddPurchase / AddRating,
                           cu recommId-ul recomandarii din care a venit actiunea

Scorul local: se foloseste scoring.scoring.score_local (Matei) daca exista,
altfel recombee.fallback_scoring.score_local (Jaccard simplu).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from recombee_api_client.api_requests import (
    AddBookmark,
    AddDetailView,
    AddPurchase,
    AddRating,
    RecommendItemsToItem,
    RecommendItemsToUser,
    SearchItems,
    SetUserValues,
)

from recombee.recombee_client import JobMatchRecombee
from recombee.reql import build_booster, build_filter

log = logging.getLogger("recombee")

N_CANDIDATES = 200
TOP_K = 10
PROFILE_FIELDS = ("target_role", "skills", "country", "accepts_remote", "schedule", "min_salary")

ScoreFn = Callable[[Mapping[str, Any], Mapping[str, Any]], dict]


# --------------------------------------------------------------------------- #
# Scorul local
# --------------------------------------------------------------------------- #
def get_scorer(force_fallback: bool = False) -> tuple[ScoreFn, str]:
    """Intoarce (score_local, nume). Prefera implementarea lui Matei."""
    if not force_fallback:
        try:
            from scoring.scoring import score_local  # type: ignore[import-not-found]

            return score_local, "scoring.scoring (Matei)"
        except ImportError:
            pass
    from recombee.fallback_scoring import score_local

    return score_local, "fallback Jaccard (provizoriu)"


# --------------------------------------------------------------------------- #
# Profil
# --------------------------------------------------------------------------- #
def profile_values(profile: Mapping[str, Any], is_synthetic: bool = False) -> dict[str, Any]:
    values = {key: profile.get(key) for key in PROFILE_FIELDS}
    values["skills"] = sorted({str(s).strip().lower() for s in values["skills"] or [] if str(s).strip()})
    values["schedule"] = sorted(set(values["schedule"] or []))
    values["accepts_remote"] = bool(values["accepts_remote"])
    values["min_salary"] = float(values["min_salary"]) if values["min_salary"] else None
    values["is_synthetic"] = is_synthetic
    return values


def save_profile(rc: JobMatchRecombee, user_id: str, profile: Mapping[str, Any],
                 is_synthetic: bool = False) -> None:
    rc.send(SetUserValues(user_id, profile_values(profile, is_synthetic), cascade_create=True))


# --------------------------------------------------------------------------- #
# Recomandare + reordonare
# --------------------------------------------------------------------------- #
@dataclass
class RankedJob:
    item_id: str
    values: dict[str, Any]
    recombee_rank: int            # pozitia in lista Recombee (1 = primul)
    local: dict[str, Any] | None  # rezultatul score_local (None = fara profil, ex. anonim)

    @property
    def score(self) -> float | None:
        return None if self.local is None else float(self.local["score"])

    @property
    def missing(self) -> list[str]:
        return list((self.local or {}).get("missing") or [])


@dataclass
class Recommendations:
    recomm_id: str | None
    jobs: list[RankedJob]
    n_candidates: int
    scorer: str
    filter: str | None = None
    booster: str | None = None


def rerank(recomms: list[dict], profile: Mapping[str, Any], score_fn: ScoreFn,
           top_k: int = TOP_K) -> list[RankedJob]:
    """Scor local pe fiecare candidat; la scor egal ramane ordinea Recombee."""
    ranked = [
        RankedJob(rec["id"], rec.get("values") or {}, rank, score_fn(profile, rec.get("values") or {}))
        for rank, rec in enumerate(recomms, 1)
    ]
    ranked.sort(key=lambda job: (-job.score, job.recombee_rank))
    return ranked[:top_k]


def recommend(rc: JobMatchRecombee, user_id: str, profile: Mapping[str, Any],
              n_candidates: int = N_CANDIDATES, top_k: int = TOP_K,
              score_fn: ScoreFn | None = None, scorer_name: str | None = None) -> Recommendations:
    if score_fn is None:
        score_fn, scorer_name = get_scorer()

    reql_filter = build_filter(profile)
    booster = build_booster(profile)
    response = rc.send(RecommendItemsToUser(
        user_id, n_candidates, return_properties=True, cascade_create=True,
        **_optional(filter=reql_filter, booster=booster),
    ))
    recomms = response.get("recomms", [])
    return Recommendations(
        recomm_id=response.get("recommId"),
        jobs=rerank(recomms, profile, score_fn, top_k),
        n_candidates=len(recomms),
        scorer=scorer_name or getattr(score_fn, "__module__", "?"),
        filter=reql_filter,
        booster=booster,
    )


# --------------------------------------------------------------------------- #
# Liste fara reordonare: joburi similare, cautare, populare (Etapa 4)
# --------------------------------------------------------------------------- #
def _optional(**kwargs: Any) -> dict[str, Any]:
    """Doar parametrii cu valoare: un None trimis explicit ar ajunge ca null la Recombee."""
    return {key: value for key, value in kwargs.items() if value is not None}


def _in_order(response: dict, profile: Mapping[str, Any] | None, score_fn: ScoreFn | None,
              scorer_name: str | None, reql_filter: str | None = None,
              booster: str | None = None) -> Recommendations:
    """Pastreaza ordinea Recombee; adauga scorul local doar daca avem profil."""
    recomms = response.get("recomms", [])
    jobs = [
        RankedJob(rec["id"], rec.get("values") or {}, rank,
                  score_fn(profile, rec.get("values") or {}) if profile and score_fn else None)
        for rank, rec in enumerate(recomms, 1)
    ]
    return Recommendations(response.get("recommId"), jobs, len(recomms),
                           scorer_name or "-", reql_filter, booster)


def similar_jobs(rc: JobMatchRecombee, item_id: str, user_id: str,
                 profile: Mapping[str, Any] | None = None, count: int = 5,
                 score_fn: ScoreFn | None = None, scorer_name: str | None = None) -> Recommendations:
    """'Joburi similare' de pe pagina unui job (RecommendItemsToItem).
    Cu profil, se aplica si filtrul candidatului."""
    reql_filter = build_filter(profile) if profile else None
    response = rc.send(RecommendItemsToItem(
        item_id, user_id, count, return_properties=True, cascade_create=True,
        **_optional(filter=reql_filter),
    ))
    return _in_order(response, profile, score_fn, scorer_name, reql_filter)


def search_jobs(rc: JobMatchRecombee, user_id: str, query: str,
                profile: Mapping[str, Any] | None = None, use_filter: bool = True,
                count: int = 20, score_fn: ScoreFn | None = None,
                scorer_name: str | None = None) -> Recommendations:
    """Cautare personalizata (SearchItems): rezultatele depind si de istoricul utilizatorului."""
    reql_filter = build_filter(profile) if profile and use_filter else None
    booster = build_booster(profile) if profile else None
    response = rc.send(SearchItems(
        user_id, query, count, return_properties=True, cascade_create=True,
        **_optional(filter=reql_filter, booster=booster),
    ))
    return _in_order(response, profile, score_fn, scorer_name, reql_filter, booster)


def popular_jobs(rc: JobMatchRecombee, user_id: str, country: str | None,
                 count: int = 10) -> Recommendations:
    """Pentru vizitatorul anonim: fara istoric, Recombee intoarce joburi populare.
    Dupa cateva vizualizari, acelasi apel devine personalizat."""
    reql_filter = build_filter({"country": country}) if country else None
    response = rc.send(RecommendItemsToUser(
        user_id, count, return_properties=True, cascade_create=True,
        **_optional(filter=reql_filter),
    ))
    return _in_order(response, None, None, None, reql_filter)


# --------------------------------------------------------------------------- #
# Interactiuni
# --------------------------------------------------------------------------- #
ACTIONS = ("view", "bookmark", "apply", "like", "dislike")


def build_interaction(user_id: str, item_id: str, action: str, recomm_id: str | None = None):
    """Actiunea din aplicatie -> cererea Recombee.

    view -> AddDetailView, bookmark -> AddBookmark, apply -> AddPurchase,
    like / dislike -> AddRating(+1 / -1).
    """
    kwargs: dict[str, Any] = {"cascade_create": True}
    if recomm_id:
        kwargs["recomm_id"] = recomm_id

    if action == "view":
        return AddDetailView(user_id, item_id, **kwargs)
    if action == "bookmark":
        return AddBookmark(user_id, item_id, **kwargs)
    if action == "apply":
        return AddPurchase(user_id, item_id, **kwargs)
    if action == "like":
        return AddRating(user_id, item_id, 1.0, **kwargs)
    if action == "dislike":
        return AddRating(user_id, item_id, -1.0, **kwargs)
    raise ValueError(f"Actiune necunoscuta: {action!r}. Valori permise: {ACTIONS}")


def log_interaction(rc: JobMatchRecombee, user_id: str, item_id: str, action: str,
                    recomm_id: str | None = None) -> None:
    rc.send(build_interaction(user_id, item_id, action, recomm_id))
    log.info("Interactiune trimisa: %s %s -> %s (recommId=%s)", user_id, action, item_id, recomm_id)
