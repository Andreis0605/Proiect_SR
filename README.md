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
  user_store.py      # evidenta locala: profil + numarul de interactiuni (Etapa 5)
  demo_stage5.py     # verificare Etapa 5: alfa, scor final, GDPR
app/                 # aplicatia demo (Streamlit)
  streamlit_app.py   # cele 5 ecrane: profil, pentru tine, job, cautare, anonim
  data.py            # roluri, vocabular de competente, tari, joburi noi
tests/
  test_reql.py       # teste locale pentru filtru (fara Recombee)
  test_recommender.py# teste locale pentru reordonare, scor provizoriu, interactiuni
  test_app_data.py   # teste locale pentru datele aplicatiei si listele Recombee
  test_stage5.py     # teste locale pentru alfa, scorul final, evidenta locala, GDPR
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

- [x] **Catalogul curatat e incarcat** (rezolvat in Etapa 5): in Recombee e
  `subset_recombee.parquet` de la Matei (18.000 de joburi, dintre care 2.747 in Romania si
  1.499 in Germania), plus persona si interactiunile sintetice.
  De rerulat pe el: `python3 -m recombee.test_filters`.
- [ ] **Profilurile Ana si Mihai sunt provizorii.** Valorile din `recombee/profiles.py` nu
  sunt luate din slide-ul de cazuri concrete; trebuie aliniate si testul rerulat.
- [x] **Salariile aberante sunt excluse din filtru** (rezolvat de Matei): valorile din afara
  percentilelor 1-99 sunt marcate (`salary_outlier`) si au `salary_year` = NaN, deci filtrul
  le trateaza ca "fara salariu".
- [ ] **Consumul e urmarit doar local, pe fiecare calculator.** Contorul din
  `.recombee_usage.json` nu include cererile facute de Matei (incarcarea a 18.000 de joburi,
  300 de persona si 4.274 de interactiuni sintetice = 22.574 de cereri, plus evaluarea),
  desi limita de 100.000 e pe baza de date.
  Cifra reala trebuie verificata in Recombee Admin UI.
- [x] **Top 10 relevant** (rezolvat in Etapele 3 si 5): reordonare dupa scorul local, apoi
  combinare cu alfa; Recombee are acum si interactiunile sintetice.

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

- [x] **`score_local`-ul real e folosit** (rezolvat de Matei): `scoring/scoring.py` exista,
  iar `get_scorer` il alege automat in locul scorului provizoriu. Include `S_titlu`.
- [x] **Competentele lipsa sunt ordonate dupa IDF** (in `score_local` al lui Matei).
- [ ] **De verificat in documentatia Recombee:** de ce joburile cu care s-a interactionat
  dispar din recomandari. Pentru dislike si apply e comportamentul dorit; pentru
  bookmark si view trebuie decis daca vrem sa ramana in lista.
- [ ] **Duplicate partiale in catalog:** Matei elimina duplicatele dupa titlu, companie si
  locatie. In subset raman insa 300 de joburi cu acelasi titlu si aceeasi companie in aceeasi
  tara, diferind doar orasul (ex. acelasi post in doua orase). De decis daca le pastram.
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
- [x] **Vocabularul de competente e cel al lui Matei:** `data/skills_vocab.csv` exista si
  e preluat automat (coloana `skill`).
- [x] **Scorul afisat e `score_local` al lui Matei** (vezi Etapa 3).
- [x] **Profilul unui utilizator nou ramane salvat** (rezolvat in Etapa 5): evidenta locala
  (`.jobmatch_users.json`) il pastreaza, iar contul apare in lista din bara laterala.
- [ ] **"Joburi similare" la anonim** folosesc `RecommendItemsToUser` pe istoricul
  vizitatorului (toate joburile vazute), nu `RecommendItemsToItem` pe ultimul job; pe pagina
  unui job se foloseste `RecommendItemsToItem`.
- [ ] **Joburile cu care s-a interactionat dispar din recomandari** (vezi Etapa 3): ramane
  de decis daca bookmark / view trebuie sa le pastreze in lista.

### Etapa 5 (Andrei) - Versiunea finala cu alfa: in lucru

**Scorul final** (`recombee/recommender.py`, functia `recommend`):

```
scor  = alfa * S_local + (1 - alfa) * S_recombee + 0.05 * noutate
alfa  = 1 / (1 + n / 10)        n = numarul de interactiuni ale utilizatorului
```

| n | alfa | Ce conteaza |
|---:|---:|---|
| 0 | 1.00 | doar profilul (cold start) |
| 10 | 0.50 | jumatate profil, jumatate Recombee |
| 30 | 0.25 | mai ales Recombee, care a invatat din interactiuni |

- **`S_recombee`:** Recombee nu intoarce scoruri, doar ordinea. Folosim pozitia normalizata
  min-max pe cei 200 de candidati (primul = 1, ultimul = 0). E aceeasi formula ca in
  evaluarea lui Matei (`eval/evaluate.py`, metoda "hybrid").
- **Boostul de noutate:** cel mult +0.05; 1 pentru cel mai nou job dintre candidati, scade
  liniar la 0 in 30 de zile. Referinta e cel mai nou candidat, nu data de azi, pentru ca
  datele sunt din 2023 (fata de azi toate ar fi "vechi").
- **Evidenta lui `n`:** `recombee/user_store.py` tine local, in `.jobmatch_users.json`
  (nu e in git), profilul si `n` pentru fiecare utilizator. Fiecare interactiune din
  aplicatie creste `n`. Pentru un utilizator care nu e inca in evidenta (ex. o persona
  sintetica), `n` se numara o data din Recombee (vizualizari + salvari + aplicari + ratinguri).
- **Stergerea profilului (GDPR):** in aplicatie, pe pagina Profil, "Sterge profilul meu".
  Sterge utilizatorul si interactiunile lui din Recombee (`DeleteUser`) si intrarea din
  evidenta locala. CV-ul nu e salvat niciodata; din profil se pastreaza doar rolul,
  competentele, tara, remote, programul si salariul minim (orice alt camp e ignorat).
- **Pentru Matei:** `get_recombee_scores(user_id, profile)` intoarce
  `{item_id: S_recombee}` pentru cei 200 de candidati (o cerere Recombee).
- In aplicatie, "Pentru tine" alege cele 10 joburi dupa scorul final, apoi le afiseaza
  ordonate dupa "Potrivire" (`S_local`, procentul vizibil).
- Pe pagina jobului, "Cum s-a calculat potrivirea" arata componentele lui `S_local`
  (competente, titlu, atribute, cu ponderi si contributii; acoperire si relevanta pentru
  competente) si, pentru joburile din "Pentru tine", calculul scorului final cu alfa.
  Bara laterala arata `n` si `alfa`.

**Verificare:**
- `python3 -m pytest` (teste noi in `tests/test_stage5.py`: alfa, formula, noutate,
  evidenta locala, stergere);
- `python3 -m recombee.demo_stage5`: alfa pentru n = 0 / 10 / 30, top-ul Anei pentru fiecare
  pe aceiasi candidati, `get_recombee_scores` si stergerea unui utilizator temporar (~15 cereri).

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
python3 -m recombee.demo_stage5                    # verificare alfa + GDPR (Etapa 5)
python3 -m recombee.recombee_client                # consumul de cereri luna aceasta
python3 -m pytest                                  # teste locale
```
