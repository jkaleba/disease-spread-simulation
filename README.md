# Symulacja Rozprzestrzeniania Się Chorób

Interaktywna symulacja globalnych ognisk zakażeń napisana w Pythonie z interfejsem graficznym opartym na tkinter. Projekt modeluje rozprzestrzenianie się chorób między 15 makroregionami świata w czasie rzeczywistym, uwzględniając zdolności służby zdrowia, sanitację, zarządzanie kryzysowe oraz ich wzajemne oddziaływanie.

Nie wymaga żadnych zewnętrznych bibliotek — działa na czystej standardowej bibliotece Pythona.

---

## Uruchomienie

```bash
pip install -e .
disease-spread
```

lub bezpośrednio:

```bash
python main.py
```

Przy pierwszym uruchomieniu aplikacja automatycznie pobiera mapę świata (Natural Earth 110m GeoJSON, ~400 KB) i zapisuje ją lokalnie w `simulation/data/world.geojson`.

---

## Funkcje

- **Model SEIRV** — każdy region ma własny przedziałowy model Podatny–Narażony–Zakaźny–Ozdrowiały–Zaszczepiony, całkowany metodą RK4; 5 profili chorób (COVID-19, wariant Delta, grypa, Ebola, odra)
- **Szczepienia (przedział V)** — mechanistyczne przejście S→V z regulowanym tempem wyszczepień, datą dostępności i skutecznością szczepionki; hamowane przez ruch antyszczepionkowy
- **Interwencje niefarmaceutyczne (NPI)** — spontaniczna zmiana zachowań oraz kwarantanny obniżają efektywne tempo transmisji β, wypłaszczając i opóźniając szczyt

- **Symulacja w czasie rzeczywistym** — świat ewoluuje tick po ticku (1 tick = 15 dni symulacyjnych); prędkość regulowana suwakiem (0.5×–5.0×)
- **15 regionów świata** — każdy z własnymi parametrami dotyczącymi służby zdrowia, sanitacji, zarządzania kryzysowego i demografii, opartymi na danych ~2020
- **Animowane łuki zakażeń** — przepływy choroby wizualizowane jako krzywe Béziera z poruszającymi się punktami; kolor wskazuje typ transmisji (wymuszony / powietrzny / kontaktowy)
- **23 typy zdarzeń** — od konfliktów zbrojnych i zapaści systemu zdrowia, przez pandemie i kataklizmy naturalne, po krachy finansowania zdrowia i ruchy antyszczepionkowe; zdarzenia wpływają na populację, służbę zdrowia i zarządzanie
- **Łańcuchy przyczynowo-skutkowe** — susza prowadzi do głodu, głód osłabia odporność i wywołuje ognisko zakażeń, ognisko może ewoluować w pandemię; kryzys przy wysokich nierównościach wywołuje rewolucję i itd.
- **Bezpośrednia śmiertelność** — pandemia, masakra, trzęsienie ziemi, konflikt zbrojny i głód faktycznie redukują populację regionu
- **Efekty wtórne** — odpływ specjalistów medycznych, pomoc medyczna, nasycenie zakażeniami, starzenie demograficzne, zaraza gospodarcza, powroty populacji
- **Porozumienia zdrowotne** — WHO, ECDC, APEC, ASEAN+ i inne umowy zwiększające skuteczność nadzoru epidemicznego na wybranych korytarzach
- **Scenariusze** (F1–F4) — od stanu współczesnego po wariant zmutowany, globalny lockdown i powszechne szczepienia
- **Interaktywny popup regionu** — suwaki do ręcznej edycji parametrów, przyciski ręcznego wyzwalania zdarzeń, wykres historii populacji
- **Eksport danych** — historia symulacji (do ~12 lat) eksportowana do CSV

---

## Struktura projektu

