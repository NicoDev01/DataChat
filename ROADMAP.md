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
- [x] **0.2 Vergleichsgruppe „allgemeiner Agent“.** Gleiches Modell, nur `run_sql`, kurzer allgemeiner Prompt, keine Prüfregeln, keine Belegprüfung ([eval_baseline.py](backend/eval_baseline.py)). `eval_real.py --baseline` gibt beide Varianten nebeneinander aus. Ergebnis vom 17.12.2026 (siehe Messprotokoll): DataChat 92 % der Einzelantworten, allgemeiner Agent 89 %, bei 2,5-fachen Kosten. Der Vorsprung ist klein und mit DeepSeek sogar negativ. Er liegt bei Datenqualität, Statistik und Mehrdeutigkeit; bei unbeantwortbaren Fragen und falschen Annahmen ist DataChat schlechter. Das ist der wichtigste Befund für die weitere Reihenfolge.
- [ ] **0.3 Schwerere Fälle ergänzen**, bis die günstigen Modelle unter 80 % liegen. Teilweise erledigt: 13 neue Fälle (Folgefragen, Fachregeln, falsche Annahmen, Namensgleichheit, Zeitraum, Zählebene), jetzt 64 Fälle. Es fehlen der Datensatz mit vielen Tabellen und die offenen Strategiefragen. DeepSeek V4.1 Flash besteht trotzdem 59 von 64, die Fälle sind also noch zu leicht. Am 18.12.2026 kamen 12 zurückgehaltene Fälle H01 bis H12 dazu, geschrieben nach den Regeln aus 2.4. Ihre Fehlschläge werden nur berichtet und nicht in Regeln übernommen, damit sie den Vorsprung unverzerrt messen.
  - Folgefragen über zwei bis drei Runden („und nur A-Kunden?“, „und im Vorjahr?“)
  - Fachdefinitionen, die vom Spaltennamen abweichen (Umsatz ohne Stornos, netto statt brutto, nur abgeschlossene Aufträge)
  - Fragen mit falscher Annahme („Warum ist der Umsatz 2026 gestiegen?“, obwohl er gefallen ist)
  - mehrdeutige Fragen, bei denen Nachfragen die richtige Antwort ist
  - ein Datensatz mit vielen Tabellen (mindestens 40), damit die Tabellenauswahl gefordert ist
  - offene Strategiefragen mit Bewertungsraster
- [ ] **0.4 Bewertung offener Fragen.** Ein stärkeres Modell bewertet anhand eines festen Rasters (Kernbefunde genannt, Zahlen belegt, Unsicherheit benannt, Empfehlung von Befund getrennt). Getrennt von den harten Prüfungen ausweisen, weil die Bewertung durch ein Modell weniger verlässlich ist.
- [x] **0.5 Streuung messen.** `--repeat 3` stellt jeden Fall dreimal. Ein Fall gilt nur als bestanden, wenn alle Wiederholungen bestehen; die Einzelläufe werden daneben ausgewiesen.
- [ ] **0.6 Öffentlicher Beispieldatensatz.** WeserTech gehört dir und bleibt privat. Für ein öffentliches Repo braucht es einen synthetischen deutschen Firmendatensatz mit denselben Fallen, damit andere den Prüfsatz nachrechnen können.

## Phase 1: Richtige Definitionen

