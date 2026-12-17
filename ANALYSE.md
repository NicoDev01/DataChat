# DataChat v3 · Prüfung vom 15. Dezember 2026

**Empfehlung für den lokalen Einsatz**  
Die wichtigsten Auswertungen sind direkt nach dem Import möglich. Für die nächste Ausbaustufe würde ich zuerst prüfen, wie zuverlässig die KI typische Fachfragen beantwortet. Weitere Datenquellen lohnen sich besonders dann, wenn sich ihre Ergebnisse gegen bekannte Summen und Zeilenzahlen prüfen lassen.

## Was sich für Nutzer ändert

Die Startseite bietet Dateiimport und Demo direkt an. Einfügen, Weblinks, Datenbanken und frühere Analysen bleiben erreichbar. Die sechs Beispiele stehen weiter unten. Vier der bisherigen Vorschauen wichen von den Ergebnissen des mitgelieferten Datensatzes ab. Jetzt rechnet ein Test die Beispiele anhand der Demodaten nach.

Nach dem Import zeigt die Übersicht eine ausgewählte Spalte. Balken zeigen Häufigkeiten, Zahlen zusätzlich Mittelwert und Median. Bei vielen Kategorien steht die Anzahl der übrigen Einträge unter dem Diagramm. Fehlende Werte werden separat ausgewiesen. Die Auswahl von Tabelle und Spalte bleibt veränderbar.

Mit **Werte vergleichen** lässt sich etwa der Umsatz je Region oder Monat ohne KI berechnen. Die Antwort nennt den höchsten und niedrigsten Wert und die Zahl der berücksichtigten Zeilen. Die Tabelle enthält die Gruppengrößen. Ein Durchschnitt gewichtet jede gültige Zeile gleich. Für eine Retourenquote über mehrere Filialen sollte man die Summe der Retouren durch die Summe der Bestellungen teilen. Ein Mittelwert der Filialquoten würde kleinen und großen Filialen dasselbe Gewicht geben.

Chat, Fachregeln, Tabellenansicht, SQL, Python, Berichte und Export bleiben zugänglich. Die technischen Schritte einer Antwort lassen sich bei Bedarf aufklappen.

## Befunde und behobene Ursachen

| Befund | Änderung | Was weiterhin zu beachten ist |
| --- | --- | --- |
| Bei einer fehlerhaften CSV verschwand im Test eine von drei Zeilen. In anderen Daten fehlten führende Nullen oder einzelne Texte wie „offen“. | Überzählige Felder lösen einen Fehler aus. Der betroffene Dateiimport wird als Ganzes zurückgenommen. Gemischte Spalten und führende Nullen bleiben als Text erhalten. | Bei alten Sitzungen mit solchen Daten die Originaldatei neu einlesen. Bereits verlorene Inhalte lassen sich aus einer gespeicherten Tabelle nicht rekonstruieren. |
| Excel- und Systemexporte waren je nach Dateiendung, Zeichencodierung oder Struktur schwer einzulesen. | Unter anderem XLSM, SQLite3, UTF-16 mit Byte Order Mark, Excel-Trennzeichenangaben und verschachtelte JSON-Zeilen ergänzt. Listen bleiben als JSON erhalten. | Verschachtelte Listen werden nicht automatisch auf mehrere Zeilen verteilt. Dadurch vervielfachen sich Beträge der übergeordneten Zeile nicht. |
| Eine Python-Abfrage lieferte bei 50.001 Zeilen still nur 50.000. | Die Grenze führt zu einem Hinweis auf vorherige Gruppierung in SQL. Zu große Datenbankimporte und SQL-Exporte melden die Überschreitung. | Für große Datenmengen erst in DuckDB filtern oder zusammenfassen. Die Grenzen gelten für die jeweilige Übergabe, nicht pauschal für den gesamten Datenbestand. |
| Eine vermutete Tabellenbeziehung konnte mehrere Treffer je Zielwert haben. | Automatisch vorgeschlagene Verknüpfungen setzen eindeutige Schlüssel auf der Zielseite voraus. | Manuell oder durch die KI formulierte Verknüpfungen weiter auf doppelte Beträge prüfen. |
| Fehlwerte, Prozentangaben und abgeschnittene Diagrammreihen konnten ein falsches Bild vermitteln. | Die Darstellung unterscheidet fehlende von tatsächlichen Nullwerten. Direkte Vergleiche verhindern Summen für erkannte Prozentspalten. Erkannte Fremdwährungen bleiben am Spaltennamen kenntlich. | Ohne explizite Einheit wird teils aus dem Spaltennamen geschlossen. Bei „Umsatz“ wird beispielsweise Euro angenommen. Excel-Zellformate und frei gewählte SQL-Aliase können die Einheit verbergen. |
| Weiterleitungen beim Webimport wurden zu spät geprüft. | Der Import prüft jedes Weiterleitungsziel vor dem Abruf. | Der Test nutzt einen simulierten Webserver. Für einen Serverbetrieb zusätzlich ausgehende Verbindungen begrenzen. |