```
disease_spread/
├── main.py                        # punkt wejścia
├── simulation/
│   ├── config.py                  # stałe layoutu skalowane dynamicznie do ekranu
│   ├── models.py                  # dataclassy: Region, InfectionFlow
│   ├── engine.py                  # cała logika symulacji
│   ├── events.py                  # katalog 23 typów zdarzeń
│   ├── history.py                 # rejestr historyczny + eksport CSV
│   ├── treaties.py                # porozumienia zdrowotne i ich bonusy
│   ├── map_loader.py              # pobieranie i cache GeoJSON
│   └── data/
│       ├── regions.json           # definicje 15 regionów (lon/lat, parametry)
│       └── scenarios/             # pliki JSON scenariuszy F1–F4
└── ui/
    ├── app.py                     # okno tkinter, pętla zdarzeń, skróty klawiszowe
    ├── renderer.py                # rysowanie na Canvas (dwuprzebiegowe)
    └── detail_popup.py            # popup ze szczegółami i suwakami regionu
```

---

## Model symulacji

### Regiony

Świat jest podzielony na 15 makroregionów: USA, Kanada, Ameryka Łacińska, Europa Zachodnia, Europa Wschodnia, Rosja, Afryka Północna, Afryka Subsaharyjska, Bliski Wschód, Azja Centralna, Azja Południowa, Azja Płd.-Wsch., Chiny, Japonia i Korea, Oceania.

Każdy region opisany jest zestawem parametrów:

| Parametr | Zakres | Opis |
|---|---|---|
| `economy` | 0–1 | Zdolność służby zdrowia (0=zapaść … 1=doskonała) |
| `climate` | 0–1 | Sanitacja i jakość środowiska |
| `stability` | 0–1 | Skuteczność zarządzania kryzysowego |
| `border_openness` | 0–1 | Poziom izolacji (0=pełny lockdown … 1=brak restrykcji) |
| `youth_ratio` | 0–1 | Udział populacji podatnej (~poniżej 30 r.ż.) |
| `gini` | 0–1 | Nierówności społeczno-ekonomiczne |
| `carrying_capacity_m` | mln | Maksymalna pojemność demograficzna regionu |
| `population_m` | mln | Bieżąca populacja |

---

### Przepływy zakażeń

Co każdy tick silnik oblicza potencjalne rozprzestrzenianie się choroby między wszystkimi sąsiadującymi regionami.

**Podatność regionu docelowego:**

```
susceptibility = healthcare × 0.45 + sanitation × 0.20 + governance × 0.35
```

Plus bonus sieci transmisji dla istniejących korytarzy zakażeń:

```
network_bonus = min(0.06, log1p(cumulative_flow × 0.02) × 0.015)
```

**Presja zakażeniowa ze źródła:**

```
pressure = (1.15 − governance) × 0.70 + (0.95 − healthcare) × 0.45
pressure ×= (0.5 + youth_ratio × 1.0)   # młodsze populacje bardziej podatne
pressure ×= (1.0 + gini × 1.6)          # nierówności utrudniają dostęp do ochrony zdrowia
```

Dodatkowe mnożniki presji:

| Warunek | Mnożnik |
|---|---|
| Zagęszczenie (`youth_ratio > 0.55` i `healthcare < 0.55`) | ×(1 + (yr − 0.55) × 3.5) |
| Przeludnienie (`pop / capacity > 1.0`) | ×(1 + (ratio − 1) × 2.8) |
| Aktywny głód (osłabiona odporność) | ×4.0 |
| Aktywne ognisko zakażeń | ×1.5 |
| Aktywna masakra / chaos | ×6.0 |
| Zapaść systemu zdrowia | ×1.8 |

**Przepływ między parą regionów:**

```
containment = (src.border_openness + tgt.border_openness) / 2 + treaty_bonus
spread_m    = potential × share × containment
```

Aktywny ruch antyszczepionkowy lub zapaść systemu zdrowia w regionie docelowym redukuje jego efektywną izolację.

Typ transmisji (wpływa na kolor łuku i efekty wtórne):
- **wymuszony** — region w stanie konfliktu, rewolucji lub masakry, albo zarządzanie < 0.30
- **kontaktowy** — służba zdrowia źródła > 0.72 (mobilność wykształconych)
- **powietrzny** — przypadek domyślny

