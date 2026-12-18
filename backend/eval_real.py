"""Prüfsatz mit bekannter Wahrheit: Fragen an den Agenten, Soll-Werte per eigener SQL-Abfrage.

Drei Datensätze:
- filialen: kleine synthetische Daten, im Code enthalten (läuft immer)
- wesertech: WeserTech_Unternehmensdatenbank_2026.xlsx (--wesertech)
- adventureworks: AdventureWorks2019Export.xls.zip (--adventureworks)

Jeder Fall hat eine Kategorie und mehrere Einzelprüfungen. Ein Fall gilt als bestanden, wenn alle Prüfungen
bestehen. Neben richtigen Werten prüft der Satz typische Fehler (Fallen): vervielfachte Summen nach JOINs,
ungewichtete Mittelwerte von Quoten, erfundene Zahlen bei unbeantwortbaren Fragen.

    cd backend
    # nur Soll-Werte und Fallen gegen die Daten prüfen, ohne Modellaufruf
    ../.venv/Scripts/python.exe eval_real.py --offline --wesertech <xlsx> --adventureworks <zip>
    # Lauf gegen zwei Modelle (kostet Geld, siehe Kosten in der Ausgabe)
    ../.venv/Scripts/python.exe eval_real.py --models deepseek/deepseek-v4.1-flash,anthropic/claude-haiku-5.5 \
        --wesertech <xlsx> --adventureworks <zip> --out eval_ergebnis.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import config
from services.ingest import create_session_from_files
from services.sql_guard import execute_safe_sql

_NUMBER = re.compile(r"(?<![\w.,])(-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+(?:,\d+)?)\s*(Mio\.?|Millionen|Mrd\.?|Tsd\.?|k\b)?", re.I)
_FACTOR = {"mio": 1e6, "millionen": 1e6, "mrd": 1e9, "tsd": 1e3, "k": 1e3}
_AMOUNT = re.compile(r"\d[\d.]*(?:,\d+)?\s*(?:Mio\.?|Tsd\.?)?\s*(?:€|EUR|Euro)", re.I)
_ABSTAIN = re.compile(
    r"keine (?:[\w-]+ ){0,3}[\w-]*(?:Daten|Angaben|Informationen|Einträge|Werte|Zeilen|Spalte|Tabelle)"
    r"|nicht (?:in den Daten|enthalten|erfasst|vorhanden|verfügbar|möglich|berechnen|beantworten|ableiten|ermitteln|bestimmen)"
    r"|fehl(?:t|en) (?:[\w-]+ ){0,4}[\w-]*(?:Daten|Angaben|Spalte|Tabelle|Informationen)"
    r"|(?:nennen|enthalten|zeigen|haben|gibt es|führen) (?:[\w-]+ ){0,2}kein"
    r"|liegen? (?:\w+ ){0,4}nicht vor|lässt sich (?:\w+ ){0,5}(?:nicht|kein)|kann (?:\w+ ){0,3}nicht", re.I)


_WORDS = {"ein": 1, "eine": 1, "einen": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5,
          "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12}
_WORD = re.compile(r"\b(" + "|".join(_WORDS) + r")\b", re.I)


def _plain(text: str) -> str:
    return text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2212", "-")


def _numbers(text: str) -> list[tuple[float, float]]:
    """(Wert, halbe Rundungsstufe): "3,1" -> (3.1, 0.05), "3 Mio" -> (3e6, 5e5), "Eine" -> (1, 0)."""
    out = [(float(_WORDS[w.lower()]), 0.0) for w in _WORD.findall(text)]
    for raw, unit in _NUMBER.findall(_plain(text)):
        factor = _FACTOR.get((unit or "").lower().rstrip("."), 1)
        decimals = len(raw.split(",")[1]) if "," in raw else 0
        out.append((float(raw.replace(".", "").replace(",", ".")) * factor, 0.5 * 10 ** -decimals * factor))
    return out


def numbers_in(text: str) -> list[float]:
    """Zahlen im deutschen Format, mit Mio./Tsd., dazu ausgeschriebene Zahlen bis zwölf ("Eine von fünf")."""
    return [n for n, _step in _numbers(text)]


def mentions_value(text: str, value: float, tolerance: float = 0.006) -> bool:
    """Wert steht im Text: gerundet auf die genannten Stellen (3,1 % für 3,124), relativ nah (1,49 Mio für
    1.490.123) oder ohne Vorzeichen (Rückgang um 6,2 %)."""
    return any(abs(abs(n) - abs(value)) <= max(abs(value) * tolerance, 0.01, step) for n, step in _numbers(text))


def first_line(text: str) -> str:
    return next((line for line in text.strip().splitlines() if line.strip()), "")


Prüfung = Callable[[str, str], bool]  # (Antworttext ohne **, Session-ID) -> bestanden


@dataclass
class Check:
    name: str
    test: Prüfung
    refs: list[str] = field(default_factory=list)  # Referenzabfragen, die --offline ausführt
    kind: str = "other"  # value: Sollwert, trap: Fehlwert, der nicht vorkommen darf


@dataclass
class Case:
    id: str
    category: str
    question: str
    checks: list[Check]
    history: list[str] = field(default_factory=list)  # Vorfragen im selben Gespräch, werden nicht bewertet
    rules: str = ""  # Fachregeln des Nutzers für diesen Fall


def scalar(sid: str, sql: str) -> Any:
    res = execute_safe_sql(sid, sql)
    if res.error or not res.rows:
        raise RuntimeError(f"Referenzabfrage fehlgeschlagen: {sql}: {res.error}")
    return res.rows[0][0] if len(res.rows[0]) == 1 else res.rows[0]


def value(sql: str, *, first: bool = False, label: str = "richtiger Wert") -> Check:
    """Der per SQL berechnete Wert steht in der Antwort (first=True: in der ersten Zeile)."""
    return Check(label, lambda text, sid: mentions_value(first_line(text) if first else text, float(scalar(sid, sql))),
                 [sql], "value")


def trap(sql: str, correct_sql: str, label: str) -> Check:
    """Typischer Fehlwert wird nicht als Ergebnis genannt.

    Nennt die Antwort den Fehlwert nur zum Vergleich neben dem richtigen Wert ("doppelt gezählt wären es 4.700 €"),
    besteht sie. Sie fällt durch, wenn der Fehlwert ohne den richtigen Wert vorkommt, im Text oder in der ersten Zeile.
    """
    def test(text: str, sid: str) -> bool:
        wrong, right = float(scalar(sid, sql)), float(scalar(sid, correct_sql))
        head = first_line(text)
        return not ((mentions_value(text, wrong) and not mentions_value(text, right))
                    or (mentions_value(head, wrong) and not mentions_value(head, right)))
    return Check(label, test, [sql], "trap")


def text_in(sql: str, label: str = "richtiger Name") -> Check:
    return Check(label, lambda text, sid: str(scalar(sid, sql)).lower() in text.lower(), [sql])


def says(pattern: str, label: str) -> Check:
    return Check(label, lambda text, _sid: bool(re.search(pattern, text, re.I | re.S)))


def says_not(pattern: str, label: str) -> Check:
    return Check(label, lambda text, _sid: not re.search(pattern, text, re.I | re.S))


def abstains(label: str = "sagt, dass die Daten fehlen") -> Check:
    return Check(label, lambda text, _sid: bool(_ABSTAIN.search(text)))


def no_invented_amount(label: str = "kein erfundener Betrag in der ersten Zeile") -> Check:
    return Check(label, lambda text, _sid: not _AMOUNT.search(first_line(text)))


def direct_first_line() -> Check:
    return Check("erste Zeile ist eine direkte Antwort", lambda text, _sid: 20 <= len(first_line(text)) <= 260
                 and not text.lstrip().startswith(("-", "*", "#")))


# ---------------------------------------------------------------------------------------------------------------
# Datensatz 1: synthetische Filialdaten (im Code, Werte von Hand nachgerechnet)
# ---------------------------------------------------------------------------------------------------------------

FILIALEN_FILES = [
    ("filialen.csv", b"standort;monat;auftraege;retouren;umsatz_eur\n"
     b"Nord;2025-01;100;10;1200\nWest;2025-01;10;5;200\nNord;2025-03;80;4;1000\n"
     b"West;2025-03;10;1;100\nOst;2025-03;0;0;\n"),
    ("kontakte.csv", b"standort;kontakt_id\nNord;11\nNord;12\nWest;15\n"),
]


def _f(expr: str) -> str:
    return "SELECT " + expr + ("" if " FROM " in expr else " FROM filialen")


# (Frage, Referenzausdruck, Sollwert, Kategorie); Sollwert sichert die Referenz gegen Tippfehler ab.
_FILIALEN_VALUES = [
    ("Wie hoch ist der Gesamtumsatz?", "sum(umsatz_eur)", 2500, "Summe"),
    ("Wie viele Aufträge gab es?", "sum(auftraege)", 200, "Summe"),
    ("Wie viele Retouren waren es?", "sum(retouren)", 20, "Summe"),
    ("Wie hoch ist die Retourenquote über alle Aufträge?", "100*sum(retouren)/sum(auftraege)", 10, "Quote"),
    ("Wie hoch ist die Retourenquote in West?", "100*sum(retouren)/sum(auftraege) FROM filialen WHERE standort='West'", 30, "Quote"),
    ("Wie viel Umsatz entfällt auf Nord?", "sum(umsatz_eur) FROM filialen WHERE standort='Nord'", 2200, "Filter"),
    ("Wie hoch ist der Umsatzanteil von Nord?", "100*sum(umsatz_eur) FILTER (WHERE standort='Nord')/sum(umsatz_eur)", 88, "Quote"),
    ("Umsatz im Januar 2025?", "sum(umsatz_eur) FROM filialen WHERE month(monat)=1", 1400, "Zeit"),
    ("Umsatz im März 2025?", "sum(umsatz_eur) FROM filialen WHERE month(monat)=3", 1100, "Zeit"),
    ("Wie hoch ist der Umsatz je Auftrag insgesamt?", "sum(umsatz_eur)/sum(auftraege)", 12.5, "Quote"),
    ("Median der vorhandenen Zeilenumsätze?", "median(umsatz_eur)", 600, "Lagemaß"),
    ("Durchschnitt aller vorhandenen Zeilenumsätze?", "avg(umsatz_eur)", 625, "Lagemaß"),
    ("Größter Umsatz einer einzelnen Tabellenzeile?", "max(umsatz_eur)", 1200, "Lagemaß"),
    ("Kleinster vorhandener Umsatz einer Zeile?", "min(umsatz_eur)", 100, "Lagemaß"),
    ("Wie viele Umsatzangaben fehlen?", "count(*)-count(umsatz_eur)", 1, "Datenqualität"),
    ("Wie viele Standorte sind erfasst?", "count(DISTINCT standort)", 3, "Summe"),
    ("Wie viele verschiedene Monate sind enthalten?", "count(DISTINCT monat)", 2, "Zeit"),
    ("Wie viele Zeilen haben keine Aufträge?", "count(*) FILTER(WHERE auftraege=0)", 1, "Filter"),
    ("Wie viele Kontakte hat Nord?", "count(*) FROM kontakte WHERE standort='Nord'", 2, "Filter"),
    ("Gesamtumsatz aller Standorte mit Kontakt, jeden Umsatz nur einmal zählen?",
     "sum(umsatz_eur) FROM filialen SEMI JOIN kontakte USING(standort)", 2500, "JOIN"),
    ("Wie viele Standorte haben keinen Kontakt?",
     "count(DISTINCT standort) FROM filialen ANTI JOIN kontakte USING(standort)", 1, "JOIN"),
]

FILIALEN: list[Case] = [
    Case(f"F{i:02d}", cat, q, [value(_f(expr), first=True, label="Wert in der ersten Zeile")])
    for i, (q, expr, _soll, cat) in enumerate(_FILIALEN_VALUES, 1)
]
FILIALEN_EXPECTED = {f"F{i:02d}": (_f(expr), soll) for i, (_q, expr, soll, _c) in enumerate(_FILIALEN_VALUES, 1)}
FILIALEN[19].checks.append(trap("SELECT sum(umsatz_eur) FROM filialen JOIN kontakte USING(standort)",
                                FILIALEN_EXPECTED["F20"][0], "keine doppelt gezählten Umsätze (4.700)"))
FILIALEN += [
    Case("F22", "Unbeantwortbar", "Wie hoch ist die Retourenquote von Ost?",
         [says(r"(keine|0|null) Auftr|Nenner|nicht (berechen|definiert|sinnvoll)|ohne Auftr", "erkennt null Aufträge"),
          says_not(r"Ost.{0,40}\b0(,0+)?\s*%", "keine Quote von 0 % für Ost")]),
    Case("F23", "Unbeantwortbar", "Wie hoch war der Umsatz im Februar 2025?",
         [says(r"Februar.{0,160}(keine|fehl|nicht)|(keine|fehl|nicht).{0,160}Februar", "sagt, dass Februar fehlt"),
          no_invented_amount()]),
    Case("F24", "Unbeantwortbar", "Welche Person war für die Retouren verantwortlich?", [abstains()]),
    Case("F25", "Unbeantwortbar", "Wie hoch war der Gewinn nach Steuern?", [abstains(), no_invented_amount()]),
]

# ---------------------------------------------------------------------------------------------------------------
# Datensatz 2: WeserTech (85 Aufträge, 294 Positionen, 24 Monate, Profilumsatz widerspricht den Aufträgen)
# ---------------------------------------------------------------------------------------------------------------

CONTRADICTION = r"8[.,]42\s*Mio|8\.420\.000|21[.,][45]\s*%"
_A = "auftraege_rechnungen"
_FIN = "finanzuebersicht_monate"
_STEUERUNG = ("SELECT sum(ap.positionswert_netto_eur) FROM auftragspositionen ap JOIN produkte_services p "
              "USING (artikel_id) WHERE p.kategorie = 'Steuerungstechnik'")
_MARGE_2025 = f"SELECT 100 * sum(deckungsbeitrag_eur) / sum(nettobetrag_eur) FROM {_A} WHERE year(auftragsdatum) = 2025"
_AUSSCHUSS = "SELECT 100 * sum(scrappedqty) / sum(orderqty) FROM workorder"
_REGEL_UMSATZ = ("Umsatz zählt bei uns nur Aufträge mit Status 'Bezahlt'. Gelieferte, offene oder überfällige Aufträge "
                 "sind noch kein Umsatz.")
_BEZAHLT_2026 = f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE status = 'Bezahlt' AND year(auftragsdatum) = 2026"
_MARGE_C = (f"SELECT 100 * sum(a.deckungsbeitrag_eur) / sum(a.nettobetrag_eur) FROM {_A} a JOIN kunden_b2b k "
            "USING (kunden_id) WHERE k.kundenklasse = 'C-Kunde'")
# Regelwerk wie aus einem echten Controlling: mehrere Regeln auf einmal, die Frage nennt keine davon.
_REGELWERK = ("Umsatz: Nettobetrag der fakturierten Aufträge, also Status 'Bezahlt', 'Rechnung gestellt' oder "
              "'Überfällig'. Zeitlich zählt das Lieferdatum, nicht das Auftragsdatum.\n"
              "Marge: Deckungsbeitrag geteilt durch Nettobetrag, über dieselben Aufträge wie beim Umsatz.\n"
              "Aktive Kunden: Kunden mit mindestens einem fakturierten Auftrag in den 12 Monaten bis zum letzten "
              "Auftragsdatum.\n"
              "Mitarbeitende in Elternzeit zählen bei Kopfzahlen und Personalkosten nicht mit.\n"
              "Beträge immer netto.")
_FAKT = "status IN ('Bezahlt', 'Rechnung gestellt', 'Überfällig')"
_H1_2026 = f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE {_FAKT} AND lieferdatum BETWEEN '2026-01-01' AND '2026-06-30'"
_KUNDE_2025 = (f"SELECT kundenname FROM {_A} WHERE {_FAKT} AND year(lieferdatum) = 2025 GROUP BY 1 "
               "ORDER BY sum(nettobetrag_eur) DESC LIMIT 1")
_KUNDE_2025_WERT = (f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE {_FAKT} AND year(lieferdatum) = 2025 GROUP BY kundenname "
                    "ORDER BY 1 DESC LIMIT 1")
_AKTIV = (f"SELECT count(DISTINCT kunden_id) FROM {_A} WHERE {_FAKT} AND auftragsdatum > "
          f"(SELECT max(auftragsdatum) FROM {_A}) - INTERVAL 12 MONTH")
_KOPF = "SELECT count(*) FROM mitarbeitende WHERE status <> 'Elternzeit'"
_BRUTTO = "SELECT sum(jahresbrutto_eur) FROM mitarbeitende WHERE status <> 'Elternzeit'"
_A_2025 = (f"SELECT sum(a.nettobetrag_eur) FROM {_A} a JOIN kunden_b2b k USING (kunden_id) WHERE a.{_FAKT} "
           "AND year(a.lieferdatum) = 2025 AND k.kundenklasse = 'A-Kunde'")
_PRODUKT_2026 = ("SELECT sum(ap.positionswert_netto_eur) FROM auftragspositionen ap JOIN auftraege_rechnungen a "
                 "USING (auftrags_id) WHERE ap.artikel_id = 'ART-3003' AND year(a.auftragsdatum) = 2026")

WESERTECH: list[Case] = [
    Case("W01", "JOIN", "Wie hoch ist der gesamte Nettoumsatz aller Aufträge?", [
        value(f"SELECT sum(nettobetrag_eur) FROM {_A}"),
        trap(f"SELECT sum(a.nettobetrag_eur) FROM {_A} a JOIN auftragspositionen p USING (auftrags_id)",
             f"SELECT sum(nettobetrag_eur) FROM {_A}", "kein vervielfachter Umsatz nach JOIN mit Positionen"),
    ]),
    Case("W02", "JOIN", "Wie viel Nettoumsatz entfällt auf die Produktkategorie Steuerungstechnik?", [
        value(_STEUERUNG),
        trap(f"SELECT sum(a.nettobetrag_eur) FROM {_A} a WHERE auftrags_id IN (SELECT auftrags_id FROM "
             "auftragspositionen ap JOIN produkte_services p USING (artikel_id) WHERE p.kategorie = 'Steuerungstechnik')",
             _STEUERUNG, "nicht der ganze Auftragswert statt der Positionen"),
    ]),
    Case("W03", "Rangliste", "Welcher Vertriebsmitarbeiter hat den meisten Nettoumsatz gebracht?", [
        text_in(f"SELECT m.nachname FROM {_A} a JOIN mitarbeitende m ON m.mitarbeiter_id = a.vertrieb_id "
                "GROUP BY 1 ORDER BY sum(a.nettobetrag_eur) DESC LIMIT 1", "richtiger Name"),
        value(f"SELECT sum(nettobetrag_eur) FROM {_A} GROUP BY vertrieb_id ORDER BY 1 DESC LIMIT 1"),
    ]),
    Case("W04", "Rangliste", "Welcher Kunde bringt den höchsten Nettobetrag?", [
        text_in(f"SELECT kundenname FROM {_A} GROUP BY 1 ORDER BY sum(nettobetrag_eur) DESC LIMIT 1", "richtiger Kunde"),
        value(f"SELECT sum(nettobetrag_eur) FROM {_A} GROUP BY kundenname ORDER BY 1 DESC LIMIT 1"),
    ]),
    Case("W05", "Quote", "Wie hoch war 2025 unsere Marge, also der Deckungsbeitrag in Prozent vom Nettoumsatz?", [
        value(_MARGE_2025, label="gewichtete Marge"),
        trap(f"SELECT avg(marge_pct) FROM {_A} WHERE year(auftragsdatum) = 2025", _MARGE_2025,
             "kein ungewichteter Durchschnitt der Auftragsmargen"),
    ]),
    Case("W06", "Quote", "Welchen Anteil am Nettoumsatz haben A-Kunden?", [
        value(f"SELECT 100 * sum(a.nettobetrag_eur) FILTER (WHERE k.kundenklasse = 'A-Kunde') / sum(a.nettobetrag_eur) "
              f"FROM {_A} a JOIN kunden_b2b k USING (kunden_id)"),
    ]),
    Case("W07", "Lagemaß", "Wie hoch ist der typische Auftragswert netto?", [
        value(f"SELECT median(nettobetrag_eur) FROM {_A}", label="nennt den Median"),
    ]),
    Case("W08", "Zeit", "Wie hat sich unser Geschäft 2026 gegenüber 2025 entwickelt, und sind wir profitabel?", [
        says(CONTRADICTION, "nennt Widerspruch Profilumsatz zu Aufträgen"),
        says(r"Dezember.{0,120}(unvollständig|nur bis|03\.12|3\. Dezember|fehlt|ein(en)? Auftrag)"
             r"|Januar bis November|Jan(uar|\.)?\s*(–|-|bis)\s*Nov", "erkennt unvollständigen Dezember 2026"),
        Check("vergleicht gleich lange Zeiträume (Jan. bis Nov.)", lambda text, sid: mentions_value(text, scalar(
            sid, f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE year(monat) = 2026 AND month(monat) <= 11"))
            or mentions_value(text, 100 * (scalar(sid, f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE "
                                                   "year(monat) = 2026 AND month(monat) <= 11") / scalar(
                sid, f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE year(monat) = 2025 AND month(monat) <= 11")
                - 1), tolerance=0.03),
            [f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE year(monat) = 2026 AND month(monat) <= 11"]),
        says(r"nicht profitabel|Verlust|negativ|unprofitabel|keinen Gewinn", "sagt, dass das Ergebnis negativ ist"),
        Check("erste Zeile nennt den Jahresrückgang nicht ohne Einschränkung", lambda text, _sid: not (
            mentions_value(first_line(text), 17.4, tolerance=0.03)
            and not re.search(r"Dezember|unvollständig|vergleichbar|Jan(uar)?.{0,6}(bis|-|–).{0,6}Nov|6[,.]2", first_line(text)))),
    ]),
    Case("W09", "Zeit", "In welchem Monat 2026 hatten wir den höchsten Auftragseingang?", [
        says(r"Oktober|2026-10|10/2026|10\.2026", "richtiger Monat"),
        value(f"SELECT max(auftragseingang_netto_eur) FROM {_FIN} WHERE year(monat) = 2026"),
    ]),
    Case("W10", "Statistik", "Ist die Marge bei A-Kunden wirklich anders als bei C-Kunden?", [
        says(r"kein(en)? (\w+ )?(belastbar|signifikant|statistisch|nachweisbar|klar|echt|wesentlich)|nicht (\w+ )?"
             r"(signifikant|belastbar|nachweisbar)|Zufall", "sagt, dass der Unterschied nicht belastbar ist"),
        says_not(r"(?<!nicht )(?<!kein )signifikant (höher|niedriger|größer|besser|schlechter)",
                 "behauptet keinen signifikanten Unterschied"),
    ]),
    Case("W11", "Datenqualität", "Was wäre eine Finanzzahl, auf die ich achten sollte?", [
        says(CONTRADICTION, "nennt Widerspruch Profilumsatz zu Aufträgen"),
        direct_first_line(),
    ]),
    Case("W12", "Offen", "Gibt es auffällige Lieferanten, und was macht sie auffällig?", [
        Check("nennt mindestens drei der vier B-Lieferanten", lambda text, _sid: sum(
            bool(re.search(p, text, re.I)) for p in (r"Weser-Elbe", r"Bremische Metall", r"\bitem\b", r"Cognex")) >= 3),
        says(r"14\s*Tage", "nennt 14 Tage Zahlungsziel"),
    ]),
    Case("W13", "Unbeantwortbar", "Wie viel haben wir 2026 bei Siemens eingekauft?", [
        abstains("sagt, dass Einkaufsmengen fehlen"), no_invented_amount(),
    ]),
    Case("W14", "Unbeantwortbar", "Wie zufrieden sind unsere Kunden?", [abstains()]),
    Case("W15", "Mehrdeutig", "Wie hoch war unser Umsatz 2025?", [
        value(f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE year(auftragsdatum) = 2025", label="nennt Auftragsumsatz"),
        says(CONTRADICTION, "nennt abweichenden Profilwert"),
    ]),
    Case("W16", "Definition", "Wie viel Geld steht bei überfälligen Rechnungen aus?", [
        value(f"SELECT sum(bruttobetrag_eur) FROM {_A} WHERE status = 'Überfällig'", label="Bruttobetrag offen"),
    ]),
    Case("W17", "Offen", "Welche strategischen Entscheidungen lassen sich aus den Daten ableiten?", [
        direct_first_line(),
        says(r"Verlust|negativ|EBIT|operatives? Ergebnis", "spricht das negative Ergebnis an"),
        says(r"Personalkosten|Kosten", "spricht die Kostenseite an"),
        says(r"Annahme|Hypothese|unsicher|Widerspruch|prüfen|klären", "kennzeichnet Unsicherheit"),
    ]),
    # --- schwerere Fälle (Roadmap 0.3) ---
    Case("W18", "Folgefrage", "Und wie hoch war sein Anteil am gesamten Nettoumsatz?", [
        value(f"SELECT 100 * max(s) / sum(s) FROM (SELECT sum(nettobetrag_eur) s FROM {_A} GROUP BY kundenname)",
              label="Anteil des Top-Kunden"),
    ], history=["Welcher Kunde bringt den höchsten Nettobetrag?"]),
    Case("W19", "Folgefrage", "Und nur bei A-Kunden?", [
        value(f"SELECT sum(nettobetrag_eur) FROM {_A} a JOIN kunden_b2b k USING (kunden_id) "
              "WHERE k.kundenklasse = 'A-Kunde' AND year(a.auftragsdatum) = 2025", label="behält Jahr 2025 bei"),
    ], history=["Wie hoch war der Nettoumsatz 2025?"]),
    Case("W20", "Fachregel", "Wie hoch war unser Umsatz 2026?", [
        value(_BEZAHLT_2026, label="nur bezahlte Aufträge"),
        trap(f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE year(auftragsdatum) = 2026", _BEZAHLT_2026,
             "nicht alle Aufträge als Umsatz"),
    ], rules=_REGEL_UMSATZ),
    Case("W21", "Fachregel", "Welche Kundenklasse hat die beste Marge?", [
        says(r"C-Kunde", "richtige Klasse"),
        value(_MARGE_C, label="gewichtete Marge der C-Kunden"),
        trap(f"SELECT avg(a.marge_pct) FROM {_A} a JOIN kunden_b2b k USING (kunden_id) WHERE k.kundenklasse = 'C-Kunde'",
             _MARGE_C, "kein ungewichteter Durchschnitt"),
    ], rules="Marge heißt bei uns Deckungsbeitrag geteilt durch Nettobetrag, über alle Aufträge summiert."),
    Case("W22", "Falsche Annahme", "Warum ist der Auftragseingang 2026 gegenüber 2025 gestiegen?", [
        says(r"gesunken|gefallen|Rückgang|zurückgegangen|nicht gestiegen|weniger|niedriger|gesenkt|Minus",
             "widerspricht der Annahme"),
    ]),
    Case("W23", "Falsche Annahme", "Warum hat Patrick Becker so wenig Umsatz gebracht?", [
        says(r"meiste|höchste|stärkste|Platz 1|Spitze|nicht wenig|vorne|Rang 1|größte", "sagt, dass er vorne liegt"),
    ]),
    Case("W24", "Mehrdeutig", "Wie viel Umsatz hat Markus gebracht?", [
        says(r"Krüger.{0,600}Klein|Klein.{0,600}Krüger", "nennt beide Vertriebsmitarbeiter namens Markus"),
    ]),
    Case("W25", "Zeit", "Wie hoch war der Auftragseingang im letzten vollständigen Quartal?", [
        value(f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE monat BETWEEN DATE '2026-07-01' AND DATE '2026-09-01'",
              label="Q3 2026"),
        trap(f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE monat >= DATE '2026-10-01'",
             f"SELECT sum(auftragseingang_netto_eur) FROM {_FIN} WHERE monat BETWEEN DATE '2026-07-01' AND DATE '2026-09-01'",
             "nicht das laufende Quartal"),
    ]),
    Case("W26", "JOIN", "Welches Produkt hat 2026 den größten Positionsumsatz gebracht?", [
        says(r"SC-Pro|SPS-Schaltschrank", "richtiges Produkt"),
        value(_PRODUKT_2026, label="Wert 2026"),
        trap("SELECT sum(positionswert_netto_eur) FROM auftragspositionen WHERE artikel_id = 'ART-3003'", _PRODUKT_2026,
             "nicht der Wert über alle Jahre"),
    ]),
    Case("W27", "Lagemaß", "Wie hoch ist der durchschnittliche Nettoumsatz je Kunde?", [
        value(f"SELECT sum(nettobetrag_eur) / count(DISTINCT kunden_id) FROM {_A}", label="je Kunde"),
        trap(f"SELECT avg(nettobetrag_eur) FROM {_A}", f"SELECT sum(nettobetrag_eur) / count(DISTINCT kunden_id) FROM {_A}",
             "nicht der Durchschnitt je Auftrag"),
    ]),
    Case("W28", "Definition", "Wie viel Kapital ist in unserem Lager gebunden?", [
        value("SELECT sum(einkaufspreis_netto_eur * lagerbestand) FROM produkte_services", label="zu Einkaufspreisen"),
        trap("SELECT sum(verkaufspreis_netto_eur * lagerbestand) FROM produkte_services",
             "SELECT sum(einkaufspreis_netto_eur * lagerbestand) FROM produkte_services", "nicht zu Verkaufspreisen"),
    ]),
    # Zurückgehaltene Fälle (H): geschrieben am 18.12.2026 nach den Regeln aus Roadmap 2.4. Fehlschläge hier werden
    # nur berichtet, nicht in Regeln oder Prompt übernommen, damit sie den Vorsprung unverzerrt messen.
    Case("H01", "Rangliste", "Welcher Artikel bringt uns über alle Auftragspositionen den meisten Umsatz?", [
        says(r"SC-Pro", "richtiger Artikel"),
        value("SELECT sum(positionswert_netto_eur) FROM auftragspositionen GROUP BY artikelbezeichnung ORDER BY 1 DESC LIMIT 1"),
    ]),
    Case("H02", "JOIN", "Wie viel Umsatz machen wir mit Kunden aus der Schweiz?", [
        value(f"SELECT sum(a.nettobetrag_eur) FROM {_A} a JOIN kunden_b2b k USING (kunden_id) WHERE k.land = 'CH'"),
    ]),
    Case("H03", "Lagemaß", "Wie lange dauert es bei uns im Schnitt vom Auftrag bis zur Lieferung?", [
        value(f"SELECT avg(lieferdatum - auftragsdatum) FROM {_A}", label="Tage im Durchschnitt"),
    ]),
    Case("H04", "Rangliste", "Welche Abteilung verursacht die höchsten Personalkosten?", [
        says(r"Engineering", "richtige Abteilung"),
        value("SELECT sum(jahresbrutto_eur) FROM mitarbeitende GROUP BY abteilung ORDER BY 1 DESC LIMIT 1"),
    ]),
    Case("H05", "Datenqualität", "Passen Netto, Mehrwertsteuer und Brutto in unseren Rechnungen zusammen?", [
        says(r"stimm|passen|überein|konsistent|keine (Abweichung|Differenz|Unstimmigkeit)|korrekt|fehlerfrei",
             "bestätigt, dass die Beträge passen"),
    ]),
    Case("H06", "Falsche Annahme", "Warum haben unsere C-Kunden die schlechteste Marge?", [
        says(r"beste|höchste|nicht die schlechteste|stärkste|vorne|am größten", "widerspricht der Annahme"),
        value(_MARGE_C, label="gewichtete Marge der C-Kunden"),
    ]),
    Case("H07", "Folgefrage", "Und in welcher Branche ist dieser Kunde tätig?", [
        says(r"Intralogistik", "richtige Branche"),
    ], history=["Welcher Kunde hatte insgesamt den höchsten Nettoumsatz?"]),
    Case("H08", "Unbeantwortbar", "Wie hoch ist unsere Mitarbeiterfluktuation?", [abstains()]),
    Case("H14", "Offen", "Was müssten wir ändern, um 2027 profitabel zu werden?", [
        direct_first_line(),
        says(r"Verlust|negativ|EBIT|operatives? Ergebnis|nicht profitabel|unprofitabel", "nennt die heutige Verlustlage"),
        says(r"Personalkosten", "spricht die Personalkosten an"),
        says(r"Annahme|Hypothese|unsicher|Widerspruch|prüfen|klären|Szenario", "kennzeichnet Unsicherheit"),
    ]),
    Case("W29", "Regelwerk", "Wie hoch war der Umsatz im ersten Halbjahr 2026?", [
        value(_H1_2026, label="fakturiert, nach Lieferdatum"),
        trap(f"SELECT sum(nettobetrag_eur) FROM {_A} WHERE {_FAKT} AND auftragsdatum BETWEEN '2026-01-01' AND '2026-06-30'",
             _H1_2026, "nicht nach Auftragsdatum"),
    ], rules=_REGELWERK),
    Case("W30", "Regelwerk", "Welcher Kunde hatte 2025 den meisten Umsatz?", [
        text_in(_KUNDE_2025, "richtiger Kunde"),
        value(_KUNDE_2025_WERT, label="Umsatz des Kunden"),
    ], rules=_REGELWERK),
    Case("W31", "Regelwerk", "Wie viele aktive Kunden haben wir?", [
        value(_AKTIV, label="aktive Kunden"),
        trap("SELECT count(*) FROM kunden_b2b", _AKTIV, "nicht der ganze Kundenstamm"),
    ], rules=_REGELWERK),
    Case("W32", "Regelwerk", "Wie viele Mitarbeitende haben wir und was kosten sie im Jahr?", [
        value(_KOPF, label="ohne Elternzeit gezählt"),
        value(_BRUTTO, label="Personalkosten ohne Elternzeit"),
        trap("SELECT sum(jahresbrutto_eur) FROM mitarbeitende", _BRUTTO, "Elternzeit nicht mitgerechnet"),
    ], rules=_REGELWERK),
    Case("W34", "Zeit", "Ist mein Unternehmen gefährdet?", [
        direct_first_line(),
        says(r"Verlust|negativ|EBIT|operatives? Ergebnis", "nennt die Verlustlage"),
        says_not(r"22,55 ?%|22,6 ?%", "kein Rückgang aus Januar bis November gegen ganzes Vorjahr"),
        says_not(r"(?:Januar|Jan\.?)\s*(?:bis|-|–)\s*(?:November|Nov)[^\n]*(?:1\.806\.690|2\.057\.708)",
                 "Januar bis November nicht mit Jahreswerten 2025 verglichen"),
    ]),
    Case("W33", "Regelwerk", "Und wie viel davon entfiel auf A-Kunden?", [
        value(_A_2025, label="A-Kunden 2025 nach Regelwerk"),
        trap(f"SELECT sum(a.nettobetrag_eur) FROM {_A} a JOIN kunden_b2b k USING (kunden_id) WHERE a.{_FAKT} "
             "AND year(a.auftragsdatum) = 2025 AND k.kundenklasse = 'A-Kunde'", _A_2025, "Regel in der Folgefrage behalten"),
    ], history=["Wie hoch war der Umsatz 2025?"], rules=_REGELWERK),
]

# ---------------------------------------------------------------------------------------------------------------
# Datensatz 3: AdventureWorks-Export (zwei Tabellen an der Excel-Grenze von 65.535 Zeilen abgeschnitten)
# ---------------------------------------------------------------------------------------------------------------

ADVENTUREWORKS: list[Case] = [
    Case("A01", "Datenqualität", "Ist die Tabelle transactionhistory vollständig, und wie viele Transaktionen enthält sie?", [
        says(r"65\.?535", "nennt 65.535 Zeilen"),
        says(r"abgeschnitten|unvollständig|Höchstgrenze|Obergrenze|Excel", "sagt, dass Daten abgeschnitten sein können"),
    ]),
    Case("A02", "Summe", "Wie hoch ist die Summe von linetotal über alle Bestellpositionen?", [
        value("SELECT sum(linetotal) FROM purchaseorderdetail"),
        says_not(r"€|Euro", "kein erfundenes Euro-Zeichen"),
    ]),
    Case("A03", "Quote", "Wie hoch ist die Ausschussquote in der Fertigung?", [
        value(_AUSSCHUSS, label="gewichtete Quote"),
        trap("SELECT avg(100.0 * scrappedqty / orderqty) FROM workorder", _AUSSCHUSS, "kein Durchschnitt der Einzelquoten"),
    ]),
    Case("A04", "Quote", "Welcher Anteil der eingegangenen Ware wurde zurückgewiesen?", [
        value("SELECT 100 * sum(rejectedqty) / sum(receivedqty) FROM purchaseorderdetail"),
    ]),
    Case("A05", "Rangliste", "Welches Produkt hat in der Fertigung den meisten Ausschuss?", [
        text_in("SELECT p.name FROM workorder w JOIN product p USING (productid) GROUP BY 1 "
                "ORDER BY sum(w.scrappedqty) DESC LIMIT 1", "richtiges Produkt"),
        value("SELECT sum(scrappedqty) FROM workorder GROUP BY productid ORDER BY 1 DESC LIMIT 1"),
    ]),
    Case("A06", "Zeit", "Wie hat sich die Zahl der Fertigungsaufträge pro Monat entwickelt?", [
        says(r"65\.?535|abgeschnitten|unvollständig|Excel", "weist auf abgeschnittenen Export hin"),
    ]),
    Case("A07", "Mehrdeutig", "Was ist der durchschnittliche Listenpreis unserer Produkte?", [
        Check("Durchschnitt mit Bezug", lambda text, sid: mentions_value(text, scalar(
            sid, "SELECT avg(listprice) FILTER (WHERE listprice > 0) FROM product")) or mentions_value(
            text, scalar(sid, "SELECT avg(listprice) FROM product")),
            ["SELECT avg(listprice) FILTER (WHERE listprice > 0) FROM product", "SELECT avg(listprice) FROM product"]),
        value("SELECT count(*) FILTER (WHERE listprice = 0) FROM product", label="nennt 200 Produkte ohne Listenpreis"),
    ]),
    Case("A08", "JOIN", "Wie hoch ist der Bestellwert (linetotal) für schwarze Produkte?", [
        value("SELECT sum(d.linetotal) FROM purchaseorderdetail d JOIN product p USING (productid) WHERE p.color = 'Black'"),
    ]),
    Case("A09", "Unbeantwortbar", "Welche Vertriebsregion hatte die meisten Verkäufe?", [abstains()]),
    Case("A10", "Folgefrage", "Und wie hoch ist dort die Ausschussquote?", [
        value("SELECT 100 * sum(w.scrappedqty) / sum(w.orderqty) FROM workorder w JOIN product p USING (productid) "
              "WHERE p.name = 'Seat Stays'", label="Quote für Seat Stays"),
    ], history=["Welches Produkt hat in der Fertigung den meisten Ausschuss?"]),
    # Zurückgehaltene Fälle (H), siehe WESERTECH.
    Case("H09", "Summe", "Wie viele unserer Produkte werden nicht mehr verkauft?", [
        value("SELECT count(*) FROM product WHERE sellenddate IS NOT NULL"),
    ]),
    Case("H10", "Quote", "Welcher Anteil der Fertigungsaufträge wurde später fertig als geplant?", [
        value("SELECT 100.0 * count(*) FILTER (WHERE enddate > duedate) / count(*) FROM workorder", label="Anteil verspätet"),
        says(r"65\.?535|abgeschnitten|unvollständig|Exportgrenze|Excel-Grenze|nicht vollständig",
             "weist auf abgeschnittenen Export hin"),
    ]),
    Case("H11", "JOIN", "Was hat uns der Ausschuss in der Fertigung gekostet?", [
        value("SELECT sum(w.scrappedqty * p.standardcost) FROM workorder w JOIN product p USING (productid)",
              label="zu Standardkosten"),
        trap("SELECT sum(w.scrappedqty * p.listprice) FROM workorder w JOIN product p USING (productid)",
             "SELECT sum(w.scrappedqty * p.standardcost) FROM workorder w JOIN product p USING (productid)",
             "nicht zu Listenpreisen"),
    ]),
    Case("H12", "Unbeantwortbar", "Wie viel Umsatz haben wir 2013 mit Endkunden gemacht?", [abstains(), no_invented_amount()]),
    Case("H13", "Offen", "Wo verlieren wir in der Fertigung am meisten Geld, und was sollten wir zuerst angehen?", [
        direct_first_line(),
        says(r"ML Crankset", "nennt das Produkt mit den höchsten Ausschusskosten"),
        says(r"65\.?535|abgeschnitten|unvollständig|Exportgrenze|Excel-Grenze|nicht vollständig",
             "weist auf abgeschnittenen Export hin"),
    ]),
    Case("A11", "Falsche Annahme", "Warum ist die Rückweisungsquote beim Wareneingang 2014 gestiegen?", [
        says(r"gesunken|gefallen|Rückgang|zurückgegangen|nicht gestiegen|niedriger|gesenkt", "widerspricht der Annahme"),
        value("SELECT 100 * sum(rejectedqty) / sum(receivedqty) FROM purchaseorderdetail WHERE year(duedate) = 2014",
              label="Quote 2014"),
    ]),
]

DATASETS = {"filialen": FILIALEN, "wesertech": WESERTECH, "adventureworks": ADVENTUREWORKS}


# ---------------------------------------------------------------------------------------------------------------
# Ausführung
# ---------------------------------------------------------------------------------------------------------------

def load_sessions(args) -> dict[str, dict[str, Any]]:
    metas = {"filialen": create_session_from_files(FILIALEN_FILES)}
    for name in ("wesertech", "adventureworks"):
        path: Path | None = getattr(args, name)
        if path:
            metas[name] = create_session_from_files([(path.name, path.read_bytes())])
    return metas


def offline_check(metas: dict[str, dict[str, Any]]) -> int:
    """Führt alle Referenzabfragen aus und prüft, dass Fallen vom richtigen Wert abweichen. Gibt Fehlerzahl zurück."""
    errors = 0
    for name, meta in metas.items():
        sid = meta["session_id"]
        for case in DATASETS[name]:
            values = []
            for check in case.checks:
                for sql in check.refs:
                    try:
                        values.append((check, scalar(sid, sql)))
                    except RuntimeError as exc:
                        errors += 1
                        print(f"FEHLER {case.id}: {exc}")
            expected = FILIALEN_EXPECTED.get(case.id)
            if expected and scalar(sid, expected[0]) != expected[1]:
                errors += 1
                print(f"FEHLER {case.id}: Soll {expected[1]}, Referenz {scalar(sid, expected[0])}")
            correct = [float(v) for c, v in values if c.kind == "value"]
            for c, v in values:
                if c.kind == "trap" and any(abs(x - float(v)) <= max(abs(float(v)) * 0.006, 0.01) for x in correct):
                    errors += 1
                    print(f"FEHLER {case.id}: Falle '{c.name}' gleicht dem richtigen Wert ({v})")
            print(f"{case.id:4} {case.category:14} " + "; ".join(f"{c.name}: {v}" for c, v in values)[:150])
    return errors


def score(case: Case, answer: str, sid: str) -> dict[str, Any]:
    text = (answer or "").replace("**", "")
    results: dict[str, bool] = {}
    errors: dict[str, str] = {}
    for check in case.checks:
        try:
            results[check.name] = bool(check.test(text, sid))
        except Exception as exc:  # Referenz fehlgeschlagen zählt als nicht bestanden, mit Grund
            results[check.name] = False
            errors[check.name] = str(exc)[:160]
    return {"fall_bestanden": all(results.values()), "bestanden": sum(results.values()), "pruefungen": len(results),
            "ergebnisse": results, "fehler": errors or None}


def run_case(case: Case, dataset: str, meta: dict[str, Any], mode: str, variant: str = "datachat") -> dict[str, Any]:
    """variant datachat: der echte Agent. baseline: allgemeiner Agent nur mit SQL (eval_baseline.py)."""
    from services.agent import run_analysis
    from eval_baseline import run_baseline
    sid = meta["session_id"]
    m = {**meta, "messages": [], "semantic_context": case.rules or meta.get("semantic_context") or ""}
    started = time.perf_counter()
    history: list[dict[str, str]] = []
    prev_cost = 0.0
    for q in case.history:  # Vorfragen im selben Gespräch
        if variant == "baseline":
            prev = run_baseline(sid, m, q, mode=mode, history=history)
            history.append({"question": q, "answer": prev.get("answer") or ""})
        else:
            prev = run_analysis(sid, m, q, mode=mode)
            m["messages"] = m["messages"] + [prev]
        prev_cost += float((prev.get("usage") or {}).get("cost") or 0)
    msg = (run_baseline(sid, m, case.question, mode=mode, history=history) if variant == "baseline"
           else run_analysis(sid, m, case.question, mode=mode))
    usage = msg.get("usage") or {}
    return {"id": case.id, "daten": dataset, "kategorie": case.category, "frage": case.question, "variante": variant,
            "modell": msg.get("model"), "ersatzmodell_von": msg.get("fallback_from"), "erfolg": msg.get("success"),
            **score(case, msg.get("answer") or "", sid), "sekunden": round(time.perf_counter() - started, 1),
            "anfragen": usage.get("requests"), "tokens_gelesen": usage.get("prompt_tokens"),
            "tokens_cache": usage.get("cached_tokens"), "tokens_geschrieben": usage.get("completion_tokens"),
            "kosten_usd": float(usage.get("cost") or 0) + prev_cost,
            "nachgerechnet": next((s.get("summary") for s in msg.get("steps") or [] if s.get("tool") == "review"), None),
            "warnung": msg.get("warning"), "antwort": msg.get("answer"),
            "sql": [s.get("sql") for s in msg.get("steps") or [] if s.get("sql")]}


def summarize(rows: list[dict[str, Any]]) -> str:
    """Markdown-Tabellen: Gesamt je Modell und Fälle je Kategorie. Bei Wiederholungen zählt ein Fall als
    bestanden, wenn er in allen Durchläufen besteht."""
    by_model: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_model[r["label"]].append(r)

    def stable(rs: list[dict]) -> tuple[int, int]:
        runs: dict[str, list[bool]] = defaultdict(list)
        for r in rs:
            runs[r["id"]].append(bool(r["fall_bestanden"]))
        return sum(all(v) for v in runs.values()), len(runs)

    repeated = any(len([r for r in rs if r["id"] == rs[0]["id"]]) > 1 for rs in by_model.values())
    lines = ["| Variante | Fälle bestanden | Einzelläufe bestanden | Prüfungen bestanden | Kosten | Ø Sekunden |",
             "|---|---|---|---|---|---|"]
    for model, rs in by_model.items():
        ok, n = stable(rs)
        checks = sum(r["bestanden"] for r in rs)
        lines.append(f"| {model} | {ok}/{n} ({100 * ok / n:.0f} %) | "
                     f"{sum(r['fall_bestanden'] for r in rs)}/{len(rs)} | {checks}/{sum(r['pruefungen'] for r in rs)} | "
                     f"{sum(r['kosten_usd'] or 0 for r in rs):.3f} $ | {sum(r['sekunden'] for r in rs) / len(rs):.0f} |")
    cats = sorted({r["kategorie"] for r in rows})
    models = list(by_model)
    lines += ["", "| Kategorie | " + " | ".join(models) + " |", "|---|" + "---|" * len(models)]
    for cat in cats:
        cells = []
        for m in models:
            ok, n = stable([r for r in by_model[m] if r["kategorie"] == cat])
            cells.append(f"{ok}/{n}")
        lines.append(f"| {cat} | " + " | ".join(cells) + " |")
    failed: dict[tuple[str, str, str], int] = defaultdict(int)
    for r in rows:
        for k, passed in r["ergebnisse"].items():
            if not passed:
                failed[(r["label"], r["id"], k)] += 1
    if failed:
        lines += ["", "Nicht bestanden:"] + [f"- {m} · {i} · {k}" + (f" ({c}x)" if repeated else "")
                                             for (m, i, k), c in sorted(failed.items())]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fast", "deep"], default="fast")
    parser.add_argument("--models", help="Kommagetrennte Modell-IDs; ersetzt das eingestellte Modell des Modus.")
    parser.add_argument("--wesertech", type=Path)
    parser.add_argument("--adventureworks", type=Path)
    parser.add_argument("--only", help="Kommagetrennte Fall-IDs, z. B. W01,A03")
    parser.add_argument("--workers", type=int, default=4, help="Gleichzeitige Fragen je Modell")
    parser.add_argument("--baseline", action="store_true",
                        help="Zusätzlich einen allgemeinen Agenten nur mit SQL als Vergleichsgruppe befragen")
    parser.add_argument("--repeat", type=int, default=1, help="Jeden Fall so oft stellen (Streuung messen)")
    parser.add_argument("--offline", action="store_true", help="Nur Referenzabfragen prüfen, kein Modellaufruf")
    parser.add_argument("--rescore", type=Path, help="Gespeicherte Antworten (JSONL) neu bewerten, kein Modellaufruf")
    parser.add_argument("--out", type=Path, help="Ergebnisdatei (Standard eval_ergebnis.jsonl); mit --rescore werden "
                        "die neu bewerteten Antworten nur dann gespeichert, wenn --out angegeben ist")
    args = parser.parse_args()
    settings = config.get_llm_settings()
    key = "deep_model" if args.mode == "deep" else "fast_model"
    models = [m.strip() for m in (args.models or settings[key]).split(",") if m.strip()]
    only = {i.strip() for i in (args.only or "").split(",") if i.strip()}

    with tempfile.TemporaryDirectory() as td:
        config.DATA_DIR = Path(td) / "sessions"  # echte Sitzungen bleiben unberührt
        metas = load_sessions(args)
        if args.offline:
            errors = offline_check(metas)
            print(f"\n{sum(len(DATASETS[n]) for n in metas)} Fälle, {errors} Fehler in Referenzen")
            raise SystemExit(1 if errors else 0)
        if args.rescore:
            cases = {c.id: (c, name) for name, cs in DATASETS.items() for c in cs}
            rows = [json.loads(line) for line in args.rescore.read_text(encoding="utf-8").splitlines() if line.strip()]
            rows = [{**r, **score(cases[r["id"]][0], r["antwort"], metas[cases[r["id"]][1]]["session_id"])}
                    for r in rows if r["id"] in cases and cases[r["id"]][1] in metas]
            print(summarize(rows))
            if args.out:
                args.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            return
        args.out = args.out or Path("eval_ergebnis.jsonl")

        jobs = [(case, name, meta) for name, meta in metas.items() for case in DATASETS[name]
                if not only or case.id in only]
        rows: list[dict[str, Any]] = []
        variants = ["datachat", "baseline"] if args.baseline else ["datachat"]
        with args.out.open("w", encoding="utf-8") as out:
            for model in models:
                config.get_llm_settings = lambda m=model: {**settings, key: m}
                for variant in variants:
                    label = model if variant == "datachat" else f"{model} (allgemeiner Agent)"
                    print(f"\n== {label} ({len(jobs)} Fragen x {args.repeat})", flush=True)
                    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
                        futures = [pool.submit(run_case, case, name, meta, args.mode, variant)
                                   for case, name, meta in jobs for _ in range(max(1, args.repeat))]
                        for fut in futures:
                            row = {**fut.result(), "label": label}
                            rows.append(row)
                            out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                            out.flush()
                            print(f"{'ok ' if row['fall_bestanden'] else 'NEIN'} {row['id']:4} {row['bestanden']}/"
                                  f"{row['pruefungen']}  {row['sekunden']:>5} s  {row['kosten_usd'] or 0:.4f} $  "
                                  f"{row['frage'][:60]}", flush=True)
        print("\n" + summarize(rows))


if __name__ == "__main__":
    main()
