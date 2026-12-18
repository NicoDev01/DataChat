<div align="center">

# DataChat

**Frag deine Tabellen auf Deutsch. DataChat rechnet die Antwort mit SQL und Python nach und zeigt sie als Diagramm.**

Excel, CSV oder Datenbank hochladen, eine Frage stellen und eine Antwort bekommen, deren Zahlen aus echten Abfragen stammen.
Läuft lokal auf dem eigenen Rechner. Die KI bekommt Spaltenprofile, kleine Stammdatentabellen und Abfrageergebnisse, aber keine ganzen großen Tabellen. Mit Ollama bleibt alles offline.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?logo=duckdb&logoColor=black)
![React](https://img.shields.io/badge/React_18-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![ECharts](https://img.shields.io/badge/Apache_ECharts-AA344D?logo=apacheecharts&logoColor=white)
[![Tests](https://github.com/NicoDev01/DataChat/actions/workflows/tests.yml/badge.svg)](https://github.com/NicoDev01/DataChat/actions/workflows/tests.yml)
[![Lizenz: MIT](https://img.shields.io/badge/Lizenz-MIT-blue)](LICENSE)

<img src="docs/screenshots/answer.png" alt="DataChat beantwortet eine Frage zu Umsatz je Produktkategorie und Region mit einem gestapelten Balkendiagramm" width="100%">

</div>

## Worum es geht

Viele kleine Firmen haben ihre Zahlen in Excel-Listen und Datenbankexporten, aber niemanden, der SQL schreibt. Ein normaler Chatbot hilft dort wenig: Er rät Zahlen, verwechselt Spalten und rechnet Prozente im Kopf.

DataChat lässt die KI deshalb nicht antworten, sondern arbeiten. Sie schreibt SQL-Abfragen und Python-Auswertungen, führt sie in einer abgeschotteten Umgebung aus und darf in der Antwort nur Zahlen nennen, die in einem Ergebnis stehen. Eine Prüfung vergleicht jede genannte Zahl mit den berechneten Ergebnissen. Fehlt der Beleg, rechnet die KI nach, bevor die Antwort erscheint.

## Funktionen

| | |
|---|---|
| **Import aus fast jeder Quelle** | CSV, TSV, Excel (XLSX, XLSM, XLS, ODS), Parquet, JSON, XML, SQLite, DuckDB, SQL-Dumps und ZIP. Dazu Einfügen aus der Zwischenablage, Google Sheets und Web-Links (mit SSRF-Schutz) sowie schreibgeschützte Snapshots aus PostgreSQL und MySQL. |
| **Deutsche Zahlen und Daten** | `1.234,56 €`, `31.12.2025` und Titelzeilen über der Kopfzeile werden erkannt. Führende Nullen und gemischte Einheiten bleiben erhalten. |
| **Datenqualität beim Import** | Punktzahl von 0 bis 100 mit Hinweisen zu Lücken, Dubletten, Ausreißern je Einheit, verwaisten Schlüsseln, abgeschnittenen Excel-Exporten (65.535 Zeilen) und Widersprüchen, etwa wenn ein genannter Jahresumsatz nicht zur Summe der Aufträge passt. |
| **Antworten mit Beleg** | Erst ein Satz mit der direkten Antwort, darunter die ausführliche Fassung, Diagramme als Tabs und der vollständige Rechenweg mit SQL, Python, Dauer, Tokens und Kosten. |
| **Statistik** | Gruppenvergleiche mit Welch-Test, Rangtest und Effektstärke, Trend und Saisonalität, Prognosen, Zerlegung von Veränderungen nach Segmenten. |
| **Diagramme** | Automatische Wahl zwischen Kennzahl, Balken, gestapelt, Linie, Fläche, Kombi mit zwei Achsen, Kreis, Streuung und Heatmap. Einheiten werden erkannt, Export als PNG. |
| **Ohne KI nutzbar** | Datenübersicht je Spalte und Vergleiche wie „Umsatz je Region“ rechnen direkt in DuckDB. |
| **Berichte** | Antworten anheften und als HTML oder PDF exportieren, Ergebnisse als CSV oder JSON. |
| **Freie Modellwahl** | OpenRouter und andere OpenAI-kompatible APIs, Google Gemini oder vollständig lokal über Ollama. Ein schnelles und ein gründliches Modell, dazu ein Ausweichmodell bei Ausfällen. |

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/overview.png" alt="Datenübersicht mit Datenqualität, Auffälligkeiten und vorgeschlagenen Fragen"></td>
    <td width="50%"><img src="docs/screenshots/answer-dark.png" alt="Monatsumsatz als Kombi-Diagramm im dunklen Farbschema"></td>
  </tr>
  <tr>
    <td align="center"><sub>Datenübersicht nach dem Import: Qualität, Auffälligkeiten, passende Fragen</sub></td>
    <td align="center"><sub>Zeitreihe mit zwei Achsen im dunklen Farbschema</sub></td>
  </tr>
</table>

## So entsteht eine Antwort

```mermaid
flowchart TD
    A[Datei, Link oder Datenbank] --> B[Import und Normalisierung]
    B --> C[(DuckDB pro Sitzung)]
    B --> D[Profil und Datenqualität]
    D --> E{KI-Agent}
    Q[Frage auf Deutsch] --> E
    E -- run_sql --> F[SQL-Wächter<br/>nur Lesen, Zeitlimit]
    E -- run_python --> G[Python-Sandbox<br/>pandas, scipy, statsmodels]
    E -- compare_groups --> H[Statistik-Werkzeuge]
    F --> C
    G --> C
    F & G & H --> E
    E --> I[Belegprüfung<br/>jede Zahl im Ergebnis?]
    I -- nein --> E
    I -- ja --> J[Antwort, Diagramme, Rechenweg]
```

1. **Import:** Jede Datei wird verlustfrei in eine eigene DuckDB-Datenbank geladen. Dabei entstehen ein Spaltenprofil mit exakten Werteanzahlen, Wertebereichen und Beispielen, geprüfte Tabellenbeziehungen und die Datenqualitätsbewertung.
2. **Planung:** Die KI bekommt Profil, Beziehungen und Qualitätshinweise, kleine Stammdatentabellen vollständig. Rohdaten großer Tabellen sieht sie nicht.
3. **Rechnen:** Die KI ruft Werkzeuge auf. SQL läuft schreibgeschützt mit Zeitlimit, Python in einem eigenen Prozess ohne Datei-, Netzwerk- und Prozesszugriff.
4. **Prüfen:** Jeder Betrag und jeder Prozentsatz in der Antwort muss in einem Ergebnis stehen oder sich daraus ableiten lassen. Sonst rechnet die KI nach und überarbeitet nur die betroffenen Sätze.

## Sicherheit

- **SQL in zwei Schichten:** `sqlglot` lässt nur lesende Abfragen zu. DuckDB läuft zusätzlich mit `read_only=True` und `enable_external_access = false`, lange Abfragen werden nach einem Zeitlimit abgebrochen.
- **Python-Sandbox:** eigener Prozess ohne API-Schlüssel, Prüfung des Codes vor dem Start, erlaubte Module als Liste und ein Audit-Hook, der Datei-, Netzwerk- und Prozesszugriffe zur Laufzeit blockiert.
- **Import aus dem Netz:** Links und jede Weiterleitung werden vor dem Abruf gegen interne und private Adressen geprüft.
- **Schlüssel:** API-Schlüssel stehen nur in `.env` oder den lokalen Einstellungen und werden von der API maskiert ausgegeben.
- **Betrieb:** gedacht für den eigenen Rechner. Für einen Server gibt es Basic Auth (`DATACHAT_USER`, `DATACHAT_PASSWORD`) und eine Compose-Vorlage mit getrennten, abgeschotteten Arbeitsbereichen ([compose.workspaces.yaml](compose.workspaces.yaml)). Weitere Hinweise stehen in [ANALYSE.md](ANALYSE.md).

## Qualität messen

Neben den automatisierten Tests gibt es einen Prüfsatz mit bekannter Wahrheit ([backend/eval_real.py](backend/eval_real.py)). Er enthält 83 Fragen zu drei Datensätzen: kleinen synthetischen Filialdaten im Code, einer Firmendatenbank (WeserTech) und einem AdventureWorks-Export. Die richtigen Werte rechnet er per eigener SQL-Abfrage aus. Dann stellt er die Fragen an ein oder mehrere Modelle und prüft die Antworttexte.

Die Fragen decken Summen, Filter, Quoten, JOINs, Lagemaße, Zeiträume, Ranglisten, Statistik, Datenqualität, Fachregeln, Folgefragen, falsche Annahmen, mehrdeutige und unbeantwortbare Fragen ab. Ein Teil der Prüfungen sind Fallen: Die Antwort fällt durch, wenn sie eine durch einen JOIN vervielfachte Summe oder einen ungewichteten Durchschnitt von Einzelquoten als Ergebnis nennt, einen Betrag erfindet, obwohl die Daten fehlen, oder einen Jahresvergleich mit unvollständigem letztem Monat ohne Einschränkung an den Anfang stellt.

Mit `--baseline` beantwortet zusätzlich ein allgemeiner Agent dieselben Fragen ([backend/eval_baseline.py](backend/eval_baseline.py)): gleiches Modell, nur ein SQL-Werkzeug, Schema mit Zeilenzahlen, allgemeiner Prompt mit denselben Fachregeln. So lässt sich messen, was DataChat gegenüber einem Modell mit Datenbankzugriff bringt.

Läufe vom 17. Dezember 2026 im Modus „Schnell“ über OpenRouter, jede Frage dreimal gestellt. Ein Fall zählt nur als bestanden, wenn alle drei Antworten bestehen. DataChat mit den Regeln aus Roadmap-Punkt 2.4, der allgemeine Agent unverändert:

| Modell | DataChat: Fälle | Allgemeiner Agent: Fälle | DataChat: Einzelantworten | Allgemeiner Agent: Einzelantworten | Kosten DataChat / Agent |
|---|---|---|---|---|---|
| GPT-6 Luna Pro | 58 von 64 | 53 von 64 | 182 von 192 | 166 von 192 | 0,37 $ / 0,20 $ |
| DeepSeek V4.1 Flash 1214 | 61 von 64 | 57 von 64 | 188 von 192 | 178 von 192 | 0,35 $ / 0,12 $ |
| Qwen 4 35B A3B | 52 von 64 | 53 von 64 | 179 von 192 | 171 von 192 | 0,22 $ / 0,08 $ |

Über alle drei Modelle besteht DataChat 549 von 576 Einzelantworten (95 %), der allgemeine Agent 515 (89 %). DataChat kostet dafür etwa das 2,5-Fache und braucht etwa doppelt so lange. Deutlich besser ist DataChat bei Datenqualität (abgeschnittener Export, Widerspruch zwischen Profil- und Auftragsumsatz), beim Jahresvergleich mit unvollständigem Dezember, beim Signifikanztest und bei mehrdeutigen Fragen. Schwächer bleibt es bei der Frage mit falscher Annahme zur Rückweisungsquote 2014: Es widerspricht inzwischen meist richtig, rechnet die Quote aber über andere Monate als die Referenz.

Vor den Regeln aus 2.4 lag DataChat bei 531 von 576 (92 %). Die Regeln sind an Fehlern dieses Prüfsatzes entstanden. Ein Teil des Gewinns kann deshalb auf genau diese Fragen zugeschnitten sein. Deshalb gibt es zusätzlich 14 zurückgehaltene Fragen (H01 bis H14), die beim Schreiben der Regeln nicht bekannt waren und aus deren Fehlern keine Regeln entstehen. Bei den ersten zwölf bestand DataChat mit DeepSeek V4.1 Flash 1214 34 von 36 Antworten, der allgemeine Agent 32 von 36.

```powershell
cd backend
# Soll-Werte und Fallen gegen die Daten prüfen, ohne Modellaufruf
../.venv/Scripts/python.exe eval_real.py --offline --wesertech <Excel-Datei> --adventureworks <ZIP-Datei>
# Fragen an zwei Modelle und den allgemeinen Agenten stellen, je dreimal (kostet Geld)
../.venv/Scripts/python.exe eval_real.py --models openai/gpt-6-luna-pro,qwen/qwen4-35b-a3b --baseline --repeat 3 --wesertech <Excel-Datei> --adventureworks <ZIP-Datei>
# gespeicherte Antworten nach einer Änderung der Prüfungen neu bewerten, ohne Modellaufruf
../.venv/Scripts/python.exe eval_real.py --rescore eval_ergebnis.jsonl --wesertech <Excel-Datei> --adventureworks <ZIP-Datei>
```

## Schnellstart

**Mit Docker** (ohne weitere Installation):

```bash
docker run -p 127.0.0.1:8080:8080 -v datachat-data:/app/data ghcr.io/nicodev01/datachat
```

Dann http://127.0.0.1:8080 öffnen. Das Image wird bei jedem Push auf `main` neu gebaut (amd64 und arm64). Für Ollama auf demselben Rechner als Adresse `http://host.docker.internal:11434/v1` eintragen.

**Ohne Docker:** Voraussetzungen sind [uv](https://docs.astral.sh/uv/) und Node.js 22. Python 3.12 holt uv bei Bedarf selbst. Das Skript richtet beim ersten Start alles ein, baut die Oberfläche und öffnet den Browser.

```powershell
git clone https://github.com/NicoDev01/DataChat.git
cd DataChat
powershell -ExecutionPolicy Bypass -File start.ps1
```

Unter macOS und Linux statt der letzten Zeile `./start.sh`.

Nach dem Start auf **Mit Beispieldaten starten** klicken und den KI-Anbieter über das Zahnrad oben rechts eintragen. Mit DeepSeek V4.1 Flash 1214 über OpenRouter kosteten Fragen im Prüfsatz meist unter 0,01 $, offene Fragen etwa 0,01 bis 0,02 $.

<details>
<summary>Manuell einrichten</summary>

```powershell
# 1. Python-Umgebung
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -r backend/requirements.txt

# 2. Oberfläche bauen
npm --prefix frontend ci
npm --prefix frontend run build

# 3. Starten (liefert auch die Oberfläche aus)
cd backend
../.venv/Scripts/uvicorn.exe main:app --port 8090
```

Dann http://127.0.0.1:8090 öffnen. Die Einstellungen lassen sich statt im Browser auch in `backend/.env` nach [backend/.env.example](backend/.env.example) eintragen. Das Docker-Image selbst bauen: `docker build -t datachat .`

</details>

**Entwicklung:**

```bash
cd frontend && npm run dev          # http://localhost:5173, leitet /api an Port 8090 weiter
PYTHONPATH=backend .venv/Scripts/pytest.exe -q backend/tests   # Backend-Tests
```

## KI-Anbieter

| Anbieter | Wofür | Einstellung |
|---|---|---|
| OpenRouter oder OpenAI-kompatibel | Freie Wahl, etwa DeepSeek für schnelle und Claude Sonnet für gründliche Analysen | `LLM_PROVIDER=openai_compatible`, `OPENAI_BASE_URL`, `OPENAI_API_KEY` |
| Google Gemini | Gemini Interactions API | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` |
| Ollama | Vollständig offline, kein Schlüssel nötig | `LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL` |

Alle Werte lassen sich auch im Browser ändern. Sie werden in `backend/data/settings.json` gespeichert, das nicht im Repository landet.

## Grenzen

- DataChat ist ein Hobbyprojekt. Antworten können falsch sein. Die Belegprüfung zeigt eine Warnung, wenn eine genannte Zahl in keinem Rechenergebnis steht, erkennt aber nicht jeden Fehler, etwa eine falsch gewählte Vergleichsbasis.
- Offene Fragen wie „Welche Entscheidungen lassen sich ableiten?“ gelingen seltener als konkrete Fragen nach Summen, Quoten oder Vergleichen. Der Prüfsatz misst sie bisher nur grob.
- Oberfläche, Prompts und Antworten sind auf Deutsch.
- Gedacht für einen Nutzer auf dem eigenen Rechner, nicht als Server für viele Nutzer.
- Gedacht für Excel-Listen und Datenbankexporte ohne eigenes Datenteam. Wer ein Data Warehouse mit dbt und einer gepflegten semantischen Schicht hat, ist mit Werkzeugen wie [WrenAI](https://github.com/Canner/WrenAI) besser bedient.

## Feedback und Mitmachen

Fehler und Ideen bitte als [Issue](https://github.com/NicoDev01/DataChat/issues/new/choose) melden. Am meisten hilft eine falsche Antwort mit Frage, erwartetem Wert und Modell. Wenn du DataChat in einer Firma oder für ein eigenes Projekt nutzt, freue ich mich über eine kurze Nachricht als Issue mit dem Typ „Erfahrungsbericht“.

## Lizenz

[MIT](LICENSE). Du darfst DataChat frei nutzen, ändern und weitergeben, auch kommerziell, solange der Lizenzhinweis erhalten bleibt.

## Projektstruktur

```
backend/
  main.py                  FastAPI-App, liefert auch das gebaute Frontend aus
  routes/                  sessions.py (Import, Sitzungen), query.py (Fragen, SQL, Export)
  services/
    ingest.py              Import, Normalisierung, Profil, Datenqualität, Demodaten
    agent.py               Werkzeugschleife für alle Anbieter, Belegprüfung, Messwerte
    sql_guard.py           SQL-Prüfung und schreibgeschützte Ausführung
    python_sandbox.py      Python in eigenem Prozess (mit python_worker.py, sandbox_policy.py)
    stat_tools.py          Gruppenvergleiche und Tests
    insights.py            Kennzahlen zu Ergebnissen, Belegprüfung der Antwort
    chart.py               Wahl von Diagrammtyp und Einheit
  tests/                   Pytest-Suite
  eval_real.py             Prüfsatz mit echten Daten
frontend/src/
  App.tsx                  Sitzungen, Streaming, Chat
  components/              AnswerCard, ChartView, Overview, Sidebar, UploadZone, ReportModal und weitere
```

## Technik

**Backend:** FastAPI, DuckDB, sqlglot, pandas, NumPy, SciPy, statsmodels, scikit-learn, httpx
**Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Apache ECharts (tree-shaken), Motion, Lucide
**KI:** OpenAI-kompatible Chat-API mit Streaming und Prompt-Caching, Google GenAI SDK, Ollama

---

<div align="center">
<sub>Entwickelt von <a href="https://github.com/NicoDev01">NicoDev01</a></sub>
</div>