---

### Efekty wtórne

Po każdym ticku silnik stosuje szereg mechanik wtórnych:

| Mechanika | Opis |
|---|---|
| Odpływ specjalistów | Odpływ kadry medycznej obniża zdolności służby zdrowia źródła |
| Pomoc medyczna | Przepływ powietrzny niesie zasoby medyczne z powrotem do źródła |
| Przeludnienie | Przekroczenie pojemności → degradacja służby zdrowia i zarządzania co tick |
| Nasycenie zakażeniami | Napływ >3.5% pop./tick → stres zarządzania; >7% → erozja poziomu izolacji |
| Starzenie demograficzne | Niska `youth_ratio` → drętwienie zdolności reagowania |
| Ruch antyszczepionkowy | Aktywne zdarzenie → `border_openness` spada o 0.004/tick |
| Zapaść systemu zdrowia | Aktywne zdarzenie → `border_openness` spada o 0.008/tick |
| Hiperinflacja | Aktywne zdarzenie → Gini rośnie o 0.0025/tick |
| Erupcja wulkanu | Aktywne zdarzenie → sanitacja sąsiednich regionów spada co tick |
| Powroty populacji | Gdy źródło odzyskuje przewagę nad celem o >0.07, część sieci transmisji cofa się |
| Zaraza gospodarcza | Kryzys/Krach/Hiperinflacja/Cyberatak → sąsiednie regiony tracą część zdolności medycznych |
| Zaraza globalna (krach) | Krach finansowania zdrowia obniża zdolności medyczne wszystkich regionów |
| Zmiana klimatu | Co 50 ticków regiony tropikalne (`\|lat\| < 30°`) trwale tracą sanitację |

---

### Zdarzenia

Symulacja zawiera 23 typy zdarzeń podzielone na kategorie. Zdarzenia wpływają na parametry regionów i łączą się w łańcuchy przyczynowo-skutkowe. Część powoduje bezpośrednią śmiertelność populacji.

**Konflikty i przemoc:**

| Zdarzenie | Baz. p/tick | Efekty |
|---|---|---|
| Konflikt Zbrojny | 0.30% | Służba zdr. −0.25, Zarządzanie −0.40, śmiertelność −0.18%/tick |
| Rewolucja | 0.20% | Służba zdr. −0.10, Zarządzanie −0.50 |
| Zapaść Systemu Zdrowia | 0.20% | Służba zdr. −0.12, Zarządzanie −0.25, izolacja −0.008/tick |
| Masakra Ludności | 0.03% | Służba zdr. −0.20, Zarządzanie −0.45, śmiertelność −0.8%/tick, presja ×6 |

**Ekonomiczne i zdrowotne:**

| Zdarzenie | Baz. p/tick | Efekty |
|---|---|---|
| Kryzys Służby Zdrowia | 0.50% | Służba zdr. −0.30, Zarządzanie −0.12 |
| Krach Finansowania Zdrowia | 0.20% | Służba zdr. −0.28, Zarządzanie −0.18, globalny contagion |
| Hiperinflacja | 0.20% | Służba zdr. −0.35, Zarządzanie −0.15, Gini +0.0025/tick |
| Przełom Medyczny | 0.50% | Służba zdr. +0.22, Zarządzanie +0.05 |
| Kwarantanna Narodowa | 0.40% | Zarządzanie +0.28, Służba zdr. +0.05 |
| Ruch Antyszczepionkowy | 0.20% | Służba zdr. −0.06, Zarządzanie −0.08, izolacja −0.004/tick |
| Cyberatak na Szpitale | 0.30% | Służba zdr. −0.18, Zarządzanie −0.08, szerzy się przez sąsiadów |

**Epidemiologiczne:**

| Zdarzenie | Baz. p/tick | Efekty |
|---|---|---|
| Ognisko Zakażeń | 0.30% | Służba zdr. −0.15, Zarządzanie −0.18 |
| Pandemia | 0.008% | Służba zdr. −0.18, Zarządzanie −0.14, śmiertelność −0.08–0.45%/tick, szerzy się globalnie; odporność po przebyciu 2.5–5 lat |

