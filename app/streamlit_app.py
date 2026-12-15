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
    NOVELTY_WEIGHT,
    RankedJob,
    Recommendations,
    alpha_for,
    count_interactions,
    delete_user_data,
    get_scorer,
    log_interaction,
    popular_jobs,
    recommend,
    save_profile,
    search_jobs,
    similar_jobs,
)
from recombee.user_store import UserStore  # noqa: E402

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


@st.cache_resource
def store() -> UserStore:
    return UserStore()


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
        "page": "Profil", "nav_to": None, "account": NEW_USER, "account_to": None, "flash": None,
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


def account_options() -> list[str]:
    """Utilizator nou, conturile demo si utilizatorii din evidenta locala."""
    stored = [u for u in store().user_ids() if u not in DEMO_PROFILES]
    return [NEW_USER, *DEMO_PROFILES, *stored]


def load_account(user_id: str) -> None:
    """Profilul si n vin din evidenta locala; daca utilizatorul nu e acolo (ex. un cont
    demo folosit inainte de Etapa 5), n se numara din Recombee si se salveaza."""
    users = store()
    entry = users.get(user_id)
    ss.user_id = user_id
    ss.profile = users.profile(user_id) or (dict(DEMO_PROFILES[user_id]) if user_id in DEMO_PROFILES else None)
    if entry is None:
        n = count_interactions(client(), user_id)
        users.set_interactions(user_id, n)
        if ss.profile:
            users.save_profile(user_id, ss.profile)
    ss.n_interactions = users.n_interactions(user_id)


def change_account() -> None:
    if ss.account == NEW_USER:
        ss.user_id, ss.profile, ss.n_interactions = new_id("user"), None, 0
    else:
        load_account(ss.account)
    ss.recs, ss.recs_dirty, ss.search, ss.job, ss.similar = None, True, None, None, {}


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
        ss.n_interactions = store().add_interaction(user_id)   # n creste -> alfa scade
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
        delete_section()
        return
    if len(skills) < 3:
        st.error("Alege cel putin 3 competente.")
        return
    ss.profile = {
        "target_role": role, "skills": skills, "country": country, "accepts_remote": remote,
        "schedule": schedule, "min_salary": float(min_salary),
    }
    save_profile(client(), ss.user_id, ss.profile, is_synthetic=ss.user_id.startswith("demo-"))
    store().save_profile(ss.user_id, ss.profile)
    ss.account_to = ss.user_id        # utilizatorul nou apare de acum in lista de conturi
    ss.recs_dirty = True
    go("Pentru tine")
    st.rerun()


def delete_section() -> None:
    """Stergerea profilului (GDPR)."""
    if not ss.profile:
        return
    with st.expander("Sterge profilul meu"):
        st.write(
            "Se sterg profilul si toate interactiunile tale din Recombee, plus datele pastrate "
            "local (profilul si numarul de interactiuni). CV-ul nu e salvat niciodata."
        )
        confirm = st.checkbox(f"Confirm stergerea contului `{ss.user_id}`", key=f"confirm-del-{ss.user_id}")
        if st.button("Sterge definitiv", type="primary", disabled=not confirm):
            deleted_id = ss.user_id
            result = delete_user_data(client(), deleted_id, store())
            ss.flash = (f"Contul `{deleted_id}` a fost sters (Recombee: "
                        f"{'da' if result['recombee'] else 'nu exista'}, local: "
                        f"{'da' if result['local'] else 'nu exista'}).")
            ss.account_to = NEW_USER
            ss.user_id, ss.profile, ss.n_interactions = new_id("user"), None, 0
            ss.recs, ss.recs_dirty, ss.search, ss.job, ss.similar = None, True, None, None, {}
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
            ss.recs = recommend(client(), ss.user_id, ss.profile, score_fn=score_fn, scorer_name=name,
                                n_interactions=ss.n_interactions)
        ss.recs_dirty = False

    recs: Recommendations = ss.recs
    st.caption(f"Cele {len(recs.jobs)} joburi sunt alese din {recs.n_candidates} candidati Recombee dupa "
               f"scorul final = {recs.alpha:.2f} x potrivirea cu profilul + {1 - recs.alpha:.2f} x Recombee "
               f"(alfa pentru n = {recs.n_interactions} interactiuni) + un mic bonus pentru joburile noi, "
               f"apoi afisate dupa procentul de potrivire. Scor local: {recs.scorer}.")
    if not recs.jobs:
        st.warning("Niciun job nu trece filtrele tale. Incearca sa accepti remote sau sa scazi salariul minim.")
    # alegerea celor 10 ramane dupa scorul final (alfa); afisarea, dupa potrivirea vizibila
    shown = sorted(recs.jobs, key=lambda job: (-(job.score or 0.0), -(job.final or 0.0)))
    for pos, job in enumerate(shown, 1):
        job_card(job, recs.recomm_id, ss.user_id, key=f"fy-{pos}-{job.item_id}")


