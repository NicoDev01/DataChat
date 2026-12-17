# DataChat Roadmap

Stand: 17. Dezember 2026. Grundlage sind zwei unabhängige Prüfungen des Projekts, ein Abgleich mit Forschung und Open-Source-Projekten sowie der erste Lauf des Prüfsatzes mit 51 Fragen.

## Ziel

DataChat beantwortet Fachfragen zu Firmendaten so zuverlässig wie ein guter Datenanalyst. Zielgruppe sind kleine und mittlere Firmen, die ihre Zahlen in Excel-Listen, CSV-Exporten und eigenen Datenbanken haben, aber kein Datenteam.

DataChat soll messbar bessere Ergebnisse liefern als ein allgemeiner Agent mit SQL-Zugriff (Claude Code, ChatGPT mit Datei-Upload). Das Modell selbst ist dabei nicht der Unterschied. Den Unterschied machen die Teile, die ein allgemeiner Agent nicht hat:

1. Verbindliche Kennzahlen-Definitionen, die der Nutzer einmal bestätigt und die überall gelten.
2. Prüfregeln im Code (vervielfachte Summen nach JOINs, ungewichtete Quoten, unvollständige Zeiträume, abgeschnittene Exporte, Widersprüche zwischen Tabellen).
3. Ein Gedächtnis je Datenquelle mit geprüften Fragen, SQL-Abfragen und Formatentscheidungen.
4. Saubere Übernahme deutscher Excel- und CSV-Daten mit Datenqualitätsbericht.
5. Nachvollziehbarer Rechenweg zu jeder Zahl, lokal betreibbar und mit günstigen Modellen.

Jeder Schritt unten wird mit dem Prüfsatz gemessen ([backend/eval_real.py](backend/eval_real.py)): vorher laufen lassen, ändern, nachher laufen lassen, Ergebnis hier eintragen.

## Ausgangslage

| Bereich | Stand | Beleg |
|---|---|---|
| Architektur | Ein Agent mit Werkzeugen (SQL, Python, Statistik), bis zu 8 Schritte, Selbstkorrektur und Belegprüfung. So arbeiten auch aktuelle Analyse-Agenten. | [agent.py](backend/services/agent.py) |
| Antwortqualität | 49 bzw. 50 von 51 Fällen mit DeepSeek V4.1 Flash und Claude Haiku 5.5, je etwa 0,10 $ pro Lauf. Der Prüfsatz ist damit zu leicht, um Verbesserungen zu zeigen. | README, Lauf vom 17.12.2026 |
| Belegprüfung | Prüft nur Beträge und Prozentwerte, nicht Anzahlen ohne Einheit und nicht, ob Filter und Definition zur Frage passen. Fordert höchstens einmal eine Nachrechnung an. | [insights.py:210](backend/services/insights.py:210), [agent.py:996](backend/services/agent.py:996) |
| Fachregeln | Nur Freitext im Prompt. Der Vergleich ohne KI („Werte vergleichen“) ignoriert sie. | [agent.py:188](backend/services/agent.py:188), [query.py:339](backend/routes/query.py:339) |
| Große Daten | CSV und SQLite werden komplett über pandas geladen. Upload max. 100 MB, Datenbank-Snapshot max. 30 Tabellen und 500.000 Zeilen je Tabelle. Statistik über Python bricht ab 50.000 Zeilen ab. | [ingest.py:340](backend/services/ingest.py:340), [ingest.py:611](backend/services/ingest.py:611), [ingest.py:1886](backend/services/ingest.py:1886), [python_worker.py:114](backend/services/python_worker.py:114) |
| Wissen | Pro Sitzung. Angeheftete Antworten fließen nicht zurück, nichts gilt über Sitzungen hinweg. | [storage.py:198](backend/services/storage.py:198) |
| Sicherheit | Für den eigenen Rechner ausgelegt. SQLite-Import akzeptiert jeden lokalen Pfad, Postgres- und MySQL-Verbindungen werden nicht gegen interne Adressen geprüft. Keine Benutzertrennung. | [ingest.py:1852](backend/services/ingest.py:1852), [ANALYSE.md](ANALYSE.md) |
| Repository | Keine LICENSE-Datei. | |