## Nächste Schritte nach Priorität

1. **Vor einer Freigabe für weitere Personen den Zugriff trennen.** Die API hat keine Benutzeranmeldung. Sitzungen und Anbietereinstellungen sind gemeinsam erreichbar. Bis zur Trennung lokal auf dem eigenen Rechner betreiben. Vor einer Netzwerkfreigabe Zugriffsrechte pro Sitzung prüfen, Schlüssel getrennt verwalten und Python sowie Datenbankzugriffe auf Betriebssystemebene isolieren. Ein Abnahmetest sollte nachweisen, dass zwei Nutzer gegenseitig weder Daten noch Einstellungen lesen oder ändern können.
2. **Antwortqualität mit festen Fachfragen messen.** Mit anonymisierten Daten einen Satz aus etwa 25 Fragen mit geprüften Ergebnissen aufbauen. Summen, Zeiträume, gewichtete Quoten, doppelte Schlüssel, fehlende Monate und bewusst unbeantwortbare Fragen einbeziehen. Je Modell getrennt prüfen, ob Zahlen, Bezugsgröße, Einheit, Filter und Begründung stimmen. Prognosen an zurückgehaltenen Monaten mit einer einfachen Vorhersage auf Basis des letzten bekannten Monats vergleichen. Bei ungenügender Datenbasis eine Einschränkung ausgeben. Die erweiterten Modellanweisungen allein belegen keine höhere Trefferquote.
3. **Zweifelhafte Spalten vor der Auswertung klären.** Nur bei Mehrdeutigkeit eine kurze Vorschau anbieten, etwa für „1.234“, Prozentbruchteile, Datumsreihenfolge und Währungen. Korrekturen pro Datenquelle speichern. Danach PDF-Tabellen mit Seitenangabe, Vorschau und Summenabgleich ergänzen, sofern solche Dokumente im Alltag häufig sind.
4. **Verständlichkeit mit Nutzern prüfen.** Personen ohne Analyseerfahrung eine Tabelle einfügen, die umsatzstärkste Region bestimmen und das Ergebnis als Bericht sichern lassen. Beobachten, ob sie den Unterschied zwischen Häufigkeit und Umsatz erkennen und ausgeschlossene Zeilen erklären können. Die Browserprüfung deckt die Bedienabläufe ab, ein Nutzertest steht aus.

## Prüfstand

- 35 Backendtests bestanden. Der Produktionsbuild mit TypeScript und Vite ist erfolgreich. Das große ECharts-Paket wird bei Bedarf geladen. Der Build weist weiter auf seine Größe und veraltete Browserdaten hin.
- Im Browser mit Testdaten geprüft wurden Desktop- und schmale Mobilansicht, helles und dunkles Design, Demo, Einfügen, Spaltenwechsel, Tabellenvorschau, Vergleich, Anheften und Bericht. Kontrollwerte bei drei Umsätzen waren 14.200 als Median, 15.733,33 als Mittelwert sowie 34.700 für Süd und 12.500 für Nord.
- Die lokale Anwendung liefert den aktuellen Build sowie die Schnittstellen für Verteilungen und Vergleiche aus. Live-Abfragen bei externen KI-Anbietern, PostgreSQL, MySQL und öffentlichen Webquellen, Docker-Betrieb sowie die vollständige Druck- und Downloadstrecke wurden nicht durchgehend geprüft.