# --------------------------------------------------------------------------- #
# Ecranul 3: Pagina unui job
# --------------------------------------------------------------------------- #
def score_breakdown(job: RankedJob, local: dict) -> None:
    """'Cum s-a calculat potrivirea': componentele lui S_local (din parts, de la Matei)
    si, daca jobul vine din "Pentru tine", scorul final cu alfa."""
    parts = local.get("parts")
    with st.expander(f"Cum s-a calculat potrivirea de {float(local['score']):.0%}"):
        if not parts:   # scorul provizoriu (Jaccard) nu are componente
            st.write("Potrivirea e scorul provizoriu: Jaccard intre competentele tale si ale jobului.")
            return
        try:
            from scoring.scoring import W_ATTR, W_SKILL, W_TITLE
        except ImportError:
            W_SKILL, W_TITLE, W_ATTR = 0.65, 0.25, 0.10

        rows = [
            ("Competente (S_skill)", parts["skill"], W_SKILL),
            ("Rol / titlu (S_titlu)", parts["title"], W_TITLE),
            ("Tara, program, salariu (S_atribute)", parts["attributes"], W_ATTR),
        ]
        table = ["| Componenta | Valoare | Pondere | Contributie |", "|---|---:|---:|---:|"]
        table += [f"| {name} | {value:.0%} | {weight:.2f} | {weight * value:.3f} |" for name, value, weight in rows]
        table.append(f"| **Potrivire** | | | **{float(local['score']):.3f}** |")
        st.markdown("\n".join(table))

        if local.get("no_skills"):
            st.caption("Jobul nu are competente listate, asa ca se potriveste doar dupa titlu si atribute "
                       f"(maxim {W_TITLE + W_ATTR:.0%}).")
        else:
            st.caption(
                f"S_skill = media armonica (F1) intre acoperire {parts['coverage']:.0%} (cat din ce cere jobul ai) "
                f"si relevanta {parts['relevance']:.0%} (cat din ce stii foloseste jobul), ambele ponderate "
                f"cu IDF: competentele rare conteaza mai mult. Pentru comparatie, Jaccard simplu: "
                f"{parts['jaccard']:.0%}."
            )
        st.caption("S_titlu = 1 daca rolul jobului e exact cel dorit, altfel cel mult 0.8 dupa cuvintele comune. "
                   "S_atribute = media a 3 verificari (tara/remote, program, salariu; 0.5 daca jobul nu are "
                   "salariu sau program).")

        # scorul final exista doar pentru joburile din "Pentru tine"
        recs: Recommendations | None = ss.recs
        if job.final is not None and recs is not None and any(j.item_id == job.item_id for j in recs.jobs):
            a = recs.alpha
            st.markdown(
                f"**Scor final in \"Pentru tine\"** (dupa el au fost alese cele 10 joburi): "
                f"{a:.2f} x {float(local['score']):.2f} (potrivire) + {1 - a:.2f} x {job.s_recombee:.2f} "
                f"(Recombee, locul {job.recombee_rank} din {recs.n_candidates}) + {NOVELTY_WEIGHT:.2f} x "
                f"{job.novelty:.2f} (noutate) = **{job.final:.3f}**"
            )
            st.caption(f"alfa = 1 / (1 + n / 10) = {a:.2f} pentru n = {recs.n_interactions} interactiuni.")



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
    local = (job.local or scorer()[0](profile, v)) if profile else None
    if not job_skills:
        st.write("Jobul nu are competente listate.")
    elif local is not None:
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

    if local is not None:
        score_breakdown(job, local)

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
    # schimbarile programatice ale widget-urilor se fac inainte sa fie desenate
    if ss.nav_to:
        ss.page, ss.nav_to = ss.nav_to, None
    if ss.account_to:
        ss.account, ss.account_to = ss.account_to, None
    options = account_options()
    if ss.account not in options:
        ss.account = NEW_USER
    with st.sidebar:
        st.title("JobMatch")
        st.radio("Navigare", PAGES, key="page", on_change=close_job)
        st.divider()
        st.selectbox("Cont", options, key="account", on_change=change_account)
        st.caption(f"ID utilizator: `{ss.user_id}`")
        st.caption(f"Interactiuni: n = {ss.n_interactions}, alfa = {alpha_for(ss.n_interactions):.2f}")
        st.caption(f"ID anonim: `{ss.anon_id}` ({ss.anon_views} vizualizari)")
        used = client().usage.current()
        st.caption(f"Cereri Recombee luna aceasta: {used['requests']:,} / {client().usage.limit:,}")


def main() -> None:
    init_state()
    if ss.flash:
        st.success(ss.flash)
        ss.flash = None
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