Bewusst nicht übernommen: Den Gemini-Pfad auf das OpenAI-Format zusammenzulegen würde Code sparen. Die Gemini Interactions API hält den Verlauf aber auf dem Server und unterstützt `thinking_level`. Beides ginge verloren.

## Phase 0: Messbasis, die Unterschiede zeigt

Ohne schwerere Fragen und einen Vergleich mit einem allgemeinen Agenten lässt sich weder eine Verbesserung noch der Vorsprung gegenüber Claude Code belegen. Deshalb kommt diese Phase zuerst.

- [x] **0.1 Prüfsatz auf 51 Fälle ausbauen.** Drei Datensätze, Fallen, unbeantwortbare Fragen, mehrere Modelle, `--offline` und `--rescore`.
- [ ] **0.2 Vergleichsgruppe „allgemeiner Agent“.** Gleiches Modell, nur `run_sql`, kurzer allgemeiner Prompt, keine Prüfregeln, keine Belegprüfung. Fertig, wenn `eval_real.py --baseline` beide Varianten nebeneinander ausgibt.
- [ ] **0.3 Schwerere Fälle ergänzen**, bis die günstigen Modelle unter 80 % liegen:
  - Folgefragen über zwei bis drei Runden („und nur A-Kunden?“, „und im Vorjahr?“)
  - Fachdefinitionen, die vom Spaltennamen abweichen (Umsatz ohne Stornos, netto statt brutto, nur abgeschlossene Aufträge)
  - Fragen mit falscher Annahme („Warum ist der Umsatz 2026 gestiegen?“, obwohl er gefallen ist)
  - mehrdeutige Fragen, bei denen Nachfragen die richtige Antwort ist
  - ein Datensatz mit vielen Tabellen (mindestens 40), damit die Tabellenauswahl gefordert ist
  - offene Strategiefragen mit Bewertungsraster
- [ ] **0.4 Bewertung offener Fragen.** Ein stärkeres Modell bewertet anhand eines festen Rasters (Kernbefunde genannt, Zahlen belegt, Unsicherheit benannt, Empfehlung von Befund getrennt). Getrennt von den harten Prüfungen ausweisen, weil die Bewertung durch ein Modell weniger verlässlich ist.
- [ ] **0.5 Streuung messen.** Jeden Fall dreimal stellen und ausweisen, wie oft er besteht. Ein einzelner Lauf sagt bei 51 Fällen wenig.
- [ ] **0.6 Öffentlicher Beispieldatensatz.** WeserTech gehört dir und bleibt privat. Für ein öffentliches Repo braucht es einen synthetischen deutschen Firmendatensatz mit denselben Fallen, damit andere den Prüfsatz nachrechnen können.

## Phase 1: Richtige Definitionen

