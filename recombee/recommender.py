"""Recomandarea: Recombee alege candidatii, noi combinam scorurile.

Flux:
  1. save_profile       -> SetUserValues (profilul din chestionar)
  2. recommend          -> RecommendItemsToUser(200 candidati, filter, booster, cu proprietati)
                           -> scor final pentru fiecare candidat -> primii 10
  3. log_interaction    -> AddDetailView / AddBookmark / AddPurchase / AddRating,
                           cu recommId-ul recomandarii din care a venit actiunea

Scorul final (Etapa 5):
    scor = alfa * S_local + (1 - alfa) * S_recombee + w_nou * noutate
    alfa = 1 / (1 + n / 10), n = numarul de interactiuni ale utilizatorului
  - S_local: scoring.scoring.score_local (Matei), altfel fallback Jaccard;
  - S_recombee: Recombee nu intoarce scoruri, doar ordinea, asa ca folosim pozitia
    normalizata min-max pe cei 200 de candidati (primul = 1, ultimul = 0), la fel ca in
    evaluarea lui Matei (eval/evaluate.py);
  - noutate: 1 pentru cel mai nou job dintre candidati, scade liniar la 0 in 30 de zile.
La n = 0, alfa = 1: conteaza doar profilul (cold start). Cu cat utilizatorul interactioneaza
mai mult, cu atat conteaza mai mult Recombee (care invata din interactiuni).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Mapping

from recombee_api_client.api_requests import (
    AddBookmark,
    AddDetailView,
    AddPurchase,
    AddRating,
    DeleteUser,
    ListUserBookmarks,
    ListUserDetailViews,
    ListUserPurchases,
    ListUserRatings,
    RecommendItemsToItem,
    RecommendItemsToUser,
    SearchItems,
    SetUserValues,
)
from recombee_api_client.exceptions import ResponseException

from recombee.recombee_client import JobMatchRecombee
from recombee.reql import build_booster, build_filter

if TYPE_CHECKING:
    from recombee.user_store import UserStore

log = logging.getLogger("recombee")

N_CANDIDATES = 200
TOP_K = 10
PROFILE_FIELDS = ("target_role", "skills", "country", "accepts_remote", "schedule", "min_salary")

ALPHA_SCALE = 10              # alfa = 1 / (1 + n / ALPHA_SCALE)
NOVELTY_WEIGHT = 0.05         # boost mic: cel mult +0.05 la scorul final
NOVELTY_WINDOW_DAYS = 30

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
    s_recombee: float | None = None   # pozitia Recombee normalizata in [0, 1]
    novelty: float = 0.0              # in [0, 1]
    final: float | None = None        # scorul dupa care s-a ordonat

    @property
    def score(self) -> float | None:
        """Potrivirea cu profilul (S_local), cea afisata utilizatorului."""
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
    alpha: float = 1.0
    n_interactions: int = 0


# --------------------------------------------------------------------------- #
# Componentele scorului final
# --------------------------------------------------------------------------- #
def alpha_for(n_interactions: int) -> float:
    """alfa = 1 / (1 + n / 10): 1 la 0 interactiuni, 0.5 la 10, 0.25 la 30."""
    return 1.0 / (1.0 + max(0, n_interactions) / ALPHA_SCALE)


def recombee_position_scores(count: int) -> list[float]:
    """S_recombee din pozitie, min-max in [0, 1]: primul = 1, ultimul = 0."""
    if count <= 0:
        return []
    last = max(count - 1, 1)
    return [1.0 - k / last for k in range(count)]


def _to_unix(value: Any) -> float | None:
    """Timestamp din Recombee: numar (unix) sau text ISO."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def novelty_scores(values: list[Mapping[str, Any]], window_days: float = NOVELTY_WINDOW_DAYS) -> list[float]:
    """1 pentru cel mai nou job dintre candidati, scade liniar la 0 dupa `window_days`.

    Referinta e cel mai nou job din lista, nu data de azi: datele sunt din 2023, iar fata
    de azi toate ar fi "vechi". In productie referinta ar fi momentul cererii.
    """
    times = [_to_unix(v.get("posted_at")) for v in values]
    known = [t for t in times if t is not None]
    if not known:
        return [0.0] * len(values)
    newest, window = max(known), window_days * 86_400
    return [0.0 if t is None else max(0.0, 1.0 - (newest - t) / window) for t in times]