Der häufigste Fehler in der Praxis ist ausführbares SQL mit der falschen Definition. Herstellerstudien messen mit einer Kennzahlenschicht 17 bis 31 Prozentpunkte mehr Treffer. Das sind Anbieterzahlen. Sequeda et al. ([arXiv:2311.07509](https://arxiv.org/abs/2311.07509)) kommen unabhängig auf 16 % statt 54 % mit Ontologie.

- [ ] **1.1 Kennzahlen-Definitionen je Datenquelle.** Für jede Kennzahl werden Name, SQL-Ausdruck, Tabelle, Zählebene, Standardfilter und Einheit gespeichert. Nach dem Import schlägt die KI Kennzahlen vor, der Nutzer bestätigt oder korrigiert sie. Der Agent muss bestätigte Kennzahlen verwenden, „Werte vergleichen“ ebenfalls. Vorher prüfen, ob [boring-semantic-layer](https://github.com/boringdata/boring-semantic-layer) (MIT, aktiv, baut auf Ibis auf) als Baustein passt oder die Abhängigkeit schwerer wäre als eine eigene JSON-Datei. Fertig, wenn die Definitionsfälle aus 0.3 deutlich besser abschneiden. **Stand 17.12.2026: zurückgestellt.** Fünf neue Fälle mit einem Regelwerk aus fünf Regeln (W29 bis W33: Statusfilter, Lieferdatum statt Auftragsdatum, aktive Kunden, Elternzeit, Folgefrage) zeigen keinen Bedarf: DataChat hält die Freitext-Regeln in 41 von 45 Antworten ein, der allgemeine Agent in 43 von 45. boring-semantic-layer geprüft: MIT, aktiv, aber vor 1.0 und an Ibis gebunden, für einen SQL-Agenten ein großer Umbau. Wieder aufnehmen, wenn Nutzer Regeln über Sitzungen hinweg brauchen (2.3) oder Fälle mit Regeln scheitern.
- [ ] **1.2 Verwendete Definition sichtbar machen.** Die Zeile „Basis“ nennt die verwendete Kennzahl mit Filter. Ist eine Frage mehrdeutig und gibt es keine bestätigte Kennzahl, fragt DataChat nach oder nennt die Annahme in der ersten Zeile.
- [ ] **1.3 Belegprüfung erweitern.** Auch Anzahlen und Zahlen ohne Einheit prüfen. Bis zu zwei Nachrechnungsrunden. Prüfen, ob die Antwort mit einer verzerrten Zahl beginnt, obwohl ein Prüfhinweis vorliegt (im ersten Lauf bei beiden Modellen: −17,4 % statt des vergleichbaren Zeitraums).
- [ ] **1.4 Annahmen in der Frage prüfen.** Behauptet die Frage etwas, das die Daten widerlegen, sagt die erste Zeile das.

## Phase 2: Analysen wie ein Analyst

Benchmarks zu Analyse-Agenten (InsightBench, DA-Code, Data Interpreter, DABstep) zeigen übereinstimmend: Offene Fragen gelingen besser, wenn erst ein Plan mit Hypothesen entsteht und die Teilergebnisse gegengeprüft werden. Im DABstep-Paper ([arXiv:2506.23719](https://arxiv.org/abs/2506.23719)) schafft das beste Modell ohne solche Steuerung 14,55 % der schweren Aufgaben.

- [ ] **2.1 Analyseplan bei offenen Fragen.** Erst Hypothesen und Prüfpunkte (Treiber, Segmente, Zeitraum, Gegenbeispiele, Datenwidersprüche), im UI sichtbar, dann abarbeiten, dann verdichten. Im Modus „Gründlich“ mehr als 8 Schritte erlauben. Fertig, wenn die Rasterbewertung aus 0.4 steigt.
- [x] **2.2 Statistik ohne Grenze bei 50.000 Zeilen.** Umgesetzt mit kleinerem Eingriff als geplant: Über 50.000 Zeilen rechnet `compare_groups` auf einer geschichteten Zufallsstichprobe (gleich viele Zeilen je Gruppe, in DuckDB gezogen) und schreibt das in die Hinweise der Antwort ([agent.py](backend/services/agent.py), `_compare_code`). Die Tests selbst bleiben die geprüften aus [stat_tools.py](backend/services/stat_tools.py). Nachteil: Die Durchschnitte im Ergebnis stammen dann ebenfalls aus der Stichprobe.
- [ ] **2.3 Gedächtnis je Datenquelle.** Beim Anheften werden Frage, SQL und Ergebnis als geprüftes Beispiel gespeichert. Ähnliche spätere Fragen bekommen diese Beispiele mit. Kennzahlen, Formatentscheidungen und Beispiele hängen an der Datenquelle, nicht an der Sitzung.
- [x] **2.4 Wiederkehrende Fehler in Prüfregeln überführen.** Jeder Fehlschlag im Prüfsatz wird zuerst daraufhin geprüft, ob er sich als Regel in [sql_hints.py](backend/services/sql_hints.py) fassen lässt, bevor der Prompt wächst. Erste Runde am 17.12.2026: Der Jahresvergleich mit unvollständigem letztem Jahr ist eine neue Regel in sql_hints (`_incomplete_year`). Drei Fehler entstanden bei der Deutung und gingen deshalb in den Prompt: keine Ersatzbeträge für Größen, die die Daten nicht erfassen (die alte Regel „gib nicht auf, ordne über Kategorien zu“ hatte die Schätzung bei W13 selbst verlangt), unterstellte Entwicklungen zuerst auf Ebene der Frage prüfen, bei Auffälligkeiten jedes Merkmal prüfen. Ergebnis: 27 statt 45 Fehlschläge von 576 Einzelantworten. Gilt als Daueraufgabe für jeden neuen Fehlschlag.

## Phase 3: Große Datenmengen

Erst messen, dann umbauen. Gemessen am 17.12.2026 mit einer deutschen CSV (Datum, Euro-Beträge mit Komma, Mengen), Import und Profiling zusammen:

| Zeilen | Datei | vorher (pandas) | nachher (DuckDB) | Spitzenspeicher nachher | Abfrage |
|---|---|---|---|---|---|
| 100.000 | 3 MB | 4,2 s | unverändert (unter 20 MB bleibt der pandas-Weg) | 197 MB | 0,10 s |
| 1 Mio. | 31 MB | 43,9 s | 2,3 s | 372 MB | 0,11 s |
| 5 Mio. | 154 MB | 229,5 s | 5,4 s | 1,2 GB | 0,12 s |
| 20 Mio. | 617 MB | nicht gemessen | 16,6 s | 3,9 GB | 0,18 s |

99 % der Zeit lag in der Bereinigung mit pandas, das Profiling selbst brauchte 0,5 s. Eine vektorisierte pandas-Fassung brachte nichts (43,9 s statt 42,9 s) und wurde verworfen. Die 20 Mio. Zeilen liegen über der Upload-Grenze von 100 MB und gehen nur mit `MAX_UPLOAD_MB` höher.

- [x] **3.1 Messung mit großen Dateien.** Siehe Tabelle. Parquet wurde schon vorher direkt von DuckDB gelesen und nicht gesondert gemessen.
- [x] **3.2 Große Dateien direkt in DuckDB laden.** CSV-Dateien ab 20 MB (`LARGE_CSV_MB`) liest DuckDB als Text ein, die Regeln für Platzhalter, Summenzeilen, deutsche Zahlen, Prozent, Währung und feste Datumsformate laufen als SQL über ganze Spalten ([ingest.py](backend/services/ingest.py), `_ingest_large_csv`). Fehlerhafte Zeilen, Dollar- und Pfundbeträge und Datumsangaben ohne festes Format gehen weiter über pandas. Ein Test vergleicht beide Wege an kniffligen Dateien, und die ganze Testsuite besteht auch, wenn jede CSV-Datei den DuckDB-Weg nimmt.
- [ ] **3.3 Profiling für große Tabellen.** Ab einer Schwelle mit Stichproben und geschätzten Werteanzahlen arbeiten und das im Profil kennzeichnen.
- [ ] **3.4 Datenbanken live anbinden.** Postgres und MySQL schreibgeschützt anbinden, ohne Kopie, mit Zeitlimit und Zeilengrenze je Abfrage. Snapshot bleibt als Option. Danach die Grenzen von 500.000 Zeilen und 30 Tabellen aufheben.
- [ ] **3.5 Tabellenauswahl bei vielen Tabellen.** Ab etwa 30 Tabellen bekommt das Modell nicht mehr das ganze Schema. Es bekommt die zur Frage passenden Tabellen samt Beziehungen. Gemessen mit dem Datensatz aus 0.3.

## Phase 4: Betrieb für mehrere Personen

Erst nötig, wenn DataChat auf einem geteilten Server läuft. Lokal genügt der heutige Stand.

- [ ] **4.1 Benutzer und Arbeitsbereiche trennen.** Sitzungen, Datenquellen und Einstellungen je Benutzer. Ein Abnahmetest weist nach, dass zwei Benutzer sich gegenseitig nichts lesen oder ändern können.
- [ ] **4.2 Datenbankverbindungen absichern.** Hosts gegen interne und private Adressen prüfen wie beim Webimport. SQLite-Pfade auf ein freigegebenes Verzeichnis beschränken.
- [ ] **4.3 Python-Sandbox und Datenbankzugriffe auf Betriebssystemebene isolieren** (eigener Container oder Benutzer ohne Netz).

## Phase 5: Veröffentlichung

- [x] **5.1 Lizenz wählen** und LICENSE anlegen. Abhängigkeiten auf verträgliche Lizenzen prüfen.
  Erledigt 18.12.2026: MIT. Alle direkten Abhängigkeiten stehen unter MIT, BSD, ISC oder Apache-2.0; odfpy ist dreifach lizenziert und darf unter Apache-2.0 genutzt werden.
- [x] **5.2 README auf die Zielgruppe ausrichten.** Für wen DataChat gedacht ist und für wen nicht (Firmen mit Data Warehouse und dbt sind mit WrenAI oder nao besser bedient). Dazu der Messvergleich aus 0.2 gegen einen allgemeinen Agenten.
- [x] **5.3 Installation mit einem Befehl** (Docker-Image oder `pipx`), Beispieldaten aus 0.6 eingebaut.
  Erledigt 18.12.2026: fertiges Image `ghcr.io/nicodev01/datachat` aus `.github/workflows/docker.yml` (amd64 und arm64), dazu `start.ps1` und `start.sh` für den Start ohne Docker. Probeinstallation von `start.ps1` aus einem frischen Klon lief ohne Fehler. Beispieldaten waren schon eingebaut.
- [x] **5.4 Prüfsatz in CI.** `--offline` und die Tests bei jedem Push. Modellläufe von Hand vor Releases.
- [ ] **5.5 Optional: DataChat als MCP-Server.** Kennzahlen, Prüfregeln und Datenqualität als Werkzeuge für andere Agenten bereitstellen. Dann nutzt auch Claude Code die geprüften Definitionen, und DataChat wird zur verlässlichen Datenschicht statt zur Konkurrenz. Erst sinnvoll nach Phase 1 und 2.

## Reihenfolge

0.2 → 0.3 → 0.5 → 1.1 → 1.2 → 1.3 → 2.3 → 2.1 → 0.4 → 3.1 → danach nach Messergebnis.

Phase 1 kommt vor der Skalierung, weil eine falsche Definition auch bei 100 Zeilen falsch ist. Phase 4 kommt erst, wenn ein geteilter Betrieb ansteht.

## Messprotokoll

| Datum | Änderung | Modell | Fälle bestanden | Kosten | Notiz |
|---|---|---|---|---|---|
| 17.12.2026 | Prüfsatz 51 Fälle (0.1) | DeepSeek V4.1 Flash | 49/51 | 0,12 $ | Fehler: verzerrter Jahresvergleich in Zeile 1, Schätzung bei fehlenden Einkaufsdaten |
| 17.12.2026 | Prüfsatz 51 Fälle (0.1) | Claude Haiku 5.5 | 50/51 | 0,09 $ | Fehler: verzerrter Jahresvergleich in Zeile 1 |
| 17.12.2026 | 64 Fälle, je dreimal (0.3, 0.5) | DeepSeek V4.1 Flash | 59/64 (186/192 Einzelläufe) | 0,53 $ | Fehler: W13 Schätzung bei fehlenden Einkaufsdaten (2x), W08 Zeile 1, A11, W12, W14 je 1x. Haiku und Vergleichsgruppe abgebrochen (HTTP 402, Guthaben) |
| 17.12.2026 | Probe neuer Modelle, 10 schwere Fälle | 6 Modelle | GPT-6 Luna Pro 10/10, DeepSeek alt 9/10, Qwen 4 9/10, DeepSeek 1214 8/10, Mistral 5 Flash 8/10, GLM 5.3 free 0/10 | 0,20 $ | GLM free: jede Anfrage am Anfragelimit gescheitert |
| 17.12.2026 | Vergleich mit allgemeinem Agent (0.2), 64 Fälle je dreimal | GPT-6 Luna Pro | 57/64 (178/192), Agent 53/64 (166/192) | 0,39 $ / 0,20 $ | |
| 17.12.2026 | dito | DeepSeek V4.1 Flash 1214 | 55/64 (176/192), Agent 57/64 (178/192) | 0,37 $ / 0,12 $ | |
| 17.12.2026 | dito | Qwen 4 35B A3B | 54/64 (177/192), Agent 53/64 (171/192) | 0,21 $ / 0,08 $ | DataChat schlechter bei W13 (Schätzung), A11 (falsche Annahme), W12; besser bei A01, W10, W11, W15, A06 |
| 17.12.2026 | Bewertung: Enthaltung „lässt sich … nicht“ erkannt, alter Lauf neu bewertet | 3 Modelle | DataChat 531/576, Agent 515/576 Einzelantworten | 0 $ | vorher fälschlich durchgefallen: F24, W14 |
| 17.12.2026 | Regeln aus 2.4 | GPT-6 Luna Pro | 58/64 (182/192) | 0,37 $ | |
| 17.12.2026 | dito | DeepSeek V4.1 Flash 1214 | 61/64 (188/192) | 0,35 $ | |
| 17.12.2026 | dito | Qwen 4 35B A3B | 52/64 (179/192) | 0,22 $ | Zusammen 549/576. Besser: W08 7→1, W13 6→2, W12 5→2, W17 6→3 Fehlschläge. Schlechter: W24 0→2 (Qwen-Aussetzer), A11 bleibt 5 von 9 (Quote über andere Monate als die Referenz) |
| 17.12.2026 | Regelwerk-Fälle W29–W33 (Prüfung für 1.1), je dreimal | 3 Modelle | DataChat 41/45, Agent 43/45 Einzelantworten | 0,15 $ | Freitext-Regeln reichen; Fehler v. a. Qwen und W31 (aktive Kunden) |
| 18.12.2026 | Zurückgehaltene Fälle H01–H12, je dreimal | DeepSeek V4.1 Flash 1214 | DataChat 11/12 (34/36), Agent 9/12 (32/36) | 0,12 $ | DataChat scheitert nur an H11, beide Male am Schrittlimit ohne Antworttext. Agent: ungewichtete Marge (H06), 0 % Fluktuation ohne Daten (H08), Ersatzumsatz aus Transaktionen (H12) |
| 18.12.2026 | Antwort am Schrittlimit aus den Ergebnissen schreiben (frischer Aufruf ohne Werkzeuge) | DeepSeek V4.1 Flash 1214 | H11, A11, W17, W22 je dreimal: 11/12 Läufe bestanden, 11 von 12 mit Antworttext. Vorher ohne Antworttext: H11 in 2 von 3 Läufen, A11, W17 und W22 je einmal in den Läufen vom 17.12. | 0,09 $ | Ein W22-Lauf endet weiter nur mit Titel; A11 jetzt 3/3 bestanden |
| 18.12.2026 | Offene Fragen W12, W17, H13, H14 je dreimal | DeepSeek V4.1 Flash 1214 | DataChat 5/12, Agent 3/12 Einzelantworten | 0,15 $ | Wenig aussagekräftig: 4 der 7 DataChat-Fehlschläge waren Antworten nur aus einem Titel (leere Neuformulierung, inzwischen mit zweitem Versuch behoben). Die Mustersuche bewertet offene Antworten zu grob ("widerspricht" statt "Widerspruch", "Fixkosten" statt "Personalkosten"). Für offene Fragen braucht es die Bewertung nach Raster aus 0.4. |
| 18.12.2026 | Neues Werkzeug compare_periods, W34 (neu) und H14 je dreimal | DeepSeek V4.1 Flash 1214 | W34 3/3, H14 2/3; alle sechs Antworten vergleichen Januar bis November mit denselben Monaten des Vorjahres (vorher in einer Nutzerantwort: Januar bis November 2026 gegen ganzes Jahr 2025, Rückgang 22,6 % statt 6,2 %) | 0,07 $ | H14 fiel nur an der Mustersuche „kennzeichnet Unsicherheit“ durch. Ob das Modell das Werkzeug oder eigenes SQL verwendet hat, zeigt die Ergebnisdatei nicht. |

## Quellen

- Prüfungen des Codes: zwei Analysen vom 17.12.2026, Aussagen am Code nachgeprüft.
- GitHub-Daten per API am 17.12.2026: [WrenAI](https://github.com/Canner/WrenAI), [nao](https://github.com/getnao/nao), [vanna](https://github.com/vanna-ai/vanna) (archiviert), [boring-semantic-layer](https://github.com/boringdata/boring-semantic-layer), [cube](https://github.com/cube-js/cube), [malloy](https://github.com/malloydata/malloy), [DB-GPT](https://github.com/eosphoros-ai/DB-GPT).
- Forschung: [Sequeda et al. 2023](https://arxiv.org/abs/2311.07509), [DABstep](https://arxiv.org/abs/2506.23719), [InsightBench](https://arxiv.org/abs/2407.06423), [DA-Code](https://arxiv.org/abs/2410.07331), [Data Interpreter](https://arxiv.org/abs/2402.18679), [Spider 2.0](https://github.com/xlang-ai/Spider2), [BIRD](https://bird-bench.github.io/).
- Herstellerstudien zur Kennzahlenschicht: [dbt](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026), [AtScale](https://www.atscale.com/blog/semantic-layer-text-to-sql-accuracy/).