Der häufigste Fehler in der Praxis ist ausführbares SQL mit der falschen Definition. Herstellerstudien messen mit einer Kennzahlenschicht 17 bis 31 Prozentpunkte mehr Treffer. Das sind Anbieterzahlen. Sequeda et al. ([arXiv:2311.07509](https://arxiv.org/abs/2311.07509)) kommen unabhängig auf 16 % statt 54 % mit Ontologie.

- [ ] **1.1 Kennzahlen-Definitionen je Datenquelle.** Für jede Kennzahl werden Name, SQL-Ausdruck, Tabelle, Zählebene, Standardfilter und Einheit gespeichert. Nach dem Import schlägt die KI Kennzahlen vor, der Nutzer bestätigt oder korrigiert sie. Der Agent muss bestätigte Kennzahlen verwenden, „Werte vergleichen“ ebenfalls. Vorher prüfen, ob [boring-semantic-layer](https://github.com/boringdata/boring-semantic-layer) (MIT, aktiv, baut auf Ibis auf) als Baustein passt oder die Abhängigkeit schwerer wäre als eine eigene JSON-Datei. Fertig, wenn die Definitionsfälle aus 0.3 deutlich besser abschneiden.
- [ ] **1.2 Verwendete Definition sichtbar machen.** Die Zeile „Basis“ nennt die verwendete Kennzahl mit Filter. Ist eine Frage mehrdeutig und gibt es keine bestätigte Kennzahl, fragt DataChat nach oder nennt die Annahme in der ersten Zeile.
- [ ] **1.3 Belegprüfung erweitern.** Auch Anzahlen und Zahlen ohne Einheit prüfen. Bis zu zwei Nachrechnungsrunden. Prüfen, ob die Antwort mit einer verzerrten Zahl beginnt, obwohl ein Prüfhinweis vorliegt (im ersten Lauf bei beiden Modellen: −17,4 % statt des vergleichbaren Zeitraums).
- [ ] **1.4 Annahmen in der Frage prüfen.** Behauptet die Frage etwas, das die Daten widerlegen, sagt die erste Zeile das.

## Phase 2: Analysen wie ein Analyst

Benchmarks zu Analyse-Agenten (InsightBench, DA-Code, Data Interpreter, DABstep) zeigen übereinstimmend: Offene Fragen gelingen besser, wenn erst ein Plan mit Hypothesen entsteht und die Teilergebnisse gegengeprüft werden. Im DABstep-Paper ([arXiv:2506.23719](https://arxiv.org/abs/2506.23719)) schafft das beste Modell ohne solche Steuerung 14,55 % der schweren Aufgaben.

- [ ] **2.1 Analyseplan bei offenen Fragen.** Erst Hypothesen und Prüfpunkte (Treiber, Segmente, Zeitraum, Gegenbeispiele, Datenwidersprüche), im UI sichtbar, dann abarbeiten, dann verdichten. Im Modus „Gründlich“ mehr als 8 Schritte erlauben. Fertig, wenn die Rasterbewertung aus 0.4 steigt.
- [ ] **2.2 Statistik aus SQL-Aggregaten.** Welch-Test, Varianzanalyse und Anteilsvergleiche lassen sich aus Anzahl, Mittelwert und Varianz je Gruppe rechnen. Damit gibt es keine Grenze bei 50.000 Zeilen mehr. Der Rangtest braucht Einzelwerte und bleibt auf eine Stichprobe beschränkt, das wird in der Antwort gekennzeichnet.
- [ ] **2.3 Gedächtnis je Datenquelle.** Beim Anheften werden Frage, SQL und Ergebnis als geprüftes Beispiel gespeichert. Ähnliche spätere Fragen bekommen diese Beispiele mit. Kennzahlen, Formatentscheidungen und Beispiele hängen an der Datenquelle, nicht an der Sitzung.
- [ ] **2.4 Wiederkehrende Fehler in Prüfregeln überführen.** Jeder Fehlschlag im Prüfsatz wird zuerst daraufhin geprüft, ob er sich als Regel in [sql_hints.py](backend/services/sql_hints.py) fassen lässt, bevor der Prompt wächst.

## Phase 3: Große Datenmengen

Erst messen, dann umbauen. Wie groß der Engpass beim Profiling ist, ist noch nicht gemessen.

- [ ] **3.1 Messung mit großen Dateien.** Synthetische CSV- und Parquet-Dateien mit 1, 5 und 20 Mio. Zeilen. Gemessen werden Zeit und Speicher für Import, Profiling und drei typische Fragen. Ergebnis als Tabelle hier eintragen.
- [ ] **3.2 Große Dateien direkt in DuckDB laden.** CSV und Parquet über DuckDB streamen und die deutsche Zahlen- und Datumserkennung auf einer Stichprobe festlegen. Der bisherige pandas-Weg bleibt für kleine und unsaubere Dateien.
- [ ] **3.3 Profiling für große Tabellen.** Ab einer Schwelle mit Stichproben und geschätzten Werteanzahlen arbeiten und das im Profil kennzeichnen.
- [ ] **3.4 Datenbanken live anbinden.** Postgres und MySQL schreibgeschützt anbinden, ohne Kopie, mit Zeitlimit und Zeilengrenze je Abfrage. Snapshot bleibt als Option. Danach die Grenzen von 500.000 Zeilen und 30 Tabellen aufheben.
- [ ] **3.5 Tabellenauswahl bei vielen Tabellen.** Ab etwa 30 Tabellen bekommt das Modell nicht mehr das ganze Schema. Es bekommt die zur Frage passenden Tabellen samt Beziehungen. Gemessen mit dem Datensatz aus 0.3.

## Phase 4: Betrieb für mehrere Personen

Erst nötig, wenn DataChat auf einem geteilten Server läuft. Lokal genügt der heutige Stand.

- [ ] **4.1 Benutzer und Arbeitsbereiche trennen.** Sitzungen, Datenquellen und Einstellungen je Benutzer. Ein Abnahmetest weist nach, dass zwei Benutzer sich gegenseitig nichts lesen oder ändern können.
- [ ] **4.2 Datenbankverbindungen absichern.** Hosts gegen interne und private Adressen prüfen wie beim Webimport. SQLite-Pfade auf ein freigegebenes Verzeichnis beschränken.
- [ ] **4.3 Python-Sandbox und Datenbankzugriffe auf Betriebssystemebene isolieren** (eigener Container oder Benutzer ohne Netz).

## Phase 5: Veröffentlichung

- [ ] **5.1 Lizenz wählen** und LICENSE anlegen. Abhängigkeiten auf verträgliche Lizenzen prüfen.
- [ ] **5.2 README auf die Zielgruppe ausrichten.** Für wen DataChat gedacht ist und für wen nicht (Firmen mit Data Warehouse und dbt sind mit WrenAI oder nao besser bedient). Dazu der Messvergleich aus 0.2 gegen einen allgemeinen Agenten.
- [ ] **5.3 Installation mit einem Befehl** (Docker-Image oder `pipx`), Beispieldaten aus 0.6 eingebaut.
- [ ] **5.4 Prüfsatz in CI.** `--offline` und die Tests bei jedem Push. Modellläufe von Hand vor Releases.
- [ ] **5.5 Optional: DataChat als MCP-Server.** Kennzahlen, Prüfregeln und Datenqualität als Werkzeuge für andere Agenten bereitstellen. Dann nutzt auch Claude Code die geprüften Definitionen, und DataChat wird zur verlässlichen Datenschicht statt zur Konkurrenz. Erst sinnvoll nach Phase 1 und 2.

## Reihenfolge

0.2 → 0.3 → 0.5 → 1.1 → 1.2 → 1.3 → 2.3 → 2.1 → 0.4 → 3.1 → danach nach Messergebnis.

Phase 1 kommt vor der Skalierung, weil eine falsche Definition auch bei 100 Zeilen falsch ist. Phase 4 kommt erst, wenn ein geteilter Betrieb ansteht.

## Messprotokoll

| Datum | Änderung | Modell | Fälle bestanden | Kosten | Notiz |
|---|---|---|---|---|---|
| 17.12.2026 | Prüfsatz 51 Fälle (0.1) | DeepSeek V4.1 Flash | 49/51 | 0,12 $ | Fehler: verzerrter Jahresvergleich in Zeile 1, Schätzung bei fehlenden Einkaufsdaten |
| 17.12.2026 | Prüfsatz 51 Fälle (0.1) | Claude Haiku 5.5 | 50/51 | 0,09 $ | Fehler: verzerrter Jahresvergleich in Zeile 1 |

## Quellen

- Prüfungen des Codes: zwei Analysen vom 17.12.2026, Aussagen am Code nachgeprüft.
- GitHub-Daten per API am 17.12.2026: [WrenAI](https://github.com/Canner/WrenAI), [nao](https://github.com/getnao/nao), [vanna](https://github.com/vanna-ai/vanna) (archiviert), [boring-semantic-layer](https://github.com/boringdata/boring-semantic-layer), [cube](https://github.com/cube-js/cube), [malloy](https://github.com/malloydata/malloy), [DB-GPT](https://github.com/eosphoros-ai/DB-GPT).
- Forschung: [Sequeda et al. 2023](https://arxiv.org/abs/2311.07509), [DABstep](https://arxiv.org/abs/2506.23719), [InsightBench](https://arxiv.org/abs/2407.06423), [DA-Code](https://arxiv.org/abs/2410.07331), [Data Interpreter](https://arxiv.org/abs/2402.18679), [Spider 2.0](https://github.com/xlang-ai/Spider2), [BIRD](https://bird-bench.github.io/).
- Herstellerstudien zur Kennzahlenschicht: [dbt](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026), [AtScale](https://www.atscale.com/blog/semantic-layer-text-to-sql-accuracy/).
