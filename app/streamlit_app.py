"""JobMatch - aplicatia demo (Etapa 4).

Ecrane:
  Profil            chestionarul de cold start -> SetUserValues
  Pentru tine       top 10 (Recombee 200 candidati + reordonare locala)
  Pagina jobului    competente lipsa, Salveaza / Aplica / Like / Dislike, joburi similare
  Cautare           cautare personalizata (SearchItems)
  Vizitator anonim  joburi populare si noi din tara aleasa; dupa 2 vizualizari, joburi similare

Rulare (din radacina proiectului):
    python3 -m streamlit run app/streamlit_app.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402
from recombee_api_client.api_requests import ListItems  # noqa: E402
from recombee_api_client.exceptions import APIException  # noqa: E402

from app.data import ROLES, SCHEDULES, countries, newest_jobs, skills_vocab, to_datetime  # noqa: E402
from recombee.profiles import DEMO_PROFILES  # noqa: E402
from recombee.recombee_client import JobMatchRecombee  # noqa: E402
from recombee.recommender import (  # noqa: E402
    RankedJob,
    Recommendations,
    get_scorer,
    log_interaction,
    popular_jobs,
    recommend,
    save_profile,
    search_jobs,
    similar_jobs,
)

st.set_page_config(page_title="JobMatch", layout="wide")

PAGES = ["Profil", "Pentru tine", "Cautare", "Vizitator anonim"]
NEW_USER = "Utilizator nou"
ANON_SIMILAR_AFTER = 2       # dupa cate vizualizari apar "joburi similare" la anonim
DEFAULT_COUNTRY = "Romania"
ss = st.session_state


# --------------------------------------------------------------------------- #
# Resurse partajate (create o singura data)
# --------------------------------------------------------------------------- #
@st.cache_resource
def client() -> JobMatchRecombee:
    return JobMatchRecombee()


@st.cache_resource
def scorer():
    return get_scorer()


@st.cache_data(ttl=3600, show_spinner="Citesc catalogul din Recombee...")
def catalog() -> list[dict[str, Any]]:
    return client().list_all(ListItems, return_properties=True)


# --------------------------------------------------------------------------- #
# Stare si navigare
# --------------------------------------------------------------------------- #
def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def init_state() -> None:
    defaults = {
        "page": "Profil", "nav_to": None, "account": NEW_USER,
        "user_id": new_id("user"), "profile": None,
        "recs": None, "recs_dirty": True, "n_interactions": 0,
        "job": None, "viewed": set(), "similar": {}, "search": None,
        "anon_id": new_id("anon"), "anon_views": 0, "anon_cache": {},
    }
    for key, value in defaults.items():
        ss.setdefault(key, value)


def go(page: str) -> None:
    """Schimba pagina la urmatoarea rulare (radio-ul nu poate fi modificat dupa ce e desenat)."""
    ss.nav_to = page
    ss.job = None


def close_job() -> None:
    ss.job = None


def change_account() -> None:
    if ss.account == NEW_USER:
        ss.user_id, ss.profile = new_id("user"), None
    else:
        ss.user_id, ss.profile = ss.account, dict(DEMO_PROFILES[ss.account])
    ss.recs, ss.recs_dirty, ss.search, ss.job, ss.similar = None, True, None, None, {}
    ss.n_interactions = 0


def is_profile_user(user_id: str) -> bool:
    return user_id == ss.user_id and ss.profile is not None


# --------------------------------------------------------------------------- #
# Afisare
# --------------------------------------------------------------------------- #
def esc(text: Any) -> str:
    """Text din date afisat in markdown: fara formatare accidentala ($ = LaTeX, * = bold...)."""
    out = str(text)
    for ch in "\\`*_[]$#<>|":
        out = out.replace(ch, "\\" + ch)
    return out


def location(v: dict) -> str:
    country = v.get("country") or "tara necunoscuta"
    return f"{country} (remote)" if v.get("remote") else country


def salary(v: dict) -> str:
    value = v.get("salary_year")
    return f"{float(value):,.0f} USD/an" if value is not None else "nespecificat"


def skills_summary(job: RankedJob) -> str:
    if job.local is None:
        return ", ".join((job.values.get("skills") or [])[:8])
    if job.local.get("no_skills"):
        return "Jobul nu are competente listate"
    return f"Ai {job.local['matched']} din {job.local['total']} competente"


def open_job(job: RankedJob, recomm_id: str | None, user_id: str) -> None:
    ss.job = {"job": job, "recomm_id": recomm_id, "user_id": user_id}


def job_card(job: RankedJob, recomm_id: str | None, user_id: str, key: str) -> None:
    v = job.values
    with st.container(border=True):
        left, middle, right = st.columns([6, 1.3, 1.2])
        left.markdown(f"**{esc(v.get('title'))}**  \n{esc(v.get('company'))} - {esc(location(v))}")
        left.caption(skills_summary(job))
        if job.score is not None:
            middle.metric("Potrivire", f"{job.score:.0%}")
        right.button("Detalii", key=f"open-{key}", on_click=open_job, args=(job, recomm_id, user_id))


def interact(user_id: str, item_id: str, action: str, recomm_id: str | None) -> bool:
    try:
        log_interaction(client(), user_id, item_id, action, recomm_id)
    except APIException as exc:
        st.error(f"Interactiunea nu a fost trimisa: {exc}")
        return False
    if is_profile_user(user_id):
        ss.n_interactions += 1
        ss.recs_dirty = True          # la intoarcere, "Pentru tine" se recalculeaza
    return True


# --------------------------------------------------------------------------- #
# Ecranul 1: Profil (chestionarul de cold start)
# --------------------------------------------------------------------------- #
def page_profile() -> None:
    st.header("Profilul tau")
    st.caption("Spune-ne ce cauti. Pastram doar competentele si preferintele, nu si CV-ul.")
    profile = ss.profile or {}
    cat = catalog()

    vocab = skills_vocab(cat)
    vocab += [s for s in profile.get("skills", []) if s not in vocab]
    country_options = countries(cat) or [DEFAULT_COUNTRY]
    if profile.get("country") and profile["country"] not in country_options:
        country_options.append(profile["country"])
    country = profile.get("country", DEFAULT_COUNTRY)

    with st.form("profile_form"):
        role = st.selectbox("Rolul dorit", ROLES,
                            index=ROLES.index(profile["target_role"]) if profile.get("target_role") in ROLES else 0)
        skills = st.multiselect("Competentele tale (3-10)", vocab, default=profile.get("skills", []),
                                max_selections=10, placeholder="Scrie ca sa cauti o competenta...")
        country = st.selectbox("Tara", country_options,
                               index=country_options.index(country) if country in country_options else 0)
        remote = st.checkbox("Accept si joburi remote", value=profile.get("accepts_remote", True))
        schedule = st.multiselect("Program", SCHEDULES, default=profile.get("schedule") or ["Full-time"])
        min_salary = st.number_input("Salariu minim anual, USD (0 = oricare)", min_value=0, step=5000,
                                     value=int(profile.get("min_salary") or 0))
        submitted = st.form_submit_button("Vezi joburi", type="primary")

    if not submitted:
        return
    if len(skills) < 3:
        st.error("Alege cel putin 3 competente.")
        return
    ss.profile = {
        "target_role": role, "skills": skills, "country": country, "accepts_remote": remote,
        "schedule": schedule, "min_salary": float(min_salary),
    }
    save_profile(client(), ss.user_id, ss.profile, is_synthetic=ss.user_id.startswith("demo-"))
    ss.recs_dirty = True
    go("Pentru tine")
    st.rerun()


# --------------------------------------------------------------------------- #
# Ecranul 2: Pentru tine
# --------------------------------------------------------------------------- #
def page_for_you() -> None:
    st.header("Pentru tine")
    if not ss.profile:
        st.info("Completeaza intai profilul.")
        st.button("Mergi la profil", on_click=go, args=("Profil",))
        return

    if st.button("Reimprospateaza"):
        ss.recs_dirty = True
    if ss.recs is None or ss.recs_dirty:
        score_fn, name = scorer()
        with st.spinner("Caut joburi potrivite..."):
            ss.recs = recommend(client(), ss.user_id, ss.profile, score_fn=score_fn, scorer_name=name)
        ss.recs_dirty = False

    recs: Recommendations = ss.recs
    st.caption(f"Top {len(recs.jobs)} din {recs.n_candidates} candidati Recombee, "
               f"reordonati dupa potrivire ({recs.scorer}).")
    if not recs.jobs:
        st.warning("Niciun job nu trece filtrele tale. Incearca sa accepti remote sau sa scazi salariul minim.")
    for pos, job in enumerate(recs.jobs, 1):
        job_card(job, recs.recomm_id, ss.user_id, key=f"fy-{pos}-{job.item_id}")


# --------------------------------------------------------------------------- #
# Ecranul 3: Pagina unui job
# --------------------------------------------------------------------------- #
def page_job() -> None:
    info = ss.job
    job: RankedJob = info["job"]
    user_id, recomm_id = info["user_id"], info["recomm_id"]
    v = job.values
    profile = ss.profile if is_profile_user(user_id) else None

    st.button("< Inapoi", on_click=close_job)

    # AddDetailView o singura data per deschidere (Streamlit reruleaza scriptul la fiecare click)
    view_key = (user_id, job.item_id, recomm_id)
    if view_key not in ss.viewed and interact(user_id, job.item_id, "view", recomm_id):
        ss.viewed.add(view_key)
        if user_id == ss.anon_id:
            ss.anon_views += 1

    st.header(esc(v.get("title") or "Job"))
    posted = to_datetime(v.get("posted_at"))
    st.markdown(
        f"**{esc(v.get('company'))}** - {esc(location(v))}  \n"
        f"Program: {', '.join(v.get('schedule') or []) or 'nespecificat'} | "
        f"Salariu: {salary(v)} | Publicat: {posted.date() if posted else 'necunoscut'}"
    )

    st.subheader("Competente cerute")
    job_skills = list(v.get("skills") or [])
    if not job_skills:
        st.write("Jobul nu are competente listate.")
    elif profile:
        local = job.local or scorer()[0](profile, v)
        missing = list(local.get("missing") or [])
        chips = [f":red[**{esc(s)}**]" if s in missing else f":green[{esc(s)}]" for s in sorted(job_skills)]
        st.markdown(" - ".join(chips))
        st.caption(f"Ai {local['matched']} din {local['total']} competente.")
        if missing:
            st.warning(f"Iti lipsesc: {', '.join(missing)}")
        else:
            st.success("Ai toate competentele cerute.")
    else:
        st.markdown(" - ".join(esc(s) for s in sorted(job_skills)))

    cols = st.columns(4)
    actions = [("Salveaza", "bookmark"), ("Aplica", "apply"), ("Imi place", "like"), ("Nu imi place", "dislike")]
    for col, (label, action) in zip(cols, actions):
        if col.button(label, key=f"{action}-{job.item_id}"):
            if interact(user_id, job.item_id, action, recomm_id):
                st.toast(f"{label}: trimis la Recombee")

    st.subheader("Joburi similare")
    if job.item_id not in ss.similar:
        score_fn, name = scorer()
        ss.similar[job.item_id] = similar_jobs(client(), job.item_id, user_id, profile,
                                               score_fn=score_fn, scorer_name=name)
    similar: Recommendations = ss.similar[job.item_id]
    if not similar.jobs:
        st.write("Nu am gasit joburi similare.")
    for pos, other in enumerate(similar.jobs, 1):
        job_card(other, similar.recomm_id, user_id, key=f"sim-{job.item_id}-{pos}")


# --------------------------------------------------------------------------- #
# Ecranul 4: Cautare personalizata
# --------------------------------------------------------------------------- #
def page_search() -> None:
    st.header("Cautare")
    user_id = ss.user_id if ss.profile else ss.anon_id
    if not ss.profile:
        st.caption("Cauti ca vizitator anonim. Cu un profil, rezultatele sunt personalizate.")

    with st.form("search_form"):
        query = st.text_input("Ce cauti?", placeholder="ex. data engineer spark, power bi, python")
        use_filter = st.checkbox("Doar joburi care se potrivesc profilului (tara, program, salariu)",
                                 value=bool(ss.profile), disabled=not ss.profile)
        submitted = st.form_submit_button("Cauta", type="primary")

    if submitted and query.strip():
        score_fn, name = scorer()
        try:
            ss.search = search_jobs(client(), user_id, query.strip(), ss.profile, use_filter,
                                    score_fn=score_fn, scorer_name=name)
        except APIException as exc:
            st.error(f"Cautarea a esuat: {exc}")
            return

    results: Recommendations | None = ss.search
    if results is None:
        return
    st.caption(f"{len(results.jobs)} rezultate")
    if not results.jobs:
        st.write("Niciun rezultat.")
    for pos, job in enumerate(results.jobs, 1):
        job_card(job, results.recomm_id, user_id, key=f"search-{pos}-{job.item_id}")


# --------------------------------------------------------------------------- #
# Ecranul 5: Vizitator anonim
# --------------------------------------------------------------------------- #
def page_anonymous() -> None:
    st.header("Vizitator anonim")
    st.caption("Fara cont si fara profil. Dupa ce deschizi cateva joburi, apar recomandari pe baza lor.")

    options = countries(catalog()) or [DEFAULT_COUNTRY]
    country = st.selectbox("Tara", options,
                           index=options.index(DEFAULT_COUNTRY) if DEFAULT_COUNTRY in options else 0)

    if ss.anon_views >= ANON_SIMILAR_AFTER:
        key = ("similar", country, ss.anon_views)
        if key not in ss.anon_cache:
            ss.anon_cache[key] = popular_jobs(client(), ss.anon_id, country, count=5)
        st.subheader("Joburi similare cu ce ai vazut")
        similar: Recommendations = ss.anon_cache[key]
        for pos, job in enumerate(similar.jobs, 1):
            job_card(job, similar.recomm_id, ss.anon_id, key=f"anon-sim-{pos}-{job.item_id}")
    else:
        left = ANON_SIMILAR_AFTER - ss.anon_views
        st.info(f"Deschide inca {left} {'job' if left == 1 else 'joburi'} ca sa vezi joburi similare.")

    popular_col, new_col = st.columns(2)
    with popular_col:
        st.subheader("Populare")
        if ss.anon_cache.get("popular", (None,))[0] != country:
            ss.anon_cache["popular"] = (country, popular_jobs(client(), ss.anon_id, country, count=10))
        popular: Recommendations = ss.anon_cache["popular"][1]
        for pos, job in enumerate(popular.jobs, 1):
            job_card(job, popular.recomm_id, ss.anon_id, key=f"pop-{pos}-{job.item_id}")
    with new_col:
        st.subheader("Noi")
        for pos, job in enumerate(newest_jobs(catalog(), country, n=10), 1):
            job_card(job, None, ss.anon_id, key=f"new-{pos}-{job.item_id}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def sidebar() -> None:
    if ss.nav_to:
        ss.page, ss.nav_to = ss.nav_to, None
    with st.sidebar:
        st.title("JobMatch")
        st.radio("Navigare", PAGES, key="page", on_change=close_job)
        st.divider()
        st.selectbox("Cont", [NEW_USER, *DEMO_PROFILES], key="account", on_change=change_account)
        st.caption(f"ID utilizator: `{ss.user_id}`")
        st.caption(f"Interactiuni in sesiune: {ss.n_interactions}")
        st.caption(f"ID anonim: `{ss.anon_id}` ({ss.anon_views} vizualizari)")
        used = client().usage.current()
        st.caption(f"Cereri Recombee luna aceasta: {used['requests']:,} / {client().usage.limit:,}")


def main() -> None:
    init_state()
    try:
        sidebar()
        if ss.job:
            page_job()
        elif ss.page == "Profil":
            page_profile()
        elif ss.page == "Pentru tine":
            page_for_you()
        elif ss.page == "Cautare":
            page_search()
        else:
            page_anonymous()
    except RuntimeError as exc:          # ex. lipseste .env
        st.error(str(exc))
    except APIException as exc:
        st.error(f"Eroare Recombee: {exc}")


main()
