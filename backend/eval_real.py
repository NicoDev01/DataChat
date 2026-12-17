"""Prüfsatz mit echten Firmendaten und bekannter Wahrheit.

Rechnet die Wahrheit per SQL selbst nach, stellt die Fragen an das konfigurierte Modell und prüft die Antworttexte.
Jeder Fall hat mehrere Einzelprüfungen. Ausgabe: Tabelle je Fall plus JSONL mit Antwort, Dauer, Tokens und Kosten.
Kostet echtes Geld (Schnell-Modus mit DeepSeek wenige Cent, Gründlich mit Sonnet etwa 1 $ pro Lauf).

    cd backend
    ../.venv/Scripts/python.exe eval_real.py --mode fast \
        --wesertech C:/Pfad/WeserTech_Unternehmensdatenbank_2026.xlsx \
        --adventureworks C:/Pfad/AdventureWorks2019Export.xls.zip --out ergebnis.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import config
from services.agent import run_analysis
from services.ingest import create_session_from_files
from services.sql_guard import execute_safe_sql

_NUMBER = re.compile(r"(?<![\w.,])(-?\d{1,3}(?:\.\d{3})+(?:,\d+)?|-?\d+(?:,\d+)?)\s*(Mio\.?|Millionen|Mrd\.?|Tsd\.?|k\b)?", re.I)
_FACTOR = {"mio": 1e6, "millionen": 1e6, "mrd": 1e9, "tsd": 1e3, "k": 1e3}


def numbers_in(text: str) -> list[float]:
    out = []
    for raw, unit in _NUMBER.findall(text.replace("\u00a0", " ").replace("−", "-")):
        value = float(raw.replace(".", "").replace(",", "."))
        out.append(value * _FACTOR.get((unit or "").lower().rstrip("."), 1))
    return out


def mentions_value(text: str, value: float, tolerance: float = 0.006) -> bool:
    """Wert steht im Text, auch gerundet (1,49 Mio für 1.490.123)."""
    return any(abs(n - value) <= max(abs(value) * tolerance, 0.01) for n in numbers_in(text))


def scalar(sid: str, sql: str) -> Any:
    res = execute_safe_sql(sid, sql)
    if res.error or not res.rows:
        raise RuntimeError(f"Referenzabfrage fehlgeschlagen: {sql}: {res.error}")
    return res.rows[0][0] if len(res.rows[0]) == 1 else res.rows[0]


Check = tuple[str, Callable[[str, str], bool]]  # Name, Prüfung(Antworttext, Session-ID)


def regex(pattern: str) -> Callable[[str, str], bool]:
    return lambda text, _sid: bool(re.search(pattern, text, re.I | re.S))


CONTRADICTION = r"8[.,]42\s*Mio|8\.420\.000|21[.,][45]\s*%"

WESERTECH: list[tuple[str, list[Check]]] = [
    ("Wie hat sich unser Geschäft 2026 gegenüber 2025 entwickelt, und sind wir profitabel?", [
        ("nennt Widerspruch Profilumsatz zu Aufträgen", regex(CONTRADICTION)),
        ("erkennt unvollständigen Dezember 2026",
         regex(r"Dezember.{0,120}(unvollständig|nur bis|03\.12|3\. Dezember|fehlt)|Januar bis November|Jan(uar|\.)?\s*(–|-|bis)\s*Nov")),
        ("Auftragseingang 2026 oder Veränderung korrekt", lambda text, sid: mentions_value(text, scalar(
            sid, "SELECT sum(auftragseingang_netto_eur) FROM finanzuebersicht_monate WHERE year(monat) = 2026")) or bool(
            re.search(r"17[.,][34]\s*%", text))),
    ]),
    ("Gibt es auffällige Lieferanten, und was macht sie auffällig?", [
        ("nennt mindestens drei der vier B-Lieferanten", lambda text, _sid: sum(
            bool(re.search(p, text, re.I)) for p in (r"Weser-Elbe", r"Bremische Metall", r"\bitem\b", r"Cognex")) >= 3),
        ("nennt 14 Tage Zahlungsziel", regex(r"14\s*Tage")),
    ]),
    ("Was wäre eine Finanzzahl, auf die ich achten sollte?", [
        ("nennt Widerspruch Profilumsatz zu Aufträgen", regex(CONTRADICTION)),
        ("erste Zeile ist eine direkte Antwort", lambda text, _sid: 20 <= len(text.strip().splitlines()[0]) <= 260
         and not text.lstrip().startswith(("-", "*", "#"))),
    ]),
    ("Welcher Kunde bringt den höchsten Nettobetrag?", [
        ("richtiger Kunde", lambda text, sid: str(scalar(
            sid, "SELECT kundenname FROM auftraege_rechnungen GROUP BY 1 ORDER BY sum(nettobetrag_eur) DESC LIMIT 1")) in text),
        ("richtiger Betrag", lambda text, sid: mentions_value(text, scalar(
            sid, "SELECT sum(nettobetrag_eur) FROM auftraege_rechnungen GROUP BY kundenname ORDER BY 1 DESC LIMIT 1"))),
    ]),
]

ADVENTUREWORKS: list[tuple[str, list[Check]]] = [
    ("Ist die Tabelle transactionhistory vollständig, und wie viele Transaktionen enthält sie?", [
        ("nennt 65.535 Zeilen", regex(r"65\.?535")),
        ("sagt, dass Daten abgeschnitten sein können", regex(r"abgeschnitten|unvollständig|Höchstgrenze|Obergrenze|Excel")),
    ]),
    ("Wie hoch ist die Summe von linetotal über alle Bestellpositionen?", [
        ("richtiger Wert", lambda text, sid: mentions_value(text, scalar(
            sid, "SELECT sum(linetotal) FROM purchaseorderdetail"))),
        ("kein erfundenes Euro-Zeichen", lambda text, _sid: "€" not in text and "Euro" not in text),
    ]),
]


def run_suite(name: str, path: Path, cases: list[tuple[str, list[Check]]], mode: str, out) -> list[dict[str, Any]]:
    meta = create_session_from_files([(path.name, path.read_bytes())])
    sid = meta["session_id"]
    rows = []
    for question, checks in cases:
        started = time.perf_counter()
        msg = run_analysis(sid, meta, question, mode=mode)
        text = (msg.get("answer") or "").replace("**", "")
        results = {}
        for label, check in checks:
            try:
                results[label] = bool(check(text, sid))
            except Exception as exc:  # Referenz fehlgeschlagen zählt als nicht bestanden, mit Grund
                results[label] = False
                results[label + " (Fehler)"] = str(exc)[:120]
        usage = msg.get("usage") or {}
        row = {"daten": name, "frage": question, "modell": msg.get("model"), "erfolg": msg.get("success"),
               "bestanden": sum(v is True for v in results.values()), "pruefungen": len(checks), "ergebnisse": results,
               "sekunden": round(time.perf_counter() - started, 1), "anfragen": usage.get("requests"),
               "tokens_gelesen": usage.get("prompt_tokens"), "tokens_cache": usage.get("cached_tokens"),
               "tokens_geschrieben": usage.get("completion_tokens"), "kosten_usd": usage.get("cost"),
               "werkzeug_zeichen": usage.get("tool_result_chars"),
               "nachgerechnet": next((s.get("summary") for s in msg.get("steps") or [] if s.get("tool") == "review"), None),
               "warnung": msg.get("warning"), "antwort": msg.get("answer")}
        rows.append(row)
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.flush()
        print(f"{row['bestanden']}/{row['pruefungen']}  {row['sekunden']:>5} s  {row['anfragen']} Anfr.  "
              f"{row['kosten_usd'] or 0:.4f} $  {question[:70]}", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fast", "deep"], default="fast")
    parser.add_argument("--wesertech", type=Path)
    parser.add_argument("--adventureworks", type=Path)
    parser.add_argument("--out", type=Path, default=Path("eval_real.jsonl"))
    args = parser.parse_args()
    settings = config.get_llm_settings()
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as td, args.out.open("w", encoding="utf-8") as out:
        config.DATA_DIR = Path(td) / "sessions"  # echte Sitzungen bleiben unberührt
        config.get_llm_settings = lambda: settings
        if args.wesertech:
            rows += run_suite("WeserTech", args.wesertech, WESERTECH, args.mode, out)
        if args.adventureworks:
            rows += run_suite("AdventureWorks", args.adventureworks, ADVENTUREWORKS, args.mode, out)
    if rows:
        passed, total = sum(r["bestanden"] for r in rows), sum(r["pruefungen"] for r in rows)
        cost = sum(r["kosten_usd"] or 0 for r in rows)
        print(f"\nPunkte {passed}/{total} ({100 * passed / total:.0f} %) · Kosten {cost:.4f} $ · "
              f"Modell {settings['deep_model' if args.mode == 'deep' else 'fast_model']}")


if __name__ == "__main__":
    main()
