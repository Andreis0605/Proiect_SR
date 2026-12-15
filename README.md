# JobMatch - recomandare de joburi din domeniul datelor

Proiect pentru cursul Sisteme de Recomandare.
Echipa: Andrei Stan, Matei Dragusin.

Sistemul recomanda joburi din setul `lukebarousse/data_jobs` (Hugging Face), combinand
recomandarile Recombee cu un scor local pe competente.

## Structura

```
recombee/            # partea Andrei: Recombee (schema, client, incarcare)
  recombee_client.py # conexiune, loturi (Batch), reincercari, contor de cereri
  setup_schema.py    # creeaza proprietatile itemilor si utilizatorilor
  load_sample.py     # incarca un esantion brut de joburi si il citeste inapoi
  clear_data.py      # sterge itemii si utilizatorii, pastreaza schema
  load_catalog.py    # incarca catalogul (parquet de la Matei sau subset brut)
  reql.py            # filtrul si boosterul ReQL + varianta lor in Python
  profiles.py        # profilurile demo (Ana, Mihai)
  test_filters.py    # verifica filtrul pe Ana si Mihai direct in Recombee
  recommender.py     # MVP: profil -> 200 candidati Recombee -> reordonare -> top 10; interactiuni
  fallback_scoring.py# scor local provizoriu (Jaccard) pana vine score_local de la Matei
  demo_mvp.py        # demo + verificare Etapa 3 pe Ana si Mihai
app/                 # aplicatia demo (Streamlit)
  streamlit_app.py   # cele 5 ecrane: profil, pentru tine, job, cautare, anonim
  data.py            # roluri, vocabular de competente, tari, joburi noi
tests/
  test_reql.py       # teste locale pentru filtru (fara Recombee)
  test_recommender.py# teste locale pentru reordonare, scor provizoriu, interactiuni
  test_app_data.py   # teste locale pentru datele aplicatiei si listele Recombee
requirements.txt
.env.example         # model pentru .env (DB id, token, regiune)
```

Urmeaza, conform planului: `data/`, `scoring/`, `app/`, `eval/`.

