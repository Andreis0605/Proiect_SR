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
tests/
  test_reql.py       # teste locale pentru filtru (fara Recombee)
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
python3 -m recombee.recombee_client                # consumul de cereri luna aceasta
python3 -m pytest                                  # teste locale
```