**Klimatyczne i środowiskowe:**

| Zdarzenie | Baz. p/tick | Efekty |
|---|---|---|
| Katastrofa Ekologiczna | 0.40% | Sanitacja −0.35, Służba zdr. −0.12 |
| Susza | 0.40% | Sanitacja −0.18, Służba zdr. −0.08 |
| Powódź | 0.40% | Służba zdr. −0.15, Sanitacja −0.10, łańcuch → głód → ognisko |
| Pożary | 0.40% | Sanitacja −0.22, Służba zdr. −0.10 |
| Trzęsienie Ziemi | 0.20% | Służba zdr. −0.22, Zarządzanie −0.15, jednorazowa śmiertelność 1–5% populacji |
| Erupcja Wulkanu | 0.10% | Sanitacja −0.40, Służba zdr. −0.22, degr. sanitacji u sąsiadów, śmiertelność 0.3–2% |
| Skażenie Środowiska | 0.10% | Sanitacja −0.25, trwały spadek `youth_ratio` i sanitacji co tick |
| Głód i Niedobory | 0.10% | Służba zdr. −0.22, Zarządzanie −0.28, presja ×4, śmiertelność −0.14%/tick |

**Wyzwalane warunkowo (nie losują się):**

| Zdarzenie | Warunek | Efekty |
|---|---|---|
| Przeludnienie | `pop / capacity > 1.35` | Służba zdr. −0.12, Sanitacja −0.06, Zarządzanie −0.15 |
| Kryzys Demograficzny | `youth_ratio < 0.23` | Służba zdr. −0.14, Zarządzanie −0.06 |

---

### Łańcuchy warunkowe

Zdarzenia powiązane ze sobą — aktywne zdarzenie zwiększa prawdopodobieństwo kolejnego:

| Aktywne zdarzenie | Wzmacnia | Bonus |
|---|---|---|
| Susza | → Głód i Niedobory | +4.0 pp |
| Susza | → Pożary | +5.0 pp |
| Przeludnienie | → Głód i Niedobory | +2.2 pp |
| Głód i Niedobory | → Ognisko Zakażeń | +2.2 pp |
| Powódź | → Głód i Niedobory | +3.0 pp |
| Powódź | → Ognisko Zakażeń | +2.0 pp |
| Erupcja Wulkanu | → Głód i Niedobory | +2.0 pp |
| Konflikt Zbrojny | → Ognisko Zakażeń | +2.8 pp |
| Ognisko Zakażeń | → Pandemia | +1.8 pp |
| Sąsiad ma pandemię | → Pandemia | do +20 pp (maleje z wiekiem ogniska) |
| Rewolucja | → Zapaść Systemu Zdrowia | +2.5 pp |
| Zapaść Systemu Zdrowia | → Masakra Ludności | +2.5 pp |
| Kryzys + gini > 0.45 | → Rewolucja | +1.6 pp |
| Głód i Niedobory | → Rewolucja | +2.2 pp |
| Hiperinflacja | → Rewolucja | +3.0 pp |
| Kryzys + niska służba zdr. | → Hiperinflacja | +4.0 pp |
| Napływ >3% + kryzys | → Ruch Antyszczepionkowy | +1.2 pp |
| Katastrofa + susza | → Skażenie Środowiska | +2.0 pp |
| Przełom Medyczny | → Kwarantanna Narodowa | +0.6 pp |

---

### Porozumienia zdrowotne

Bilateralne i multilateralne umowy dodają bonus do skuteczności nadzoru epidemicznego na konkretnych korytarzach:

| Porozumienie | Korytarz | Bonus |
|---|---|---|
| USMCA – Kooperacja Zdrowotna | USA ↔ Kanada | +0.30 |
| Ameryki – Wymiana Szczepionek | USA ↔ Ameryka Łacińska | +0.22 |
| WHO / Partnerstwo Atlantyckie | USA / Kanada ↔ Europa Zachodnia | +0.20–0.22 |
| APEC – Sieć Zdrowia | Japonia i Korea / Azja Płd.-Wsch. ↔ Oceania | +0.20–0.24 |
| ASEAN+ – Centrum Chorób | Chiny / Japonia i Korea ↔ Azja Płd.-Wsch. / Azja Płd. | +0.10–0.18 |
| ECDC – Europejskie Centrum Chorób | Europa Wschodnia ↔ Europa Zachodnia | +0.20 |
| Śródziemnomorski Pakt Zdrowotny | Europa Zachodnia ↔ Afryka Pn. / Bliski Wschód | +0.06–0.12 |
| WNP – Koordynacja Epidemiczna | Rosja ↔ Azja Centralna / Europa Wschodnia | +0.12–0.18 |

---

### Scenariusze

Wczytywane klawiszami F1–F4. Każdy scenariusz to plik JSON z nadpisaniami parametrów regionów — reset do stanu bazowego z nowymi wartościami startowymi.

| Klawisz | Scenariusz | Opis |
|---|---|---|
| F1 | Współczesna Pandemia | Punkt startowy ~2020; pełna mechanika SEIRV + NPI, bez kampanii szczepień (odniesienie) |
| F2 | Wariant Zmutowany | Realny bardziej zakaźny wariant (profil Delta, R0=5,1) — faktycznie podmienia patogen |
| F3 | Globalny Lockdown | Niskie otwarcie granic — ogranicza ruch międzyregionalny, ale nie transmisję wewnątrz regionu |
| F4 | Powszechne Szczepienia | Agresywna kampania S→V od dnia 0 — attack rate spada do ~9% |
| – | Bez Interwencji (05) | Wyłączona zmiana zachowań i brak szczepień — nieskrępowana krzywa (tylko headless) |
| – | Szczepienia kontra Delta (06) | Delta + szczepienia — test progu odporności zbiorowej (tylko headless) |

---

## Interfejs użytkownika

### Mapa i panel boczny

- **Lewy przycisk myszy** na regionie — otwiera popup ze szczegółami, suwakami parametrów i przyciskami wyzwalania zdarzeń
- **Prawy przycisk myszy** — menu kontekstowe (szczegóły, wyzwól zdarzenie, eksport CSV)
- **Najechanie kursorem** — tooltip z pełnymi parametrami regionu
- Grubość łuków = wolumen zakażeń; kolor = typ transmisji (czerwony: wymuszony/kryzys, złoty: kontaktowy, niebieski: powietrzny)
- Panel boczny wyświetla paski parametrów dla każdego regionu, aktywne zdarzenia oraz globalne wykresy populacji i wolumenu zakażeń w czasie

### Skróty klawiszowe

| Klawisz | Akcja |
|---|---|
| `Space` / `P` | Pauza / wznowienie |
| `.` | Jeden krok symulacji (działa też podczas pauzy) |
| `+` / `-` | Zmiana prędkości (0.5×–5.0×) |
| `H` | Przełącz heatmapę populacji |
| `F1`–`F4` | Wczytaj scenariusz |
| `F11` | Pełny ekran |
| `Ctrl+S` | Eksport historii do CSV |

---

## Wymagania

- Python 3.10+
- Wyłącznie standardowa biblioteka (tkinter, json, math, collections, csv, urllib)
- Połączenie z internetem tylko przy pierwszym uruchomieniu (pobranie mapy)
---

## Headless Experiments

Runner raportuje dla każdego scenariusza metryki epidemiologiczne: szczyt zakaźny (`peak_infectious_m`), tick szczytu, `attack_rate_pct`, `vaccinated_pct`, minimalne `R_eff` oraz tick opanowania epidemii (`controlled_at_tick`).

Uruchomienie wszystkich scenariuszy bez GUI:

```bash
disease-spread-headless --scenario all --steps 24
```

Pojedynczy scenariusz z JSON-em na stdout i zapisem CSV:

```bash
disease-spread-headless --scenario "Globalny Lockdown" --steps 40 --format json --output summary.csv
```
