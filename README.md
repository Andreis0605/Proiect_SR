# JobMatch - recomandare de joburi din domeniul datelor

Proiect pentru cursul Sisteme de Recomandare. Echipa: Andrei Stan, Matei Dragusin.

JobMatch recomanda joburi din zona de date (Data Analyst, Data Engineer, Data Scientist etc.).
Candidatul isi spune rolul dorit, competentele si preferintele, iar aplicatia ii arata joburile
potrivite, cu explicatie: "Ai 5 din 7 competente. Iti lipsesc: airflow, scala".

## Cuprins

1. [Tipul sistemului si arhitectura](#1-tipul-sistemului-si-arhitectura)
2. [Datele](#2-datele)
3. [Configuratia Recombee](#3-configuratia-recombee)
4. [Scorul local](#4-scorul-local)
5. [Scorul final cu alfa](#5-scorul-final-cu-alfa)
6. [Modelul utilizatorului](#6-modelul-utilizatorului)
7. [Aplicatia si flow-urile](#7-aplicatia-si-flow-urile)
8. [Cold start si long tail](#8-cold-start-si-long-tail)
9. [Evaluarea offline](#9-evaluarea-offline)
10. [Instalare si rulare](#10-instalare-si-rulare)
11. [Structura codului](#11-structura-codului)
12. [Limite si pasi urmatori](#12-limite-si-pasi-urmatori)
13. [Surse](#13-surse)

## 1. Tipul sistemului si arhitectura

Sistemul e **hibrid**:

- **Recombee** (serviciu extern) invata din interactiuni (vizualizari, salvari, aplicari,
  ratinguri): filtrare colaborativa si popularitate. El alege **candidatii**.
- **Scorul local** (content-based) compara competentele candidatului cu cele ale jobului,
  ponderate cu IDF. El **ordoneaza** candidatii.
- Ponderea dintre cele doua (**alfa**) se muta de la scorul local spre Recombee pe masura ce
  utilizatorul are mai multe interactiuni.

```mermaid
flowchart LR
    P["Profil<br/>rol, competente, tara,<br/>remote, program, salariu"] --> R["Recombee<br/>200 de candidati<br/>filtru ReQL + booster pe rol"]
    R --> S["Scor pe fiecare candidat<br/>S_local: competente IDF, titlu, atribute<br/>S_recombee: pozitia in lista<br/>noutate"]
    S --> C["Combinare<br/>alfa * S_local + (1 - alfa) * S_recombee<br/>+ 0.05 * noutate<br/>top 10"]
    C --> A["Aplicatia Streamlit"]
    A --> I["Interactiuni<br/>vizualizare, salvare,<br/>aplicare, like / dislike"]
    I -. "Recombee invata" .-> R
    I -. "n creste, alfa = 1 / (1 + n / 10) scade" .-> C
```

Acelasi flux, ca pseudocod:

```text
profil (rol, competente, tara, remote, program, salariu)
   |
   v
Recombee: RecommendItemsToUser(200 de candidati, filtru ReQL, booster ReQL)
   |
   v
pentru fiecare candidat:
   S_local    = score_local(profil, job)              # competente + titlu + atribute
   S_recombee = pozitia in lista Recombee, in [0, 1]
   scor       = alfa * S_local + (1 - alfa) * S_recombee + 0.05 * noutate
   |
   v
top 10 -> aplicatie -> interactiuni (view / salvare / aplicare / like) -> Recombee
```

## 2. Datele

**Sursa:** setul `lukebarousse/data_jobs` de pe Hugging Face: 785.741 de anunturi din 2023,
pentru 10 roluri, cu titlu, companie, locatie, program, salariu si competente.

### Curatarea (`pipeline/clean_data.py`)

| | Inainte | Dupa |
|---|---:|---:|
| Anunturi | 785.741 | 607.499 |
| Competente distincte | 252 | 232 |
| Valori pentru program | 47 | 4 |
| Cu salariu folosibil la filtrare | 22.003 | 24.696 |

- **Duplicate:** acelasi titlu, companie si locatie; se pastreaza cel mai recent (178.241 eliminate).
- **Competente:** text -> lista, litere mici, 14 sinonime unificate (`powerbi` -> `power bi`,
  `golang` -> `go`), eliminate cele din mai putin de 5 anunturi. Fiecare are o categorie
  (cloud, programming, databases, bi_analyst_tools...), din coloana `job_type_skills`, cu
  cateva corectii manuale.
- **Salariu:** cel orar devine anual (x 2080 h). Valorile din afara percentilelor 1-99
  (34.341 - 255.000 USD) sunt marcate si nu se folosesc la filtrare.
- **Program:** valorile combinate ("Full-time and Part-time") se impart in 4 valori standard:
  Full-time, Part-time, Contractor, Internship.
- **Remote:** locatia "Anywhere" inseamna remote.
- **ID stabil:** `job-` + primele 16 caractere din `sha1("titlu|companie|locatie|data")`.

**Cazuri particulare gasite in date:**

- 21.781 de anunturi aveau tara "Sudan", dar locatii ca "Dallas, TX" sau "Texas": cautarea
  autorului setului dupa "Sudan" a intors joburi din SUA. Le-am corectat in "United States".
- Salariul lipseste la ~96% din joburi, asa ca filtrul pastreaza joburile fara salariu.
- 95.570 de joburi (117.037 inainte de eliminarea duplicatelor) nu au competente si nu intra in catalog.

### Catalogul din Recombee (`pipeline/build_subset.py`)

Planul gratuit Recombee permite 20.000 de itemi pe toata organizatia, asa ca in Recombee sunt
**18.000 de joburi**, alese astfel:

- doar joburi cu competente si program;
- toata Romania (2.747) si 1.500 din Germania, pentru scenariile din demo;
- restul stratificat pe rol (proportional cu radical din numarul de joburi, ca rolurile mici
  sa fie reprezentate: de la 3.500 Data Engineer la 704 Cloud Engineer) si pe tara (108 tari).

Tot aici se calculeaza **IDF-ul** competentelor, pe toate cele 511.929 de joburi cu competente,
si se pun deoparte **500 de joburi de test** (50 pe rol) pentru evaluare.

## 3. Configuratia Recombee

**Proprietati** (`recombee/setup_schema.py`):

| Job (item) | Tip | | Utilizator | Tip |
|---|---|---|---|---|
| `title`, `title_short`, `company`, `country` | string | | `target_role`, `country` | string |
| `remote`, `has_skills` | boolean | | `accepts_remote`, `is_synthetic` | boolean |
| `schedule`, `skills` | set | | `schedule`, `skills` | set |
| `salary_year` | double | | `min_salary` | double |
| `posted_at` | timestamp | | | |

**Filtrul ReQL** (`recombee/reql.py`), construit din profil. Un job trece daca e in tara
candidatului sau e remote si candidatul accepta remote, are programul ales si salariul e cel
putin cel minim sau lipseste. Exemplu pentru Ana:

```text
('country' == "Romania" or 'remote' == true) and ("Full-time" in 'schedule')
  and ('salary_year' == null or 'salary_year' >= 30000.0)
```

**Boosterul ReQL:** rolul dorit primeste dublu: `if 'title_short' == "Data Analyst" then 2 else 1`.

**Interactiunile** se trimit cu `recommId`-ul listei din care a venit actiunea:

| Actiune in aplicatie | Apel Recombee |
|---|---|
| deschide jobul | `AddDetailView` |
| Salveaza | `AddBookmark` |
| Aplica | `AddPurchase` |
| Imi place / Nu imi place | `AddRating` (+1 / -1) |

Alte apeluri: `RecommendItemsToItem` (joburi similare), `SearchItems` (cautare personalizata),
`DeleteUser` (stergerea profilului).

## 4. Scorul local

`scoring/scoring.py`, functia `score_local(profil, job)`:

```text
S_local    = 0.65 * S_skill + 0.25 * S_titlu + 0.10 * S_atribute

S_skill    = F1(acoperire, relevanta)
  acoperire = suma IDF a competentelor comune / suma IDF a competentelor cerute de job
  relevanta = suma IDF a competentelor comune / suma IDF a competentelor candidatului
S_titlu    = 1 daca rolul jobului e cel dorit, altfel cel mult 0.8 dupa cuvintele comune
S_atribute = media a 3 verificari: tara sau remote, program, salariu (0.5 daca lipseste)

idf(s)     = log(N / numarul de joburi care cer s)
```

- **IDF:** competentele rare conteaza mai mult. sql are 0.57 (o cer aproape toate joburile),
  airflow 2.74. Exemplu: Ana are sql, python, tableau; jobul cere si airflow. Numarat simplu
  are 75% din competente, ponderat cu IDF doar 51%, pentru ca ii lipseste tocmai cea rara.
- **De ce F1:** cu doar acoperirea, un job care cere doar python si sql are 100% pentru oricine.
  F1 cere ca jobul sa foloseasca si competentele candidatului.
- Intoarce si `matched` / `total` ("Ai X din Y"), competentele lipsa ordonate dupa IDF si
  componentele scorului, afisate in aplicatie la "Cum s-a calculat potrivirea".
- Joburile fara competente se potrivesc doar dupa titlu si atribute.

## 5. Scorul final cu alfa

`recombee/recommender.py`, functia `recommend`:

```text
scor = alfa * S_local + (1 - alfa) * S_recombee + 0.05 * noutate
alfa = 1 / (1 + n / 10)        n = numarul de interactiuni ale utilizatorului
```

| n | alfa | Ce conteaza |
|---:|---:|---|
| 0 | 1.00 | doar profilul (cold start) |
| 10 | 0.50 | jumatate profil, jumatate Recombee |
| 30 | 0.25 | mai ales Recombee, care a invatat din interactiuni |

- **S_recombee:** Recombee nu intoarce scoruri, doar ordinea, asa ca folosim pozitia
  normalizata pe cei 200 de candidati (primul = 1, ultimul = 0).
- **Noutate:** 1 pentru cel mai nou job dintre candidati, scade liniar la 0 in 30 de zile.
  Referinta e cel mai nou candidat, pentru ca datele sunt din 2023.
- Cele 10 joburi sunt alese dupa scorul final si afisate dupa potrivirea cu profilul.

## 6. Modelul utilizatorului

| Ce colectam | Unde | La ce folosim |
|---|---|---|
| rolul dorit, competentele (3-10), tara, remote, program, salariul minim | Recombee (proprietati ale utilizatorului) si evidenta locala | filtru, booster, scorul local |
| interactiunile (vizualizari, salvari, aplicari, like / dislike) | Recombee | modelul Recombee (colaborativ, populare) |
| n = numarul de interactiuni | evidenta locala (`.jobmatch_users.json`, nu e in git) | alfa |

- **Nu salvam CV-ul**, doar competentele. Orice alt camp din profil e ignorat.
- **Stergerea profilului (GDPR):** pe pagina Profil, "Sterge profilul meu" sterge utilizatorul si
  interactiunile lui din Recombee (`DeleteUser`) si intrarea din evidenta locala.
- Utilizatorii sintetici au `is_synthetic = true`, ca sa se poata deosebi de cei reali.

## 7. Aplicatia si flow-urile

Aplicatia e facuta in Streamlit (`app/streamlit_app.py`) si are 5 ecrane:

| Ecran | Ce face | Apeluri Recombee |
|---|---|---|
| **Profil** | chestionarul: rol, competente (cu autocompletare din vocabular), tara, remote, program, salariu; stergerea profilului | `SetUserValues`, `DeleteUser` |
| **Pentru tine** | top 10 cu potrivirea in procente si "Ai X din Y competente" | `RecommendItemsToUser` (200) + scorul final |
| **Pagina jobului** | competentele (lipsa cu rosu), "Cum s-a calculat potrivirea", Salveaza / Aplica / Imi place / Nu imi place, joburi similare | interactiunile, `RecommendItemsToItem` |
| **Cautare** | cautare personalizata, optional doar printre joburile care trec filtrul | `SearchItems` |
| **Vizitator anonim** | joburi populare si noi din tara aleasa; dupa 2 joburi deschise, joburi similare | `RecommendItemsToUser` |

Din bara laterala se alege contul (utilizator nou, `demo-ana`, `demo-mihai` sau un utilizator
salvat); tot acolo se vad `n` si `alfa`.

**Flow-uri pregatite:**

1. **Ana** (Data Analyst; sql, excel, python, tableau, power bi; Romania, accepta remote):
   primeste joburi Data Analyst din Romania si remote. Deschide, salveaza, aplica; `n` creste,
   alfa scade, iar recomandarile se schimba.
2. **Mihai** (Data Engineer; python, sql, spark, aws, airflow, kafka; Germania, fara remote,
   salariu minim 60.000): filtru strict pe tara. Ordonarea conteaza: 8-9 din cele 10 joburi
   din top nu erau in primele 10 ale Recombee, ci veneau de pe locuri ca 60 sau 110, urcate de
   scorul local pentru ca folosesc mai multe din competentele lui.
3. **Vizitator anonim** (cold start): fara profil vede joburile populare din tara aleasa; dupa
   ce deschide 2 joburi, primeste joburi similare.

`python3 -m recombee.demo_mvp` si `python3 -m recombee.demo_stage5` arata aceleasi lucruri
in terminal (top 10 pentru Ana si Mihai, top-ul Anei pentru n = 0 / 10 / 30, stergerea).

## 8. Cold start si long tail

| Situatie | Ce facem |
|---|---|
| **Vizitator fara cont** | joburi populare din tara lui; dupa cateva vizualizari, Recombee personalizeaza |
| **Utilizator nou** (n = 0) | alfa = 1: conteaza doar profilul, pentru ca Recombee nu stie nimic despre el |
| **Profil cu putine competente** | `complete_profile` (`scoring/cold_start.py`) adauga pana la 5 competentele tipice rolului, cu prioritate cele din aceleasi categorii (ex. Data Analyst cu excel -> + sql, tableau, power bi, python) |
| **Sistem nou, fara utilizatori** | 300 de persona sintetice cu 4.274 de interactiuni, incarcate in Recombee |

**Persona si interactiunile sintetice** (`pipeline/synthetic.py`): rolul, tara si competentele
urmeaza distributia din date; interactiunile sunt mai probabile la joburile cu scor local mare
(vizualizare -> salvare -> aplicare). Joburile de test nu primesc interactiuni. Fiind generate
din scorul nostru, nu dovedesc singure ca sistemul merge: rostul lor e ca Recombee sa nu
porneasca de la zero.

**Long tail:** joburile fara interactiuni (86% din catalog). Pentru utilizatorii noi, Recombee
recomanda aproape numai joburi populare (91% din recomandari, vezi evaluarea). Scorul pe
competente, cu IDF, aduce si joburile de nisa: acopera de 4 ori mai mult din catalog.

## 9. Evaluarea offline

`eval/evaluate.py`. Pentru fiecare dintre cele 500 de joburi de test se face un profil din
competentele lui (scoase 20-40%, adaugate 1-2) si se verifica daca jobul apare in top 10.

| Metoda | HR@10 | MRR@10 | NDCG@10 | Acoperire catalog | Din coada lunga |
|---|---:|---:|---:|---:|---:|
| Cele mai noi din tara | 0.030 | 0.008 | 0.013 | 3.3% | 84.7% |
| Doar filtrul pe rol | 0.244 | 0.082 | 0.119 | 9.6% | 77.6% |
| Jaccard simplu | 0.740 | 0.543 | 0.590 | 21.1% | 73.7% |
| **S_local** | **0.864** | **0.707** | **0.745** | 21.1% | 73.3% |
| Recombee singur | 0.068 | 0.025 | 0.035 | 4.6% | 9.1% |
| Recombee + S_local (alfa = 1) | 0.340 | 0.303 | 0.312 | 12.9% | 30.1% |
| Hibrid cu alfa = 0.5 | 0.298 | 0.236 | 0.251 | 9.1% | 17.5% |

- IDF-ul si titlul ajuta: S_local bate Jaccard-ul simplu (0.86 fata de 0.74 la HR@10).
- Pentru utilizatori noi, alfa = 1 e cea mai buna alegere; cu mai multa pondere pe Recombee
  rezultatul scade (0.34 la alfa = 1, 0.18 la alfa = 0.25), ceea ce sustine formula lui alfa.
- Jobul cautat e printre cei 200 de candidati Recombee doar in 34.6% din cazuri, iar sistemul
  ajunge la 34.0%: limita e la candidati, nu la ordonare.
- Rolurile specializate (Software, ML, Cloud Engineer) au HR@10 peste 0.9; cele generale
  (Data Analyst, Data Scientist) in jur de 0.67, pentru ca multe joburi cer aceleasi competente.

Evaluarea favorizeaza metodele pe competente (profilul de test e facut din competentele
jobului) si nu poate masura cat ajuta Recombee dupa ce utilizatorul are istoric.

## 10. Instalare si rulare

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # apoi completeaza RECOMBEE_PRIVATE_TOKEN
```

`.env` contine tokenul privat Recombee si nu se pune in git. Toate comenzile se ruleaza din
radacina proiectului.

**Aplicatia** (baza Recombee e deja populata):

```bash
python3 -m streamlit run app/streamlit_app.py
```

**Testele** (fara Recombee):

```bash
python3 -m pytest
```

**Pipeline-ul de date** (fisierele generate sunt deja in `data/`, deci nu e nevoie de el ca sa
mearga aplicatia):

```bash
python3 -m pipeline.clean_data --csv data_jobs.csv   # curatarea (~1 min)
python3 -m pipeline.build_subset                     # IDF, cele 18.000 de joburi, setul de test
python3 -m pipeline.synthetic                        # persona si interactiuni sintetice
python3 -m eval.evaluate --cached                    # evaluarea, cu raspunsurile Recombee salvate
```

**O baza Recombee noua** (dupa ce se pune noul DB id in `.env`):

```bash
python3 -m recombee.setup_schema                                    # proprietatile
python3 -m recombee.load_catalog --parquet data/subset_recombee.parquet
python3 -m pipeline.synthetic --upload                              # o singura data
```

**Verificari** (fac cateva cereri Recombee):

```bash
python3 -m recombee.test_filters    # filtrul din Recombee = filtrul din Python, pentru Ana si Mihai
python3 -m recombee.demo_mvp        # top 10 pentru Ana si Mihai
python3 -m recombee.demo_stage5     # alfa, get_recombee_scores, stergerea unui utilizator
python3 -m recombee.recombee_client # cererile facute luna aceasta de pe acest calculator
```

Atentie: limita de 20.000 de itemi e pe toata organizatia Recombee; `recombee.clear_data`
sterge toate joburile si toti utilizatorii.

## 11. Structura codului

```text
pipeline/                 # datele
  clean_data.py           # curatarea setului
  skills.py               # sinonime si categorii pentru competente
  build_subset.py         # IDF, cele 18.000 de joburi, setul de test
  synthetic.py            # competentele tipice pe rol, persona si interactiuni sintetice
scoring/
  scoring.py              # score_local
  cold_start.py           # complete_profile
recombee/
  recombee_client.py      # conexiune, loturi, reincercari, contor de cereri
  setup_schema.py         # proprietatile itemilor si utilizatorilor
  load_catalog.py         # incarcarea catalogului
  reql.py                 # filtrul si boosterul ReQL + varianta lor in Python
  recommender.py          # recomandarea, scorul final cu alfa, interactiunile, stergerea
  user_store.py           # evidenta locala: profil si n
  profiles.py             # profilurile demo (Ana, Mihai)
  fallback_scoring.py     # Jaccard simplu, daca scoring/ lipseste
  load_sample.py, clear_data.py, test_filters.py, demo_mvp.py, demo_stage5.py
app/
  streamlit_app.py        # cele 5 ecrane
  data.py                 # roluri, vocabular, tari, joburi noi
eval/
  evaluate.py             # evaluarea offline
  recombee_candidates.json# raspunsurile Recombee salvate
data/                     # vocabularul, IDF, subsetul, setul de test, datele sintetice
tests/                    # teste pentru filtru, recomandare, scor, cold start, alfa, GDPR
```

## 12. Limite si pasi urmatori

**Limite:**

- Datele sunt din 2023, iar competentele sunt extrase automat din text de autorul setului.
- Nu avem utilizatori reali; interactiunile din Recombee sunt sintetice.
- In catalog raman ~300 de joburi cu acelasi titlu si aceeasi companie in aceeasi tara, care
  difera doar prin oras.
- Planul gratuit Recombee limiteaza catalogul la 18.000 de joburi.

**Pasi urmatori:**

- Pentru utilizatorii noi, candidati si din scorul local, nu doar de la Recombee (evaluarea
  arata ca jobul cautat e printre cei 200 de candidati Recombee doar in 35% din cazuri).
- Apelarea lui `complete_profile` din ecranul de profil (acum ecranul cere minim 3 competente).
- O evaluare cu utilizatori reali, care sa masoare si efectul lui alfa in timp.

## 13. Surse

- Setul de date: Luke Barousse, `data_jobs`, <https://huggingface.co/datasets/lukebarousse/data_jobs>
- Recombee: documentatia API si ReQL, <https://docs.recombee.com>
- Streamlit: <https://streamlit.io>