def rerank(recomms: list[dict], profile: Mapping[str, Any], score_fn: ScoreFn,
           top_k: int = TOP_K, alpha: float = 1.0, novelty_weight: float = 0.0) -> list[RankedJob]:
    """Scorul final pe fiecare candidat; la egalitate ramane ordinea Recombee.

    Cu valorile implicite (alfa = 1, fara noutate) e exact reordonarea din MVP (Etapa 3).
    """
    values = [rec.get("values") or {} for rec in recomms]
    s_recombee = recombee_position_scores(len(recomms))
    novelty = novelty_scores(values) if novelty_weight else [0.0] * len(recomms)

    ranked = []
    for k, rec in enumerate(recomms):
        local = score_fn(profile, values[k])
        final = alpha * float(local["score"]) + (1 - alpha) * s_recombee[k] + novelty_weight * novelty[k]
        ranked.append(RankedJob(rec["id"], values[k], k + 1, local, s_recombee[k], novelty[k], final))
    ranked.sort(key=lambda job: (-job.final, job.recombee_rank))
    return ranked[:top_k]


def fetch_candidates(rc: JobMatchRecombee, user_id: str, profile: Mapping[str, Any],
                     n_candidates: int = N_CANDIDATES) -> tuple[dict, str | None, str | None]:
    """Candidatii Recombee (cu proprietati), cu filtrul si boosterul profilului. O cerere."""
    reql_filter = build_filter(profile)
    booster = build_booster(profile)
    response = rc.send(RecommendItemsToUser(
        user_id, n_candidates, return_properties=True, cascade_create=True,
        **_optional(filter=reql_filter, booster=booster),
    ))
    return response, reql_filter, booster


def recommend(rc: JobMatchRecombee, user_id: str, profile: Mapping[str, Any],
              n_candidates: int = N_CANDIDATES, top_k: int = TOP_K,
              score_fn: ScoreFn | None = None, scorer_name: str | None = None,
              n_interactions: int = 0, novelty_weight: float = NOVELTY_WEIGHT) -> Recommendations:
    if score_fn is None:
        score_fn, scorer_name = get_scorer()

    response, reql_filter, booster = fetch_candidates(rc, user_id, profile, n_candidates)
    recomms = response.get("recomms", [])
    alpha = alpha_for(n_interactions)
    return Recommendations(
        recomm_id=response.get("recommId"),
        jobs=rerank(recomms, profile, score_fn, top_k, alpha, novelty_weight),
        n_candidates=len(recomms),
        scorer=scorer_name or getattr(score_fn, "__module__", "?"),
        filter=reql_filter,
        booster=booster,
        alpha=alpha,
        n_interactions=n_interactions,
    )


def get_recombee_scores(user_id: str, profile: Mapping[str, Any] | None = None,
                        n_candidates: int = N_CANDIDATES,
                        rc: JobMatchRecombee | None = None) -> dict[str, float]:
    """S_recombee pentru evaluare (Matei): {item_id: scor in [0, 1]} pentru cei
    `n_candidates` candidati, cu acelasi filtru si booster ca in aplicatie.
    Joburile care nu sunt printre candidati au, implicit, scorul 0. O cerere Recombee."""
    rc = rc or JobMatchRecombee()
    reql_filter = build_filter(profile) if profile else None
    booster = build_booster(profile) if profile else None
    response = rc.send(RecommendItemsToUser(
        user_id, n_candidates, cascade_create=True,
        **_optional(filter=reql_filter, booster=booster),
    ))
    ids = [rec["id"] for rec in response.get("recomms", [])]
    return dict(zip(ids, recombee_position_scores(len(ids))))


def count_interactions(rc: JobMatchRecombee, user_id: str) -> int:
    """n din Recombee: vizualizari + salvari + aplicari + ratinguri (un lot de 4 cereri).
    Folosit cand un utilizator nu e inca in evidenta locala (ex. persona sintetice)."""
    reqs = [ListUserDetailViews(user_id), ListUserBookmarks(user_id),
            ListUserPurchases(user_id), ListUserRatings(user_id)]
    result = rc.send_batch(reqs, ignore_codes={404})   # 404 = utilizatorul nu exista
    return sum(len(resp.get("json") or []) for resp in result.responses
               if 200 <= resp.get("code", 0) < 300)


def delete_user_data(rc: JobMatchRecombee, user_id: str, store: "UserStore | None" = None) -> dict[str, bool]:
    """Stergerea profilului (GDPR): utilizatorul si interactiunile lui din Recombee
    (DeleteUser) + intrarea din evidenta locala. Nu exista CV de sters: nu il salvam."""
    try:
        rc.send(DeleteUser(user_id))
        deleted_remote = True
    except ResponseException as exc:
        if getattr(exc, "status_code", None) != 404:
            raise
        deleted_remote = False                       # nu exista in Recombee
    deleted_local = store.delete(user_id) if store is not None else False
    return {"recombee": deleted_remote, "local": deleted_local}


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