## Instalare

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # apoi pune tokenul privat Recombee in .env
```

`.env` contine tokenul si NU se pune in git (e in `.gitignore`).
Tokenul se trimite intre noi pe un canal privat, nu prin repository.

Toate comenzile se ruleaza din radacina proiectului, cu mediul `.venv` activat.

## Ce am facut pana acum

### Etapa 1 (Andrei) - Pregatirea Recombee: gata

- Baza de date Recombee: `andrei-stan-test-org-dev`, regiunea `EU_WEST`.
  (In plan apare `jobmatch-db`; codul citeste ID-ul din `.env`, deci nu conteaza.)
- Schema creata si verificata cu `python3 -m recombee.setup_schema`:

  | Itemi (joburi) | Tip | | Utilizatori | Tip |
  |---|---|---|---|---|
  | `title` | string | | `target_role` | string |
  | `title_short` | string | | `skills` | set |
  | `company` | string | | `country` | string |
  | `country` | string | | `accepts_remote` | boolean |
  | `remote` | boolean | | `schedule` | set |
  | `schedule` | set | | `min_salary` | double |
  | `salary_year` | double (poate lipsi) | | `is_synthetic` | boolean |
  | `skills` | set | | | |
  | `has_skills` | boolean | | | |
  | `posted_at` | timestamp | | | |

- Clientul `recombee_client.py`:
  - citeste `RECOMBEE_DB_ID`, `RECOMBEE_PRIVATE_TOKEN`, `RECOMBEE_REGION` din `.env`;
  - trimite cererile in loturi (`send_batch`, implicit cate 1.000, maxim 10.000);
  - reincearca cu backoff exponential la timeout, 429 si 5xx;
  - numara cererile pe luna in `.recombee_usage.json` (local, nu e in git) si avertizeaza
    la 80% din limita de 100.000. Numaratoarea e prudenta: fiecare cerere dintr-un lot si
    fiecare reincercare conteaza separat.
- Test pe un esantion brut de 300 de joburi (`python3 -m recombee.load_sample --n 300`):
  - 300 de joburi valide, 265 cu competente, doar 13 cu salariu;
  - incarcate cu `SetItemValues(cascade_create=True)`, citite inapoi si comparate: OK;
  - un utilizator de test, `test-user-ana` (`is_synthetic = true`), scris si citit inapoi: OK.
- Datele de test au fost sterse cu `python3 -m recombee.clear_data`; baza a ramas goala, cu schema.

### Etapa 2 (Andrei) - Catalog, filtre si boostere: gata partial (vezi "Ce lipseste")

Setul curatat de la Matei nu e gata, asa ca lucram pe un subset brut ales dupa aceleasi
reguli: doar joburi cu competente, toate rolurile reprezentate, plus joburi din tarile
din demo (Romania, Germania).

- `load_catalog.py` incarca joburile cu `SetItemValues(cascade_create=True)`, in loturi,
  si refuza mai mult de 20.000 de joburi.
  - acum: `python3 -m recombee.load_catalog --raw 2000`
  - cand vine subsetul: `python3 -m recombee.load_catalog --parquet data/subset_recombee.parquet`
- **Filtrul ReQL** (`reql.build_filter`) e construit din profil. Un job trece daca:
  - e in tara candidatului **sau** e remote si candidatul accepta remote;
  - are cel putin unul dintre programele alese;
  - salariul e cel putin cel minim **sau** lipseste.

  Exemplu pentru Ana:
  ```
  ('country' == "Romania" or 'remote' == true) and ("Full-time" in 'schedule')
    and ('salary_year' == null or 'salary_year' >= 30000.0)
  ```
- **Boosterul** (`reql.build_booster`): `if 'title_short' == "Data Analyst" then 2 else 1`.
- **Verificare:**
  - `python3 -m pytest` ruleaza testele locale ale filtrului, fara cereri Recombee;
  - `python3 -m recombee.test_filters` compara, pentru Ana si Mihai, joburile care trec
    filtrul in Recombee cu cele calculate in Python (trebuie sa fie identice), apoi cere
    top 10 cu `RecommendItemsToUser` (filter + booster).
- **Consumul:** `python3 -m recombee.recombee_client` arata cate cereri s-au facut luna
  aceasta (contorul local; cifra oficiala e in Recombee Admin UI).

Rezultat: subsetul brut e incarcat in Recombee, iar `test_filters` da **IDENTIC** pentru
Ana si Mihai (Recombee si Python selecteaza exact aceleasi joburi).

#### Ce lipseste din Etapa 2 (de facut cand vin datele / informatiile)

- [ ] **Catalogul curatat nu e incarcat.** `subset_recombee.parquet` de la Matei nu exista
  inca; in Recombee e subsetul brut. Cand vine: `python3 -m recombee.clear_data`, apoi
  `python3 -m recombee.load_catalog --parquet data/subset_recombee.parquet`, apoi din nou
  `python3 -m recombee.test_filters`.
- [ ] **Profilurile Ana si Mihai sunt provizorii.** Valorile din `recombee/profiles.py` nu
  sunt luate din slide-ul de cazuri concrete; trebuie aliniate si testul rerulat.
- [ ] **Salariile aberante nu sunt excluse din filtru.** Planul cere ca valorile din afara
  percentilelor 1-99 sa nu fie folosite la filtrare. Subsetul brut nu le marcheaza; in
  contractul de mai jos, Matei le pune pe NaN, si atunci filtrul le trateaza ca "fara salariu".
- [ ] **Consumul e urmarit doar local.** Contorul din `.recombee_usage.json` e prudent, dar
  nu a fost comparat cu cifra oficiala din Recombee Admin UI.
- [ ] **Top 10 nu e inca relevant.** Fara interactiuni, Recombee alege aproape la intamplare
  printre joburile care trec filtrul; s-a verificat doar ca filtrul si boosterul sunt
  respectate. Reordonarea dupa scorul local vine in Etapa 3.

#### Contractul pentru `subset_recombee.parquet` (pentru Matei)

O coloana `item_id` (ID-ul jobului, vezi formula de mai jos) si cate o coloana pentru
fiecare proprietate din schema:

| Coloana | Tip in parquet |
|---|---|
| `item_id` | string, unic |
| `title`, `title_short`, `company`, `country` | string |
| `remote`, `has_skills` | bool |
| `schedule`, `skills` | lista de string-uri (`schedule` doar valori standard) |
| `salary_year` | float, NaN daca lipseste sau e in afara percentilelor 1-99 |
| `posted_at` | datetime UTC (sau unix in secunde) |

### Etapa 3 (Andrei) - MVP: Recombee alege, noi reordonam: gata partial (vezi "Ce lipseste")

Flux (`recombee/recommender.py`):

1. `save_profile` salveaza profilul cu `SetUserValues`.
2. `recommend` cere 200 de candidati cu
   `RecommendItemsToUser(user, 200, filter, booster, return_properties=True)`,
   calculeaza `score_local(profil, job)` pentru fiecare si pastreaza primii 10.
   La scor egal ramane ordinea Recombee (deci si efectul boosterului).
3. `log_interaction` trimite actiunile din aplicatie, cu `recommId`-ul recomandarii:

   | Actiune | Apel Recombee |
   |---|---|
   | `view` (deschide detaliile) | `AddDetailView` |
   | `bookmark` (salveaza) | `AddBookmark` |
   | `apply` (aplica) | `AddPurchase` |
   | `like` / `dislike` | `AddRating` (+1 / -1) |

**Scorul local:** daca exista `scoring/scoring.py` (Matei), se foloseste automat. Pana
atunci se foloseste `recombee/fallback_scoring.py`: Jaccard simplu, competentele lipsa
ordonate alfabetic.

**Verificare:**
- `python3 -m pytest` ruleaza testele locale;
- `python3 -m recombee.demo_mvp` afiseaza top 10 pentru Ana si Mihai, cu "Ai X din Y" si
  competentele lipsa, si verifica conditia "Gata cand";
- `python3 -m recombee.demo_mvp --profile demo-ana --interact` trimite cateva interactiuni
  si cere din nou recomandarile.

**Rezultat** (`demo_mvp`, cu scorul provizoriu):

- Ana si Mihai primesc cate 10 joburi reordonate, fiecare cu "Ai X din Y" si competentele
  lipsa; toate trec filtrul. Verificarea "Gata cand" da OK pentru amandoi.
- Reordonarea conteaza: 8 din 10 (Ana) si 9 din 10 (Mihai) joburi din top nu erau in
  primele 10 ale Recombee (ex. primul job al Anei era pe locul 46 la Recombee).
- Dupa 6 interactiuni ale Anei (view, bookmark, apply, like, dislike), toate trimise cu
  `recommId`, top-ul s-a schimbat: 6 joburi au iesit, 6 au intrat. Joburile cu care a
  interactionat nu mai apar, iar alte joburi au urcat in lista Recombee (ex. de pe 65 pe 4).

#### Ce lipseste din Etapa 3

- [ ] **`score_local`-ul real nu e gata.** Se foloseste scorul provizoriu (Jaccard).
  Acesta nu tine cont de titlu, asa ca dupa interactiuni in top-ul Anei au ramas doar 2
  joburi "Data Analyst" din 10. `S_titlu` din scorul lui Matei ar trebui sa corecteze asta.
- [ ] **Competentele lipsa nu sunt ordonate dupa IDF.** Sunt ordonate alfabetic pana vine
  `idf.json` / `score_local` de la Matei.
- [ ] **De verificat in documentatia Recombee:** de ce joburile cu care s-a interactionat
  dispar din recomandari. Pentru dislike si apply e comportamentul dorit; pentru
  bookmark si view trebuie decis daca vrem sa ramana in lista.
- [ ] **Duplicate in datele brute:** "Senior Data Analyst | Siemens Energy | Romania" apare
  de doua ori (ID-uri diferite). Deduplicarea lui Matei ar trebui sa le elimine; daca
  difera doar orasul sau data, trebuie decis cum se trateaza.
- [ ] **Profilurile Ana si Mihai sunt tot provizorii** (vezi Etapa 2).

#### Contractul pentru `score_local` (pentru Matei)

`scoring/scoring.py` trebuie sa expuna `score_local(profil: dict, job: dict) -> dict`:

- `profil`: `target_role`, `skills`, `country`, `accepts_remote`, `schedule`, `min_salary`;
- `job`: proprietatile itemului asa cum vin din Recombee (`title`, `title_short`, `skills`, ...);
- rezultat:

  | Cheie | Tip | Ce e |
  |---|---|---|
  | `score` | float in [0, 1] | `S_local` |
  | `matched` | int | competente comune ("Ai X ...") |
  | `total` | int | competente cerute de job ("... din Y") |
  | `missing` | list[str] | competente lipsa, ordonate dupa IDF |
  | `no_skills` | bool | jobul nu are competente (potrivit doar dupa titlu) |

Daca `scoring/` e un folder, trebuie sa aiba si `__init__.py`.

### Etapa 4 (Andrei) - Aplicatia demo: gata partial (vezi "Ce lipseste")

Aplicatia e facuta in Streamlit: `python3 -m streamlit run app/streamlit_app.py`.

| Ecran | Ce face | Apeluri Recombee |
|---|---|---|
| **Profil** | chestionarul de cold start: rol (cele 10 categorii), 3-10 competente cu autocompletare, tara, remote, program, salariu minim; butonul "Vezi joburi" | `SetUserValues` |
| **Pentru tine** | top 10 cu titlu, companie, locatie/remote, potrivire in procente, "Ai X din Y competente" | `RecommendItemsToUser` (200) + reordonare locala |
| **Pagina jobului** | competentele cerute (lipsa cu rosu, "Iti lipsesc: ..."), butoanele Salveaza / Aplica / Imi place / Nu imi place, "Joburi similare" | `AddDetailView`, `AddBookmark`, `AddPurchase`, `AddRating`, `RecommendItemsToItem` |
| **Cautare** | cautare personalizata, optional doar printre joburile care trec filtrul profilului | `SearchItems` |
| **Vizitator anonim** | joburi populare si noi din tara aleasa; dupa 2 joburi deschise apar "Joburi similare cu ce ai vazut" | `RecommendItemsToUser` (fara profil); "Noi" vine din catalog, fara cereri |

Detalii:
- Din bara laterala se poate alege contul: utilizator nou sau profilurile demo `demo-ana` /
  `demo-mihai` (precompletate).
- Toate interactiunile se trimit cu `recommId`-ul listei din care a fost deschis jobul.
  Dupa o interactiune, "Pentru tine" se recalculeaza la urmatoarea vizita.
- `AddDetailView` se trimite o singura data per job deschis, iar listele sunt tinute in
  sesiune, ca sa nu se consume cereri la fiecare click (Streamlit reruleaza scriptul).
- Vocabularul de competente vine din `data/skills_vocab.csv` (Matei) daca exista; altfel din
  competentele catalogului din Recombee; altfel dintr-o lista scrisa manual.
- Catalogul e citit din Recombee o data pe ora (cache), pentru vocabular, tari si "Noi".
- Bara laterala arata cereri Recombee consumate luna aceasta.

**Rezultat:** drumul din "Gata cand" functioneaza in aplicatie: profil -> recomandari ->
pagina jobului -> interactiune -> recomandari actualizate.

#### Ce lipseste din Etapa 4

- [ ] **Cautarea si vizitatorul anonim** nu au fost confirmate separat; s-a verificat drumul
  principal. De parcurs: o cautare ("spark", "power bi") si 2 joburi deschise ca anonim.
- [ ] **Vocabularul de competente nu e cel al lui Matei.** Autocompletarea foloseste
  competentele din catalogul Recombee (brut, fara sinonime). Cand vine
  `data/skills_vocab.csv`, e preluat automat.
- [ ] **Scorul afisat e cel provizoriu** (Jaccard), pana vine `score_local` (vezi Etapa 3).
- [ ] **Profilul unui utilizator nou traieste doar in sesiune.** In Recombee ramane salvat,
  dar la reincarcarea paginii aplicatia creeaza alt utilizator. Pentru demo se folosesc
  conturile `demo-ana` / `demo-mihai`. Evidenta locala a utilizatorilor (necesara si pentru
  `n` din Etapa 5 si pentru stergerea GDPR) vine in Etapa 5.
- [ ] **"Joburi similare" la anonim** folosesc `RecommendItemsToUser` pe istoricul
  vizitatorului (toate joburile vazute), nu `RecommendItemsToItem` pe ultimul job; pe pagina
  unui job se foloseste `RecommendItemsToItem`.
- [ ] **Joburile cu care s-a interactionat dispar din recomandari** (vezi Etapa 3): ramane
  de decis daca bookmark / view trebuie sa le pastreze in lista.

### Ce trebuie stiut pentru etapele urmatoare

- **ID-ul joburilor** (important pentru Matei): `make_job_id` din `recombee/load_sample.py`
  face `job-` + primele 16 caractere din `sha1("titlu|companie|locatie|data")`, cu fiecare
  camp `strip().lower()`. Curatarea datelor trebuie sa foloseasca exact aceeasi formula,
  altfel ID-urile nu se potrivesc.
- **Salariul lipseste la majoritatea joburilor** (13 din 300 in esantion), deci filtrul din
  Etapa 2 trebuie sa pastreze joburile fara salariu.
- **`clear_data.py` sterge TOT** (toate joburile si toti utilizatorii), nu doar datele de test.
  Dupa ce se incarca subsetul curatat si persona sintetice, se foloseste cu grija.

## Comenzi utile

```bash
python3 -m recombee.setup_schema                   # creeaza / verifica schema
python3 -m recombee.load_sample --dry-run --n 300  # arata ce s-ar trimite, fara Recombee
python3 -m recombee.load_sample --n 300            # incarca esantionul si il verifica
python3 -m recombee.clear_data                     # goleste baza, pastreaza schema
python3 -m recombee.load_catalog --raw 2000        # incarca subsetul brut (Etapa 2)
python3 -m recombee.test_filters                   # testeaza filtrul pe Ana si Mihai
python3 -m recombee.demo_mvp                       # top 10 reordonat pentru Ana si Mihai (Etapa 3)
python3 -m recombee.demo_mvp --profile demo-ana --interact  # + interactiuni
python3 -m streamlit run app/streamlit_app.py      # aplicatia demo (Etapa 4)
python3 -m recombee.recombee_client                # consumul de cereri luna aceasta
python3 -m pytest                                  # teste locale
```
