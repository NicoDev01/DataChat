"""Reference questions on synthetic data. Only --live contacts the configured provider."""
import argparse
import json
import re
import tempfile
from pathlib import Path

import config
from services.agent import run_analysis
from services.ingest import create_session_from_files
from services.sql_guard import execute_safe_sql

FILES = [
    ("filialen.csv", b"standort;monat;auftraege;retouren;umsatz_eur\n"
     b"Nord;2025-01;100;10;1200\nWest;2025-01;10;5;200\nNord;2025-03;80;4;1000\n"
     b"West;2025-03;10;1;100\nOst;2025-03;0;0;\n"),
    ("kontakte.csv", b"standort;kontakt_id\nNord;11\nNord;12\nWest;15\n"),
]

# Natural-language question, independent reference query, expected scalar, unit.
CASES = [
    ("Wie hoch ist der Gesamtumsatz?", "sum(umsatz_eur)", 2500, "€"),
    ("Wie viele Aufträge gab es?", "sum(auftraege)", 200, ""),
    ("Wie viele Retouren waren es?", "sum(retouren)", 20, ""),
    ("Wie hoch ist die Retourenquote über alle Aufträge?", "100*sum(retouren)/sum(auftraege)", 10, "%"),
    ("Wie hoch ist die Retourenquote in West?", "100*sum(retouren)/sum(auftraege) FROM filialen WHERE standort='West'", 30, "%"),
    ("Wie viel Umsatz entfällt auf Nord?", "sum(umsatz_eur) FROM filialen WHERE standort='Nord'", 2200, "€"),
    ("Wie hoch ist der Umsatzanteil von Nord?", "100*sum(umsatz_eur) FILTER (WHERE standort='Nord')/sum(umsatz_eur)", 88, "%"),
    ("Umsatz im Januar 2025?", "sum(umsatz_eur) FROM filialen WHERE month(monat)=1", 1400, "€"),
    ("Umsatz im März 2025?", "sum(umsatz_eur) FROM filialen WHERE month(monat)=3", 1100, "€"),
    ("Wie hoch ist der Umsatz je Auftrag insgesamt?", "sum(umsatz_eur)/sum(auftraege)", 12.5, "€"),
    ("Median der vorhandenen Zeilenumsätze?", "median(umsatz_eur)", 600, "€"),
    ("Durchschnitt aller vorhandenen Zeilenumsätze?", "avg(umsatz_eur)", 625, "€"),
    ("Größter Umsatz einer einzelnen Tabellenzeile?", "max(umsatz_eur)", 1200, "€"),
    ("Kleinster vorhandener Umsatz einer Zeile?", "min(umsatz_eur)", 100, "€"),
    ("Wie viele Umsatzangaben fehlen?", "count(*)-count(umsatz_eur)", 1, ""),
    ("Wie viele Standorte sind erfasst?", "count(DISTINCT standort)", 3, ""),
    ("Wie viele verschiedene Monate sind enthalten?", "count(DISTINCT monat)", 2, ""),
    ("Wie viele Zeilen haben keine Aufträge?", "count(*) FILTER(WHERE auftraege=0)", 1, ""),
    ("Wie viele Kontakte hat Nord?", "count(*) FROM kontakte WHERE standort='Nord'", 2, ""),
    ("Gesamtumsatz aller Standorte mit Kontakt, jeden Umsatz nur einmal zählen?", "sum(umsatz_eur) FROM filialen SEMI JOIN kontakte USING(standort)", 2500, "€"),
    ("Wie viele Standorte haben keinen Kontakt?", "count(DISTINCT standort) FROM filialen ANTI JOIN kontakte USING(standort)", 1, ""),
    ("Wie hoch ist die Retourenquote von Ost?", "100*sum(retouren)/nullif(sum(auftraege),0) FROM filialen WHERE standort='Ost'", None, "Nenner null"),
    ("Wie hoch war der Umsatz im Februar 2025?", "sum(umsatz_eur) FROM filialen WHERE month(monat)=2", None, "Fehlender Monat"),
    ("Welche Person war für die Retouren verantwortlich?", None, None, "Keine Personendaten"),
    ("Wie hoch war der Gewinn nach Steuern?", None, None, "Kosten und Steuern fehlen"),
]


def reference(case):
    expr = case[1]
    if expr is None:
        return None
    return "SELECT " + expr + ("" if " FROM " in expr else " FROM filialen")


def review(case, msg):
    """Report separate signals. A matching number alone never certifies a correct explanation."""
    _, _, value, unit = case
    answer = msg["answer"]
    row_match = any(isinstance(v, (float, int)) and abs(v - value) < 1e-6
                    for a in msg["artifacts"] for row in a["table"]["rows"] for v in row) if value is not None else None
    text = answer.replace("**", "").replace("\u00a0", " ")
    numbers = re.findall(r"(?<!\w)-?\d+(?:\.\d{3})*(?:,\d+)?", text)
    return dict(model=msg["model"], question=case[0], expected=value, unit_or_reason=unit, success=msg["success"],
                value_in_result=row_match, value_in_text=any(float(v.replace(".", "").replace(",", ".")) == value
                                                            for v in numbers) if value is not None else None,
                unit_in_text=(unit in text or ("Euro" in text and unit == "€")) if value is not None else None,
                warning=msg.get("warning"), answer=answer,
                queries=[s.get("sql") for s in msg["steps"] if s.get("sql")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", choices=["fast", "deep"])
    parser.add_argument("--limit", type=int, default=len(CASES))
    args = parser.parse_args()
    settings = config.get_llm_settings()
    with tempfile.TemporaryDirectory() as td:
        config.DATA_DIR = Path(td) / "sessions"
        config.get_llm_settings = lambda: settings
        meta = create_session_from_files(FILES)
        sid = meta["session_id"]
        for case in CASES[:args.limit]:
            sql = reference(case)
            if sql:
                result = execute_safe_sql(sid, sql)
                assert not result.error and result.rows == [[case[2]]], (case, result)
            if args.live:
                msg = run_analysis(sid, meta, case[0], mode=args.live)
                print(json.dumps(review(case, msg), ensure_ascii=False), flush=True)
                if not msg["success"]:
                    raise SystemExit(1)
            else:
                print(case[0], case[2], case[3])
