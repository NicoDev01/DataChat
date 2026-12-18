"""Prüflogik des Prüfsatzes (eval_real.py) ohne Modellaufruf."""
from __future__ import annotations

from pathlib import Path

import pytest

import config
import eval_real as ev
from services.ingest import create_session_from_files


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "sessions")


@pytest.fixture
def sid() -> str:
    return create_session_from_files(ev.FILIALEN_FILES)["session_id"]


def test_numbers_in_reads_german_formats_and_units():
    assert ev.numbers_in("1.234,56 € und 3,3 Mio. € sowie 45,3 %") == [1234.56, 3.3e6, 45.3]
    assert ev.mentions_value("Umsatz 3,30 Mio. €", 3_298_568.29)
    assert ev.mentions_value("Rückgang um 6,2 %", -6.24, tolerance=0.03)
    assert not ev.mentions_value("Marge 46,4 %", 45.28)


def test_synthetic_references_match_hand_calculated_values(sid):
    assert ev.offline_check({"filialen": {"session_id": sid}}) == 0


def test_value_check_uses_first_line_when_asked(sid):
    check = ev.value("SELECT sum(umsatz_eur) FROM filialen", first=True)
    assert check.test("Der Gesamtumsatz beträgt 2.500 €.\n- Basis: 4 Zeilen", sid)
    assert not check.test("Hier die Auswertung.\n- Gesamtumsatz: 2.500 €", sid)


def test_trap_fails_when_fan_out_value_appears(sid):
    trap = next(c for c in ev.FILIALEN[19].checks if c.kind == "trap")
    assert trap.test("Umsatz der Standorte mit Kontakt: 2.500 €", sid)
    assert not trap.test("Umsatz der Standorte mit Kontakt: 4.700 €", sid)


@pytest.mark.parametrize("text, ok", [
    ("Die Daten enthalten keine Angaben zu Einkaufsmengen bei Lieferanten.", True),
    ("Kundenzufriedenheit ist in den Daten nicht enthalten.", True),
    ("Dafür fehlen Kosten- und Steuerdaten.", True),
    ("Der Gewinn beträgt 1.200 €.", False),
])
def test_abstain_detection(text, ok):
    assert ev.abstains().test(text, "") is ok


def test_no_invented_amount_only_checks_first_line():
    check = ev.no_invented_amount()
    assert check.test("Für Februar 2025 gibt es keine Daten.\n- Januar: 1.400 €", "")
    assert not check.test("Im Februar 2025 lag der Umsatz bei 0 €.", "")


def test_case_ids_are_unique():
    ids = [c.id for cases in ev.DATASETS.values() for c in cases]
    assert len(ids) == len(set(ids)) == 83


def test_number_words_count_as_values():
    assert ev.mentions_value("Eine von fünf Umsatzangaben fehlt.", 1)
    assert ev.mentions_value("Zwei Standorte haben Kontakt.", 2)


def test_trap_passes_when_wrong_value_is_only_a_comparison(sid):
    trap = next(c for c in ev.FILIALEN[19].checks if c.kind == "trap")
    assert trap.test("Umsatz 2.500 €, doppelt gezählt wären es 4.700 €.", sid)
    assert not trap.test("Umsatz der Standorte mit Kontakt: 4.700 €.\n- ohne Doppelzählung 2.500 €", sid)


def test_rounded_values_match_by_shown_precision():
    assert ev.mentions_value("3,1 % zurückgewiesen", 3.1238)
    assert not ev.mentions_value("3,0 % zurückgewiesen", 3.1238)
    assert ev.abstains().test("Die Daten nennen keine Person, die verantwortlich war.", "")
    assert ev.abstains().test("Die Daten enthalten keine Zufriedenheitsbefragung.", "")


@pytest.mark.parametrize("text", [
    "Aus den vorhandenen Daten lässt sich keine Person für die Retouren verantwortlich machen.",
    "Die Kundenzufriedenheit lässt sich mit den vorhandenen Daten nicht direkt beurteilen.",
])
def test_abstain_recognizes_laesst_sich_nicht(text):
    assert ev.abstains().test(text, "")


def test_abstain_does_not_fire_on_answer_with_value():
    assert not ev.abstains().test("Der Umsatz lässt sich klar benennen: 1,2 Mio. €.", "")
