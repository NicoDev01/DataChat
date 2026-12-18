"""Umfassende Testsuite für DataChat v2 Backend (DuckDB, Ingestion, SQL-Guard, Agent, API)."""
from __future__ import annotations

import io
import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import config
import main
from services import chart as chart_service
from services.agent import run_analysis, stream_analysis
from services.ingest import create_demo_session, create_session_from_files, ingest_files_into_session
from services.sql_guard import execute_safe_sql, validate_sql
from services.storage import delete_session, load_meta


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Nutzt pro Test ein sauberes temporäres Session-Verzeichnis."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "sessions")
    yield


# ---------------------------------------------------------------------------
# 1. Verlustfreie Daten-Ingestion (alle Formate, >500 Zeilen!)
# ---------------------------------------------------------------------------

def test_csv_lossless_over_500_rows_and_german_formatting():
    # 1.200 Zeilen mit deutschen Währungen, Semikolon und deutschem Datum
    lines = ["id;Bestelldatum;Kunde;Umsatz Betrag;Kategorie"]
    for i in range(1, 1201):
        day = (i % 28) + 1
        month = (i % 12) + 1
        betrag = f"€ 1.{i % 9}50,50" if i % 2 == 0 else "100,00 EUR"
        lines.append(f"{i};{day:02d}.{month:02d}.2025;Kunde {i % 10};{betrag};Cat_{i % 3}")
    raw = "\n".join(lines).encode("utf-8")

    meta = create_session_from_files([("verkäufe_2025.csv", raw)])
    sid = meta["session_id"]
    assert meta["table_count"] == 1
    assert meta["row_count"] == 1200  # KEIN 500-Zeilen-Truncate!

    tbl = meta["table_names"][0]
    res = execute_safe_sql(sid, f'SELECT COUNT(*) AS n, SUM(umsatz_betrag) AS total, MIN(bestelldatum) AS dmin FROM "{tbl}"')
    assert res.error is None
    assert res.rows[0][0] == 1200
    assert res.rows[0][1] > 500_000  # Echte numerische Summe!
    assert str(res.rows[0][2]).startswith("2025-01-01")  # Echtes DATE!


def test_excel_multisheet_and_join_inference():
    buf = io.BytesIO()
    df_kunden = pd.DataFrame(
        {"id": [1, 2, 3], "name": ["Alpha GmbH", "Beta AG", "Gamma KG"], "region": ["Nord", "Süd", "West"]}
    )
    df_orders = pd.DataFrame(
        {"id": [10, 11, 12, 13], "kunden_id": [1, 1, 2, 3], "betrag": [150.0, 250.0, 400.0, 90.0]}
    )
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df_kunden.to_excel(writer, sheet_name="Kunden", index=False)
        df_orders.to_excel(writer, sheet_name="Bestellungen", index=False)

    meta = create_session_from_files([("erp_export.xlsx", buf.getvalue())])
    assert set(meta["table_names"]) == {"kunden", "bestellungen"}
    assert meta["row_count"] == 7
    rels = meta["profile"]["relationships"]
    assert any(r["from_table"] == "bestellungen" and r["to_table"] == "kunden" for r in rels)


def test_sqlite_lossless_over_500_rows_with_spaces_and_fks(tmp_path: Path):
    db_file = tmp_path / "source.sqlite"
    sconn = sqlite3.connect(str(db_file))
    sconn.execute("PRAGMA foreign_keys = ON")
    sconn.execute('CREATE TABLE "Customer List" (id INTEGER PRIMARY KEY, "Full Name" TEXT)')
    sconn.execute(
        'CREATE TABLE "Order Details" (id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, '
        'FOREIGN KEY(customer_id) REFERENCES "Customer List"(id))'
    )
    sconn.executemany('INSERT INTO "Customer List" VALUES (?, ?)', [(i, f"Cust {i}") for i in range(1, 21)])
    sconn.executemany(
        'INSERT INTO "Order Details" VALUES (?, ?, ?)',
        [(i, (i % 20) + 1, float(i * 2)) for i in range(1, 801)],
    )
    sconn.commit()
    sconn.close()

    meta = create_session_from_files([("northwind_mini.db", db_file.read_bytes())])
    assert set(meta["table_names"]) == {"customer_list", "order_details"}
    assert meta["row_count"] == 820  # Alle 800 + 20 Zeilen!

    res = execute_safe_sql(
        meta["session_id"],
        "SELECT c.full_name, COUNT(*) AS cnt, MEDIAN(o.amount) AS med "
        "FROM order_details o JOIN customer_list c ON o.customer_id = c.id "
        "GROUP BY c.full_name ORDER BY cnt DESC LIMIT 5",
    )
    assert res.error is None
    assert len(res.rows) == 5
    assert sum(r[1] for r in res.rows) == 200  # 800 / 20 = 40 pro Kunde * 5 = 200


def test_sql_dump_json_parquet_and_append_files(tmp_path: Path):
    # 1. SQL-Dump (MySQL-Stil)
    sql_dump = b"""
    CREATE TABLE `produkte` (
      `id` INT(11) NOT NULL AUTO_INCREMENT,
      `name` VARCHAR(100),
      `preis` DECIMAL(10,2),
      PRIMARY KEY (`id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    INSERT INTO `produkte` VALUES (1, 'Tisch', 199.99), (2, 'Stuhl', 89.50);
    """
    meta = create_session_from_files([("shop.sql", sql_dump)])
    sid = meta["session_id"]
    assert "produkte" in meta["table_names"]

    # 2. JSON-Datei zur selben Session hinzufügen (Multi-File!)
    json_bytes = json.dumps(
        [{"produkt_id": 1, "menge": 3}, {"produkt_id": 2, "menge": 5}]
    ).encode("utf-8")
    meta2 = ingest_files_into_session(sid, [("verkauf.json", json_bytes)])
    assert set(meta2["table_names"]) == {"produkte", "verkauf"}

    # 3. Parquet-Datei hinzufügen
    pq_path = tmp_path / "lager.parquet"
    pd.DataFrame({"produkt_id": [1, 2], "bestand": [12, 45]}).to_parquet(pq_path, index=False) if False else None
    # Erzeuge Parquet direkt über DuckDB (kein pyarrow nötig!)
    import duckdb
    con = duckdb.connect(":memory:")
    con.execute(f"COPY (SELECT 1 AS produkt_id, 12 AS bestand UNION ALL SELECT 2, 45) TO '{pq_path.as_posix()}' (FORMAT PARQUET)")
    con.close()
    meta3 = ingest_files_into_session(sid, [("lager.parquet", pq_path.read_bytes())])
    assert set(meta3["table_names"]) == {"produkte", "verkauf", "lager"}

    res = execute_safe_sql(
        sid,
        "SELECT p.name, v.menge * p.preis AS umsatz, l.bestand "
        "FROM produkte p JOIN verkauf v ON p.id = v.produkt_id JOIN lager l ON p.id = l.produkt_id "
        "ORDER BY umsatz DESC",
    )
    assert res.error is None
    assert len(res.rows) == 2
    assert res.rows[0][0] == "Tisch"


# ---------------------------------------------------------------------------
# 2. SQL-Guard & Sandbox-Sicherheit
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_sql",
    [
        "DROP TABLE kunden",
        "DELETE FROM kunden WHERE id = 1",
        "INSERT INTO kunden VALUES (999, 'X', 'Privat', 'Nord', 'HH', '2025-01-01')",
        "UPDATE kunden SET region = 'X'",
        "SELECT 1; DROP TABLE kunden",
        "COPY kunden TO '/tmp/out.csv'",
        "ATTACH '/tmp/evil.db' AS evil",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM 'C:/Windows/win.ini'",
        "SELECT getenv('GEMINI_API_KEY')",
        "PRAGMA database_list",
    ],
)
def test_sql_guard_blocks_unsafe_queries(bad_sql: str):
    with pytest.raises(ValueError):
        validate_sql(bad_sql)


def test_duckdb_analytical_functions_work_natively():
    meta = create_demo_session()
    sid = meta["session_id"]
    sql = """
    WITH pos AS (
        SELECT b.id AS bestellung_id,
               DATE_TRUNC('month', b.bestelldatum) AS monat,
               SUM(bp.menge * bp.einzelpreis * (1 - bp.rabatt_anteil)) AS wert
        FROM bestellungen b
        JOIN bestellpositionen bp ON bp.bestellung_id = b.id
        WHERE b.status = 'abgeschlossen'
        GROUP BY b.id, monat
    )
    SELECT STRFTIME(monat, '%Y-%m') AS monat,
           COUNT(*) AS anzahl,
           ROUND(MEDIAN(wert), 2) AS median_wert,
           ROUND(STDDEV_SAMP(wert), 2) AS std_wert,
           ROUND(QUANTILE_CONT(wert, 0.9), 2) AS p90_wert
    FROM pos
    GROUP BY monat
    ORDER BY monat
    LIMIT 12
    """
    res = execute_safe_sql(sid, sql)
    assert res.error is None
    assert len(res.rows) == 12
    assert res.rows[0][2] > 0


# ---------------------------------------------------------------------------
# 3. Chart-Erkennung
# ---------------------------------------------------------------------------

def test_chart_detection_variants():
    # KPI
    c_kpi = chart_service.detect(["gesamtumsatz", "anzahl"], [[125400.5, 42]])
    assert c_kpi["type"] == "kpi"
    assert len(c_kpi["kpis"]) == 2

    # Zeitreihe -> Area/Line
    c_time = chart_service.detect(
        ["monat", "umsatz"],
        [["2025-01", 100], ["2025-02", 140], ["2025-03", 180], ["2025-04", 210]],
    )
    assert c_time["type"] in ("area", "line")

    # Scatter (2 numerische Spalten)
    c_scat = chart_service.detect(["preis", "menge"], [[10, 50], [20, 35], [40, 12]])
    assert c_scat["type"] == "scatter"

    # Negative Werte verhindern Pie
    c_neg = chart_service.detect(["kategorie", "delta"], [["A", 10], ["B", -5], ["C", 20]])
    assert c_neg["type"] == "bar"
    assert "pie" not in c_neg["available_types"]


# ---------------------------------------------------------------------------
# 4. Agentic Tool-Loop mit Self-Correction & Streaming (gemockte Gemini API)
# ---------------------------------------------------------------------------

class _FakeInteractionsClient:
    """Simuliert Gemini Interactions API (inspect_column -> Fehler-SQL -> Fix-SQL -> Finale Antwort)."""

    def __init__(self):
        self.turn = 0
        self.calls = []
        self.interactions = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        self.turn += 1

        if self.turn == 1:
            # Runde 1: Agent prüft Spaltenwerte per inspect_column
            return iter(
                [
                    SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_1")),
                    SimpleNamespace(
                        event_type="step.start",
                        step=SimpleNamespace(
                            type="function_call",
                            id="call_1",
                            name="inspect_column",
                            arguments={"table": "bestellungen", "column": "status"},
                        ),
                    ),
                    SimpleNamespace(event_type="interaction.completed", interaction=SimpleNamespace(id="int_1", steps=[])),
                ]
            )
        if self.turn == 2:
            # Runde 2: Agent sendet absichtlich fehlerhafte SQL -> muss Self-Correction auslösen
            return iter(
                [
                    SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_2")),
                    SimpleNamespace(
                        event_type="step.start",
                        step=SimpleNamespace(
                            type="function_call",
                            id="call_2",
                            name="run_sql",
                            arguments={
                                "sql": "SELECT nicht_vorhandene_spalte FROM bestellungen",
                                "purpose": "Erster Versuch",
                            },
                        ),
                    ),
                    SimpleNamespace(event_type="interaction.completed", interaction=SimpleNamespace(id="int_2", steps=[])),
                ]
            )
        if self.turn == 3:
            # Runde 3: Agent korrigiert SQL
            return iter(
                [
                    SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_3")),
                    SimpleNamespace(
                        event_type="step.start",
                        step=SimpleNamespace(
                            type="function_call",
                            id="call_3",
                            name="run_sql",
                            arguments={
                                "sql": "SELECT status, COUNT(*) AS anzahl FROM bestellungen GROUP BY status ORDER BY anzahl DESC",
                                "purpose": "Bestellungen nach Status zählen",
                                "is_final": True,
                            },
                        ),
                    ),
                    SimpleNamespace(event_type="interaction.completed", interaction=SimpleNamespace(id="int_3", steps=[])),
                ]
            )
        # Runde 4: Finale gestreamte Antwort + Chart-Hinweis + Follow-ups
        text = (
            "Die meisten Bestellungen sind **abgeschlossen**. "
            "Retouren und Stornos machen nur einen kleinen Teil aus.\n"
            "---CHART:bar---\n"
            "---FOLLOWUPS---\n"
            '["Welche Produkte werden am häufigsten retourniert?", "Wie verteilt sich der Status nach Kanal?"]'
        )
        chunks = [text[i : i + 18] for i in range(0, len(text), 18)]
        events = [SimpleNamespace(event_type="interaction.created", interaction=SimpleNamespace(id="int_4"))]
        for ch in chunks:
            events.append(
                SimpleNamespace(
                    event_type="step.delta",
                    delta=SimpleNamespace(type="text", text=ch),
                )
            )
        events.append(SimpleNamespace(event_type="interaction.completed", interaction=SimpleNamespace(id="int_4", steps=[])))
        return iter(events)


def test_agent_tool_loop_self_correction_and_streaming():
    meta = create_demo_session()
    fake = _FakeInteractionsClient()

    events = list(stream_analysis(meta["session_id"], meta, "Wie verteilen sich die Bestellungen nach Status?", client=fake))
    event_types = [e["type"] for e in events]

    assert "tool_step" in event_types
    assert "result_data" in event_types
    assert "answer_delta" in event_types
    assert event_types[-1] == "done"

    # Marker dürfen im gestreamten Text niemals auftauchen
    streamed = "".join(e["text"] for e in events if e["type"] == "answer_delta")
    assert "---FOLLOWUPS---" not in streamed
    assert "---CHART:" not in streamed

    done_msg = events[-1]["message"]
    assert done_msg["success"] is True
    assert done_msg["chart"]["type"] == "bar"
    assert len(done_msg["followups"]) == 2
    assert len(done_msg["steps"]) == 3  # inspect + fehler-SQL + korrigierte SQL
    assert done_msg["steps"][1]["ok"] is False
    assert done_msg["steps"][2]["ok"] is True

    # Verify chaining via previous_interaction_id
    assert fake.calls[1]["previous_interaction_id"] == "int_1"
    assert fake.calls[2]["previous_interaction_id"] == "int_2"
    assert fake.calls[3]["previous_interaction_id"] == "int_3"


# ---------------------------------------------------------------------------
# 5. FastAPI HTTP Integration Tests
# ---------------------------------------------------------------------------

def test_api_end_to_end_lifecycle():
    client = TestClient(main.app)

    # Health
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["version"] == "3.0.0"

    # Demo erstellen
    r = client.post("/api/demo")
    assert r.status_code == 200
    demo = r.json()
    sid = demo["session_id"]
    assert demo["table_count"] == 4
    assert demo["row_count"] > 1000

    # Sessions auflisten
    r = client.get("/api/sessions")
    assert r.status_code == 200
    assert any(s["session_id"] == sid for s in r.json()["sessions"])

    # Tabellen-Vorschau
    r = client.get(f"/api/sessions/{sid}/tables/produkte/preview?limit=10&offset=0")
    assert r.status_code == 200
    assert len(r.json()["rows"]) == 10

    # Semantischen Kontext aktualisieren
    r = client.patch(
        f"/api/sessions/{sid}/context",
        json={"title": "Mein Test-Dataset", "semantic_context": "Währung ist EUR."},
    )
    assert r.status_code == 200
    assert r.json()["title"] == "Mein Test-Dataset"

    # Direktes SQL ausführen + in History speichern
    r = client.post(
        f"/api/sessions/{sid}/sql",
        json={
            "sql": "SELECT kategorie, COUNT(*) AS anzahl FROM produkte GROUP BY kategorie ORDER BY anzahl DESC",
            "save_to_history": True,
            "label": "Produkte pro Kategorie",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["chart"]["type"] in ("bar", "pie")

    # Persistenter Verlauf bleibt beim Neuladen erhalten
    r = client.get(f"/api/sessions/{sid}")
    assert r.status_code == 200
    assert len(r.json()["messages"]) == 1

    # CSV- und JSON-Export
    r_csv = client.post(
        f"/api/sessions/{sid}/export",
        json={"sql": "SELECT produktname, listenpreis FROM produkte LIMIT 5", "format": "csv"},
    )
    assert r_csv.status_code == 200
    assert r_csv.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM für Excel

    r_json = client.post(
        f"/api/sessions/{sid}/export",
        json={"sql": "SELECT produktname, listenpreis FROM produkte LIMIT 5", "format": "json"},
    )
    assert r_json.status_code == 200
    assert len(r_json.json()) == 5

    # Path-Traversal-Schutz auf session_id
    r_bad = client.get("/api/sessions/..%2F..%2Fetc/tables/x/preview")
    assert r_bad.status_code in (400, 404)

    # Löschen
    r_del = client.delete(f"/api/sessions/{sid}")
    assert r_del.status_code == 200
    assert load_meta(sid) is None


# ---------------------------------------------------------------------------
# 6. v3 Tests: Python-Sandbox, Data Health, Auto-Pivot/Combo/Heatmap, Paste, SSRF, Settings
# ---------------------------------------------------------------------------

def test_python_sandbox_statistics_and_security_blocks():
    from services.python_sandbox import execute_safe_python, validate_python_code

    meta = create_demo_session()
    sid = meta["session_id"]

    # Gültige statistische Analyse (t-Test + Korrelationsmatrix via scipy & pandas)
    code = """
df = query('''
    SELECT p.einkaufspreis, p.listenpreis, bp.menge, bp.rabatt_anteil
    FROM bestellpositionen bp
    JOIN produkte p ON bp.produkt_id = p.id
''')
corr = df.corr().round(3)
result_df = corr
result_metrics = {'n_rows': len(df), 'avg_menge': round(float(df['menge'].mean()), 2)}
"""
    res = execute_safe_python(sid, code)
    assert res.error is None
    assert res.total_rows == 4
    assert res.metrics["n_rows"] > 500
    # Korrelationsmatrix muss automatisch als Heatmap erkannt werden!
    ch = chart_service.detect(res.columns, res.rows)
    assert ch["type"] == "heatmap"
    assert ch["heatmap"] is not None

    # Unsicherer Code muss strikt geblockt werden
    for bad_code in [
        "import os\nos.system('whoami')",
        "import subprocess\nsubprocess.run(['ls'])",
        "import socket",
        "open('secret.txt', 'w')",
        "__import__('os')",
        "().__class__.__bases__[0].__subclasses__()",
        "eval('1+1')",
    ]:
        with pytest.raises(ValueError):
            validate_python_code(bad_code)


def test_chart_auto_pivot_and_dual_axis_combo():
    # 1. 2D Long-Format -> Auto-Pivot zu stacked_bar
    cols = ["region", "segment", "umsatz"]
    rows = [
        ["Nord", "Privat", 12000],
        ["Nord", "KMU", 24000],
        ["Süd", "Privat", 15000],
        ["Süd", "KMU", 31000],
        ["West", "Privat", 11000],
        ["West", "KMU", 19000],
    ]
    ch = chart_service.detect(cols, rows)
    assert ch["type"] == "stacked_bar"
    assert set(ch["y_keys"]) == {"Privat", "KMU"}
    assert ch["units"]["Privat"] == "currency"

    # 2. Dual-Axis Combo (Umsatz € + Retourenquote %)
    cols2 = ["kategorie", "umsatz", "retourenquote_pct"]
    rows2 = [
        ["Elektronik", 390000, 8.2],
        ["Audio", 71000, 24.5],
        ["Büro", 160000, 6.1],
    ]
    ch2 = chart_service.detect(cols2, rows2)
    assert ch2["type"] == "combo"
    assert ch2["secondary_y_key"] == "retourenquote_pct"
    assert ch2["units"]["umsatz"] == "currency"
    assert ch2["units"]["retourenquote_pct"] == "percent"


def test_data_health_detects_dirty_data_and_paste_and_ssrf_and_settings():
    client = TestClient(main.app)

    # Paste-Import mit schmutzigen Daten (ID-Duplikat + Case-Variante + NULLs)
    tsv = (
        "id\tStadt\tUmsatz\n"
        "1\tBerlin\t100\n"
        "1\tberlin\t200\n"
        "3\tHamburg\t\n"
        "4\tHamburg\t\n"
        "5\tMünchen\t150\n"
    )
    r = client.post("/api/import/paste", json={"text": tsv, "table_name": "filialen"})
    assert r.status_code == 200
    session = r.json()
    sid = session["session_id"]
    health = session["data_health"]
    assert health["score"] < 100
    cats = {i["category"] for i in health["issues"]}
    assert "duplicates" in cats
    assert "inconsistent_casing" in cats
    assert "missing_values" in cats

    # SSRF-Schutz auf /api/import/url
    for bad_url in [
        "http://127.0.0.1:8090/api/health",
        "http://localhost:8090/api/health",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ]:
        r_bad = client.post("/api/import/url", json={"url": bad_url})
        assert r_bad.status_code == 400

    # Direct Python Endpoint + Pin + Delete Message
    r_py = client.post(
        f"/api/sessions/{sid}/python",
        json={
            "code": "df = query('SELECT * FROM filialen')\nresult_df = df.groupby(df['stadt'].str.title())['umsatz'].sum().reset_index()",
            "save_to_history": True,
            "label": "Bereinigte Städte",
        },
    )
    assert r_py.status_code == 200
    msg_id = r_py.json()["id"]
    assert r_py.json()["success"] is True

    r_pin = client.patch(f"/api/sessions/{sid}/messages/{msg_id}/pin", json={"pinned": True})
    assert r_pin.status_code == 200
    assert r_pin.json()["pinned"] is True

    r_del_msg = client.delete(f"/api/sessions/{sid}/messages/{msg_id}")
    assert r_del_msg.status_code == 200

    # Settings API maskiert Keys
    r_set = client.patch(
        "/api/settings",
        json={"provider": "ollama", "ollama_base_url": "http://127.0.0.1:11434/v1", "fast_model": "qwen2.5:14b"},
    )
    assert r_set.status_code == 200
    assert r_set.json()["provider"] == "ollama"
    assert r_set.json()["configured"] is True

    r_set2 = client.patch(
        "/api/settings",
        json={"provider": "gemini", "gemini_api_key": "AIzaSyTestSecretKey12345"},
    )
    assert r_set2.status_code == 200
    assert "AIzaSyTestSecretKey12345" not in json.dumps(r_set2.json())
    assert r_set2.json()["gemini_api_key_set"] is True


def test_extended_file_formats_ods_xml_zip_duckdb_txt(tmp_path: Path):
    import zipfile
    import duckdb

    # 1. LibreOffice Calc (.ods)
    ods_buf = io.BytesIO()
    with pd.ExcelWriter(ods_buf, engine="odf") as w:
        pd.DataFrame({"kanal": ["Web", "Direkt"], "umsatz": [1200.5, 3400.0]}).to_excel(
            w, sheet_name="Kanaele", index=False
        )
    meta = create_session_from_files([("planung.ods", ods_buf.getvalue())])
    sid = meta["session_id"]
    assert "kanaele" in meta["table_names"]

    # 2. XML
    xml_bytes = b"<rows><row><stadt>Hamburg</stadt><wert>42</wert></row><row><stadt>Berlin</stadt><wert>58</wert></row></rows>"
    meta = ingest_files_into_session(sid, [("staedte.xml", xml_bytes)])
    assert "staedte" in meta["table_names"]

    # 3. TXT (Tab-getrennt)
    txt_bytes = b"code\tmenge\nA1\t10\nB2\t25\n"
    meta = ingest_files_into_session(sid, [("bestand.txt", txt_bytes)])
    assert "bestand" in meta["table_names"]

    # 4. DuckDB-Datei
    ddb_path = tmp_path / "ext.duckdb"
    c = duckdb.connect(str(ddb_path))
    c.execute("CREATE TABLE ziele AS SELECT 'Q1' AS quartal, 50000 AS ziel")
    c.close()
    meta = ingest_files_into_session(sid, [("ext.duckdb", ddb_path.read_bytes())])
    assert "ziele" in meta["table_names"]

    # 5. ZIP mit mehreren CSVs
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("teil_a.csv", "id,v\n1,100\n2,200\n")
        zf.writestr("sub/teil_b.csv", "id,v\n3,300\n")
        zf.writestr("ignoriert.pdf", b"%PDF-1.4")
    meta = ingest_files_into_session(sid, [("export.zip", zip_buf.getvalue())])
    assert {"kanaele", "staedte", "bestand", "ziele", "teil_a", "teil_b"}.issubset(set(meta["table_names"]))


def test_chart_question_aware_gauge_histogram_treemap_and_pie():
    # 1. Single-row Prozent -> Gauge
    c_g1 = chart_service.detect(["abschlussquote_pct"], [[81.4]], question="Wie hoch ist die Abschlussquote?")
    assert c_g1["type"] == "gauge"
    assert c_g1["gauge"]["value"] == 81.4

    # 2. Multi-row Status + Quoten-Frage -> Gauge mit Segmenten
    c_g2 = chart_service.detect(
        ["status", "bestellungen"],
        [["abgeschlossen", 340], ["retourniert", 55], ["storniert", 25]],
        question="Wie hoch ist die Abschlussquote der Bestellungen?",
    )
    assert c_g2["type"] == "gauge"
    assert len(c_g2["gauge"]["segments"]) == 3
    assert round(c_g2["gauge"]["value"], 1) == 81.0

    # 3. Anteils-Frage bei 3 Kategorien -> Pie; Ranking-Frage bei denselben Daten -> Bar
    ch_rows = [["Webshop", 180000], ["B2B-Direkt", 260000], ["Marktplatz", 95000]]
    c_pie = chart_service.detect(["kanal", "umsatz"], ch_rows, question="Wie verteilt sich der Umsatz auf die Kanäle?")
    assert c_pie["type"] == "pie"
    c_bar = chart_service.detect(["kanal", "umsatz"], ch_rows, question="Ranking der Top Kanäle nach Umsatz")
    assert c_bar["type"] == "bar"

    # 4. >7 Kategorien + Anteils-Frage -> Treemap
    many_rows = [[f"Kat {i}", i * 1000] for i in range(1, 10)]
    c_tm = chart_service.detect(["kategorie", "umsatz"], many_rows, question="Zusammensetzung der Anteile nach Kategorie")
    assert c_tm["type"] == "treemap"

    # 5. Einzelne numerische Spalte (>=10 Werte) -> Histogramm
    c_hist = chart_service.detect(["bestellwert"], [[v * 15.0] for v in range(1, 31)])
    assert c_hist["type"] == "histogram"
    assert len(c_hist["data"]) >= 6


def test_import_preserves_codes_mixed_columns_and_percentages():
    raw = "PLZ;Anteil;Zahl;Datum;Kürzel\n" + "".join(
        f"01234;12,5 %;1,20 €;04.03.2025;NA\n" for _ in range(60)
    ) + "00005;0,5 %;offen;unbekannt;EU\n"
    meta = create_session_from_files([("daten.csv", ("sep=;\n" + raw).encode("utf-16"))])
    res = execute_safe_sql(meta["session_id"], "SELECT * FROM daten ORDER BY plz")
    assert res.columns == ["plz", "anteil_pct", "zahl", "datum", "kuerzel"]
    assert res.rows[0] == ["00005", 0.5, "offen", "unbekannt", "EU"]
    assert res.rows[-1] == ["01234", 12.5, "1,20 €", "04.03.2025", "NA"]
    assert "Prozentpunkte" in meta["schema_prompt"]


def test_bad_row_aborts_entire_batch_and_can_be_retried():
    from services.storage import open_readonly
    sid = create_session_from_files([("basis.csv", b"id\n1\n2")])["session_id"]
    good = ("neu.csv", b"id,produkt\n1,Apfel")
    with pytest.raises(ValueError, match="Zeile 3"):
        ingest_files_into_session(sid, [good, ("kaputt.csv", b"a;b\n1;2\n3;4;5")])
    with open_readonly(sid) as db:
        assert db.execute("SHOW TABLES").fetchall() == [("basis",)]
    assert ingest_files_into_session(sid, [good])["table_names"] == ["basis", "neu"]


def test_nested_json_lines_and_sqlite3(tmp_path):
    data = b'{"a":{"b":1},"tags":["x","y"]}\n{"a":{"b":2},"tags":[]}'
    path = tmp_path / "source.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE farben AS SELECT 'rot' AS farbe")
    db.close()
    session = create_session_from_files([("daten.ndjson", data), (path.name, path.read_bytes())])
    res = execute_safe_sql(session["session_id"], "SELECT a_b, tags FROM daten ORDER BY a_b")
    assert res.rows == [[1, '["x", "y"]'], [2, "[]"]]
    assert "farben" in session["table_names"]


def test_overview_uses_all_rows_and_preserves_denominators():
    client = TestClient(main.app)
    rows = ["id;preis;region;datum"] + [
        f"{i};{i};Ort{i%10};01.01.2025" for i in range(1, 1002)
    ] + ["1002;;Ort2;05.01.2026"]
    session = client.post("/api/import/paste", json={"table_name": "daten", "text": "\n".join(rows)}).json()
    path = f"/api/sessions/{session['session_id']}/tables/daten/distribution"
    nums = client.get(path, params={"column": "preis"}).json()
    assert nums["count"] == 1001 and nums["summary"]["median"] == 501
    assert sum(g["count"] for g in nums["groups"]) == 1001
    cats = client.get(path, params={"column": "region"}).json()
    assert len(cats["groups"]) == 6 and cats["other"] == 400
    dates = client.get(path, params={"column": "datum"}).json()
    assert dates["kind"] == "year"
    assert [g["count"] for g in dates["groups"]] == [1001, 1]
    assert client.get(path, params={"column": "fehlt"}).status_code == 404


def test_charts_keep_all_visible_rows_and_avoid_misleading_shares():
    rows = [[f"Ort {n}", n] for n in range(480)]
    assert len(chart_service.detect(["ort", "anzahl"], rows)["data"]) == 480
    rates = chart_service.detect(["region", "quote_pct"], [["Nord", 12], ["Süd", 18]])
    assert rates["type"] == "bar" and "pie" not in rates["available_types"]
    status = chart_service.detect(
        ["status", "anzahl"], [["offen", 90], ["abgeschlossen", 10]], question="Abschlussquote?"
    )
    assert status["gauge"]["value"] == 10
    pivot = chart_service.detect(
        ["region", "produkt", "quote_pct"],
        [["Nord", "A", 10], ["Nord", "B", 5], ["Süd", "A", 10], ["Ost", "B", 5]],
    )
    assert pivot["type"] == "bar"
    assert pivot["data"][1]["B"] is None


def test_landing_examples_match_actual_demo_calculations():
    from services.python_sandbox import execute_safe_python

    examples_file = Path(__file__).parents[2] / "frontend/src/components/examples.json"
    examples = json.loads(examples_file.read_text(encoding="utf-8"))
    sid = create_demo_session()["session_id"]
    assert len(examples) == 6
    for example in examples:
        run = execute_safe_sql if example["engine"] == "sql" else execute_safe_python
        res = run(sid, example["code"])
        assert res.error is None, example["id"]
        chart = example["chart"]
        if chart["type"] == "stacked_bar":
            regions = {}
            for region, segment, amount in res.rows:
                regions.setdefault(region, {"region": region})[segment] = amount
            expected = list(regions.values())
        else:
            expected = [dict(zip(res.columns, row)) for row in res.rows]
        assert chart["data"] == expected, example["id"]
        if chart["type"] == "gauge":
            assert chart["gauge"]["value"] == round(100 * res.rows[0][1] / sum(r[1] for r in res.rows), 1)


def test_python_does_not_silently_truncate_source_data():
    from services.python_sandbox import execute_safe_python

    sid = create_session_from_files([("t.csv", b"id\n1")])["session_id"]
    result = execute_safe_python(sid, 'df = query("SELECT i FROM range(50001) t(i)")\nresult_metrics = {"n": len(df)}')
    assert result.error and "50.000" in result.error
    result = execute_safe_python(sid, 'result_df = query("SELECT COUNT(*) AS n FROM range(50001)")')
    assert result.error is None and result.rows == [[50001]]



def test_compare_groups_handles_nulls_and_persists_the_result():
    client = TestClient(main.app)
    text = "region;umsatz;datum;quote\nNord;100;03.03.2026;50%\nNord;30;01.02.2026;20%\nSüd;90;01.02.2026;10%\nSüd;;01.01.2026;\n;50;;40%"
    meta = client.post("/api/import/paste", json={"table_name": "verkauf", "text": text}).json()
    path = "/api/sessions/" + meta["session_id"]
    req = {"table": "verkauf", "group": "region", "metric": "umsatz", "method": "sum"}
    result = client.post(path + "/compare", json=req).json()
    assert result["table"]["rows"] == [["Nord", 130, 2], ["Süd", 90, 1]]
    assert result["chart"]["type"] == "bar" and result["chart"]["y_keys"] == ["umsatz"]
    assert "3 von 5 Zeilen" in result["answer"]
    assert client.get(path).json()["messages"][0]["answer"] == result["answer"]
    avg = client.post(path + "/compare", json={**req, "method": "avg"}).json()
    assert avg["table"]["rows"] == [["Süd", 90, 1], ["Nord", 65, 2]]
    med = client.post(path + "/compare", json={**req, "group": "datum", "method": "median"}).json()
    assert med["chart"]["type"] == "line"
    assert med["table"]["rows"] == [["2026-02", 60, 2], ["2026-03", 100, 1]]
    for invalid in [{"metric": "quote_pct"}, {"method": "other"}, {"group": "fehlt"}, {"table": "falsch"}]:
        assert client.post(path + "/compare", json={**req, **invalid}).status_code in (400, 422)



def test_inferred_links_require_unique_target():
    meta = create_session_from_files([
        ("tickets.csv", b"kunden_id;tag\n1;Mo\n1;Di"),
        ("kaeufe.csv", b"kunden_id;preis\n1;50\n1;80"),
        ("kunden.csv", b"id;name\n1;Eva\n2;Mo"),
    ])
    links = meta["profile"]["relationships"]
    assert {(link["from_table"], link["to_table"]) for link in links} == {
        ("tickets", "kunden"), ("kaeufe", "kunden")
    }


def test_web_import_checks_redirect_before_fetching(monkeypatch):
    import httpx
    from services import ingest

    seen = []
    def fetch(request):
        seen.append(str(request.url))
        if request.url.path == "/data":
            return httpx.Response(302, headers={"Location": "/export.ndjson"})
        if request.url.path == "/export.ndjson":
            return httpx.Response(200, content=b'{"n":1}')
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})

    client = httpx.Client
    monkeypatch.setattr(ingest.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(fetch), **kw))
    def resolve(host, port, **kwargs):
        ip = "8.8.8.8" if host == "example.org" else host
        return [(0, 0, 0, "", (ip, port))]

    monkeypatch.setattr(ingest.socket, "getaddrinfo", resolve)
    assert ingest._download_public_url("https://example.org/data") == ("export.ndjson", b'{"n":1}')
    with pytest.raises(ValueError, match="lokale IP-Adressen"):
        ingest._download_public_url("https://example.org/blocked")
    assert len(seen) == 3


def test_comparison_preserves_foreign_units_and_small_differences():
    client = TestClient(main.app)
    text = ("gruppe;umsatz;preis;mix;anteil;anteil_pct\n"
            "A;1.001 USD;15 CHF;10 USD;11%;10\nB;1.002 USD;17 CHF;20 EUR;20%;12")
    meta = client.post("/api/import/paste", json={"table_name": "werte", "text": text}).json()
    fields = {c["name"]: c for c in meta["profile"]["tables"][0]["columns"]}
    assert "anteil_2_pct" in fields and "preis_chf" in fields
    assert not fields["mix"]["is_numeric"]
    req = {"table": "werte", "group": "gruppe", "metric": "umsatz_usd", "method": "avg"}
    result = client.post(f"/api/sessions/{meta['session_id']}/compare", json=req).json()
    assert result["chart"]["units"]["umsatz_usd"] == "USD"
    assert "1,001 USD" in result["answer"] and "1,002 USD" in result["answer"]



def test_demo_starters_without_provider_and_sse_persistence(monkeypatch):
    from services import agent
    monkeypatch.setattr(agent, "get_genai_client", lambda *_: pytest.fail("unnecessary remote request"))
    meta = create_demo_session()
    sid = meta["session_id"]
    client = TestClient(main.app)
    questions = meta["starter_questions"] + ["Welche Kennzahlen und Auffälligkeiten sind am wichtigsten? Zeige mir in bis zu drei Diagrammen, wie sich die Werte entwickeln oder zwischen Gruppen unterscheiden. Erkläre kurz, was sich daraus ableiten lässt und welche Grenzen die Daten haben."]
    for q, expected in zip(questions, ["26.088,86", "88,1 %", "Bonferroni", "221.731,10", "819.345,85"]):
        res = client.post("/api/query/stream", json={"session_id": sid, "question": q})
        msg = json.loads(res.text.strip().split("\n\n")[-1][6:])["message"]
        assert msg["success"] and expected in msg["answer"] and msg["chart"]["type"] != "none"
    saved = load_meta(sid)["messages"]
    assert len(saved) == 5 and len(saved[-1]["artifacts"]) == 3
    assert saved[0]["artifacts"][0]["kind"] == "forecast"
    assert saved[0]["table"]["rows"][-1][0] == "2027-02"
    # Oktober 2026 (68.936,80 €) war ein Ausreißer. Der Rückgang im November darf nicht als Einbruch stehen bleiben.
    assert "68.936,80 €" in saved[0]["answer"] and "Median der 12 Monate davor" in saved[0]["answer"]


def test_reproducible_business_questions():
    import eval_real  # Referenzwerte der Fragen prüft tests/test_eval.py
    meta = create_session_from_files(eval_real.FILIALEN_FILES)
    client = TestClient(main.app)
    path = "/api/sessions/" + meta["session_id"]
    req = dict(table="filialen", group="standort", metric="retouren", denominator="auftraege", method="ratio")
    result = client.post(path + "/compare", json=req).json()
    assert "Insgesamt: 10 %" in result["answer"] and "4 von 5" in result["answer"]
    assert result["table"]["rows"][0] == ["West", 30, 2, 6, 20]
    assert result["chart"]["y_keys"] == ["retouren_pct"]
    assert client.post(path + "/compare", json={**req, "denominator": "unknown"}).status_code == 400
    assert client.get(path + "/tables/filialen/distribution?column=standort").json()["distinct"] == 3


def test_forecast_holdout_and_calendar_gaps():
    from services import insights
    rows = [[f"2025-{i:02}", i * 3] for i in range(1, 13)]
    future, facts = insights.forecast(rows[::-1], 3)
    assert future[-1] == ["2026-03", None, 45]
    assert facts["trend_mae"] == 0 and facts["baseline_mae"] == 3
    assert insights.forecast([[m, 1] for m, _ in rows], 1)[1]["method"] == "Letzter Monatswert"
    for invalid in [rows[:-1], rows + [rows[-1]], rows + [["2026-02", 10]], rows + [["2026-01", None]]]:
        with pytest.raises(ValueError):
            insights.forecast(invalid, 3)
    table = dict(columns=["monat", "wert_pct"], rows=[["2025-03", 18], ["2025-01", 11]])
    cfg = chart_service.detect(**table)
    assert cfg["data"][1] == {"monat": "2025-02", "wert_pct": None}
    info = insights.describe(dict(chart=cfg, table=table))
    assert info["cards"][-1]["value"] == "+7 Prozentpunkte" and info["notes"]
    assert insights.describe(dict(chart=cfg, table=table, truncated=True))["cards"] == []
    assert chart_service.detect(["ort", "preis"], [["a", 9], ["b", 20]], question="Anteil")["type"] == "bar"


def test_format_choice_does_not_overwrite_source():
    api = TestClient(main.app)
    data = "preis;datum;quote;mix\n1.234;02/03/2026;0.13;1 USD\n3.456;04/05/2026;0.45;2 EUR"
    meta = api.post("/api/import/paste", json={"table_name": "messung", "text": data}).json()
    checks = meta["format_checks"]
    assert {c["kind"] for c in checks} == {"date", "percent", "thousands", "mixed"}
    sid = meta["session_id"]
    for c in checks:
        payload = {**c, "alternative": c["kind"] != "mixed"}
        assert api.post(f"/api/sessions/{sid}/format", json=payload).status_code == 200
        assert api.post(f"/api/sessions/{sid}/format", json=payload).status_code == 400
    res = execute_safe_sql(sid, "SELECT preis, preis_korrigiert, datum_korrigiert, quote_pct FROM messung ORDER BY preis")
    assert res.rows[0] == [1.234, 1234, "2026-02-03", 13]
    assert all(c.get("selected") for c in load_meta(sid)["format_checks"])


def test_claim_review_with_result_outside_model_preview(monkeypatch):
    from services import agent
    meta = create_session_from_files([("daten.csv", ("region;wert_eur\n" + "\n".join(f"a{i};{i}" for i in range(1, 81))).encode())])
    turns = []
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={"sql": "SELECT * FROM daten ORDER BY wert_eur"})], "")
        elif len(turns) == 2:
            summary = json.loads(kwargs["input_payload"][0]["result"])["result_summary"]
            assert summary["facts"]["wert_eur"]["max"] == [80, "a80"]
            yield "turn_end", ("t2", [], "Das Maximum ist 990 €.")
        else:
            assert "990 €" in kwargs["input_payload"]
            yield "turn_end", ("t3", [], "Das Maximum ist 80 €.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Maximum?", client=object())
    assert len(turns) == 3 and msg["answer"] == "Das Maximum ist 80 €." and not msg["warning"]


def test_overloaded_provider_keeps_computed_result(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte"})], "")
        else:
            raise RuntimeError("503 service_unavailable")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["success"] and msg["table"]["rows"] == [[6]] and "KI" in msg["warning"]



def test_separate_protected_workspaces(tmp_path, monkeypatch):
    import importlib.util
    import secrets
    import sys
    from fastapi.testclient import TestClient

    def workspace(name):
        monkeypatch.setattr(config, "DATA_DIR", tmp_path / name / "sessions")
        auth = (name, secrets.token_hex(16))
        monkeypatch.setenv("DATACHAT_USER", name)
        monkeypatch.setenv("DATACHAT_PASSWORD", auth[1])
        spec = importlib.util.spec_from_file_location(name, main.__file__)
        instance = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, instance)
        spec.loader.exec_module(instance)
        return TestClient(instance.app), auth

    a, alice = workspace("alpha")
    first = a.post("/api/import/paste", json={"text":"x\n1"}, auth=alice).json()
    assert a.patch("/api/settings", json={"fast_model": "alpha-only"}, auth=alice).status_code == 200
    b, bob = workspace("beta")
    assert b.get("/api/settings", auth=alice).status_code == 401
    assert b.get("/api/settings", auth=bob).json()["fast_model"] != "alpha-only"
    assert b.get("/api/sessions/" + first["session_id"], auth=bob).status_code == 404
    assert b.get("/api/sessions").status_code == 401
    second = b.post("/api/import/paste", json={"text":"x\n2"}, auth=bob).json()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "alpha" / "sessions")
    assert a.get("/api/sessions/" + second["session_id"], auth=alice).status_code == 404
    assert a.patch("/api/settings", json={"fast_model": "wrong"}, auth=bob).status_code == 401
    assert a.get("/api/settings", auth=alice).json()["fast_model"] == "alpha-only"



def test_gemini_merges_interleaved_argument_deltas_and_final_steps():
    from services.agent import _stream_gemini_turn

    def start(index, cid, name):
        return {"event_type": "step.start", "index": index,
                "step": {"type": "function_call", "name": name, "id": cid, "arguments": {}}}

    def delta(index, data):
        return {"event_type": "step.delta", "index": index, "delta": {"type": "arguments_delta", "arguments": data}}

    events = [start(3, "a", "run_sql"), start(5, "b", "inspect_column"), delta(3, '{"sql":"SEL'),
              delta(5, '{"table":"werte","column":"ort"}'), delta(3, 'ECT 42"}'),
              start(7, "c", "run_sql"), {"event_type":"interaction.completed",
              "interaction":{"id":"done","steps":[{"type":"function_call","name":"run_sql","id":"c",
                                                   "arguments":{"sql":"SELECT 13"}}]}}]
    fake = SimpleNamespace(interactions=SimpleNamespace(create=lambda **kw: iter(events)))
    stream = _stream_gemini_turn(fake, model="test", system_instruction="", tools=[], input_payload="",
                                 previous_interaction_id=None, thinking_level="low")
    _, (_, calls, _) = list(stream)[-1]
    assert [c["arguments"] for c in calls] == [{"sql":"SELECT 42"}, {"table":"werte","column":"ort"}, {"sql":"SELECT 13"}]


def test_outage_retries_only_before_work_and_persists_once(monkeypatch):
    from routes import query
    meta = create_session_from_files([("werte.csv", b"a\n1\n2")])
    sid = meta["session_id"]
    calls = []
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "second")
    monkeypatch.setattr(config, "get_llm_settings", lambda: dict(provider="gemini", fast_model="first"))
    def fake(*args, fallback_model=None, **kw):
        calls.append(fallback_model)
        yield {"type":"status", "step":"thinking"}
        if not fallback_model:
            yield {"type":"error", "error":"503", "unavailable":True}
        else:
            yield {"type":"done", "message":dict(id="answer", success=True, model="second")}
    monkeypatch.setattr(query, "stream_analysis", fake)
    api = TestClient(main.app)
    req = dict(session_id=sid, question="Wie viele?")
    result = api.post("/api/query", json=req).json()
    assert result["fallback_from"] == "first" and result["model"] == "second"
    assert calls == [None, "second"] and len(load_meta(sid)["messages"]) == 1
    calls.clear()
    monkeypatch.setattr(config, "get_llm_settings", lambda: dict(provider="ollama", fast_model="local"))
    assert api.post("/api/query", json=req).status_code == 503
    assert calls == [None]



def test_claim_check_accepts_amount_of_a_decline():
    from services import insights
    art = {"table": {"columns": ["diff_eur"], "rows": [[-48388.649999999994]]}, "insights": {}}
    assert insights.unsupported("Der Umsatz sank um 48.388,65 €.", [art]) == []
    assert insights.unsupported("Der Umsatz sank um 48.388,66 €.", [art]) == ["48.388,66 €"]


@pytest.mark.parametrize("raw, unavailable, expected", [
    ("Error code: 404 - {'error': {'message': 'This model models/gemini-4-argon is no longer available to new users.', "
     "'code': 'not_found'}}", True, "nicht verfügbar"),
    ("Error code: 429 - {'error': {'message': 'Rate limit exceeded for model gemini-4-neon (limit: 0 input tokens per "
     "minute on Free Tier).', 'code': 'too_many_requests'}}", True, "kein Kontingent"),
    ("Error code: 429 - {'error': {'message': 'Rate limit exceeded for model gemini-3.8-flash (limit: 20 requests per "
     "day on Free Tier). Please retry in 8h51m58s', 'code': 'too_many_requests'}}", True, "Wieder verfügbar in 8 Std. 51 Min."),
    ("Error code: 429 - {'error': {'message': 'Please retry in 37.2s', 'code': 'too_many_requests'}}", True, "38 Sekunden"),
])
def test_provider_errors_are_explained_and_allow_fallback(monkeypatch, raw, unavailable, expected):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    def failing(client, **kwargs):
        raise RuntimeError(raw)
        yield
    monkeypatch.setattr(agent, "_stream_gemini_turn", failing)
    events = list(agent.stream_analysis(meta["session_id"], meta, "Summe?", client=object()))
    error = events[-1]
    assert error["type"] == "error" and error["unavailable"] is unavailable
    assert expected in error["error"] and ".." not in error["error"]


def test_review_queries_stay_hidden_and_revision_is_logged(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"region;wert_eur\nNord;10\nSued;30")])
    turns = []
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="a", name="run_sql", arguments={
                "sql": "SELECT region, wert_eur FROM werte", "title": "Wert je Region"})], "")
        elif len(turns) == 2:
            yield "delta", "Der Gesamtwert ist 45 €."  # falsch gerechnet: 10 + 30 = 40
            yield "turn_end", ("t2", [], "Der Gesamtwert ist 45 €.")
        elif len(turns) == 3:
            yield "turn_end", ("t3", [dict(id="b", name="run_sql", arguments={
                "sql": "SELECT sum(wert_eur) AS gesamt_eur FROM werte", "title": "Korrektur", "is_final": True})], "")
        else:
            yield "turn_end", ("t4", [], "Der Gesamtwert ist 40 €.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    events = list(agent.stream_analysis(meta["session_id"], meta, "Gesamt?", client=object()))
    review = next(e for e in events if e.get("step") == "review")
    assert review["values"] == ["45 €"]
    assert [e["title"] for e in events if e["type"] == "result_data"] == ["Wert je Region"]
    msg = events[-1]["message"]
    assert [a["title"] for a in msg["artifacts"]] == ["Wert je Region"] and not msg["warning"]
    assert any(s["tool"] == "review" and "45 €" in s["summary"] for s in msg["steps"])


@pytest.mark.parametrize("code", [
    "result_df = pd.read_json(r'{settings}', typ='series').to_frame()",
    "pd.DataFrame({{'x': [1]}}).to_csv(r'{target}')",
    "np.save(r'{target}', np.arange(3))",
    "result_df = pd.read_csv('http://127.0.0.1:9/x.csv')",
    "pd.io.common.os.system('echo x')",
    "lib = np.ctypeslib.ctypes",
    "result_df = pd.DataFrame({{'x': [1]}}).query('x > 0')",
])
def test_python_sandbox_blocks_file_network_and_process_access(tmp_path, code):
    from services.python_sandbox import execute_safe_python
    sid = create_session_from_files([("w.csv", b"a\n1")])["session_id"]
    settings = tmp_path / "settings.json"
    settings.write_text('{"gemini_api_key": "geheim-123"}')
    target = tmp_path / "probe.out"
    res = execute_safe_python(sid, code.format(settings=settings, target=target))
    assert res.error, code
    assert "geheim-123" not in json.dumps(res.rows) and not target.exists() and not Path(str(target) + ".npy").exists()


def test_python_sandbox_runtime_guard_blocks_hidden_file_access(tmp_path):
    from services.python_sandbox import execute_safe_python
    sid = create_session_from_files([("w.csv", b"a\n1")])["session_id"]
    secret = tmp_path / "secret.txt"
    secret.write_text("geheim-456")
    # Datei-Zugriff über eine Bibliotheksfunktion ohne verbotenen Namen im Code
    code = f"from pandas.io.common import get_handle\nh = get_handle(r'{secret}', 'r')\nresult_metrics = {{'x': h.handle.read()}}"
    res = execute_safe_python(sid, code)
    assert res.error and "geheim-456" not in json.dumps(res.metrics or {})


def test_compare_groups_matches_reference_statistics():
    from scipy import stats
    from services.stat_tools import compare_groups
    rng = np.random.default_rng(7)
    df = pd.DataFrame({"region": np.repeat(["Nord", "Sued", "West"], 60),
                       "liefertage": np.concatenate([rng.normal(4, 1, 60), rng.normal(4.1, 1, 60), rng.normal(6, 1, 60)])})
    table, test = compare_groups(df, "liefertage", "region", unit="Tage")
    groups = [df.liefertage[df.region == r] for r in ("West", "Sued", "Nord")]
    assert test["verdict"] == "yes" and test["groups"][0]["name"] == "West"
    assert test["tests"][1]["p"] == pytest.approx(stats.kruskal(*groups).pvalue)
    grand = df.liefertage.mean()
    eta = sum(len(g) * (g.mean() - grand) ** 2 for g in groups) / ((df.liefertage - grand) ** 2).sum()
    assert test["effect"]["value"] == pytest.approx(eta) and test["effect"]["label"] == "groß"
    assert "West liegt" in test["summary"] and "Tage über" in test["summary"]
    assert list(table.columns) == ["region", "durchschnitt", "von_95", "bis_95", "median", "anzahl"]
    low, high = stats.t.interval(0.95, 59, loc=groups[0].mean(), scale=stats.sem(groups[0]))
    assert (test["groups"][0]["low"], test["groups"][0]["high"]) == (pytest.approx(low), pytest.approx(high))

    same = pd.DataFrame({"region": np.repeat(["A", "B"], 40), "wert": np.tile(np.arange(1, 9), 10)})
    _, null = compare_groups(same, "wert", "region")
    assert null["verdict"] == "no" and "nicht ausschließen" in null["summary"]
    assert null["tests"][0]["p"] == pytest.approx(stats.ttest_ind(same.wert[:40], same.wert[40:], equal_var=False).pvalue)
    with pytest.raises(ValueError):
        compare_groups(pd.DataFrame({"g": ["a"], "w": [1]}), "w", "g")


def test_compare_shares_matches_reference_statistics():
    from scipy import stats
    from statsmodels.stats.proportion import proportion_confint
    from services.stat_tools import compare_shares
    df = pd.DataFrame({"kanal": ["A"] * 100 + ["B"] * 100 + ["C"] * 100,
                       "retoure": [1] * 30 + [0] * 70 + [1] * 10 + [0] * 90 + [1] * 12 + [0] * 88})
    table, test = compare_shares(df, "retoure", "kanal", label="Retoure")
    chi2, p, *_ = stats.chi2_contingency([[30, 70], [10, 90], [12, 88]], correction=False)
    assert test["tests"][0]["p"] == pytest.approx(p) and test["verdict"] == "yes"
    assert test["effect"]["value"] == pytest.approx((chi2 / 300) ** 0.5)
    low, high = proportion_confint(30, 100, method="wilson")
    assert (test["groups"][0]["low"], test["groups"][0]["high"]) == (pytest.approx(100 * low), pytest.approx(100 * high))
    assert test["pairs"][0]["a"] == "A" and "Prozentpunkte über" in test["summary"]
    assert table["anteil_pct"].tolist() == [30, 12, 10]
    with pytest.raises(ValueError):
        compare_shares(pd.DataFrame({"g": ["a", "b"], "x": ["ja", "nein"]}), "x", "g")


def test_python_sandbox_returns_decision_card_and_allows_statsmodels():
    from services.python_sandbox import execute_safe_python
    rows = "\n".join(f"{'Nord' if i % 2 else 'Sued'};{i % 7 + 1};{'web' if i % 3 else 'shop'}" for i in range(120))
    sid = create_session_from_files([("lieferungen.csv", ("region;liefertage;kanal\n" + rows).encode())])["session_id"]
    res = execute_safe_python(sid, "df = query('SELECT * FROM lieferungen')\n"
                                   "result_df, result_test = compare_groups(df, 'liefertage', 'region', unit='Tage')")
    assert res.error is None and res.stat_test["kind"] == "groups" and res.columns[1] == "durchschnitt"
    res = execute_safe_python(sid, "import statsmodels.formula.api as smf\nfrom sklearn.cluster import KMeans\n"
                                   "df = query('SELECT * FROM lieferungen')\n"
                                   "fit = smf.ols('liefertage ~ C(region) + C(kanal)', data=df).fit()\n"
                                   "km = KMeans(n_clusters=2, n_init=3, random_state=0).fit(df[['liefertage']])\n"
                                   "result_metrics = {'r2': fit.rsquared, 'cluster': int(km.labels_.max()) + 1}")
    assert res.error is None and res.metrics["cluster"] == 2
    assert "nicht erlaubt" in execute_safe_python(sid, "import statsmodels.api as sm\nd = sm.datasets").error


def test_agent_passes_decision_card_and_accepts_its_numbers(monkeypatch):
    from services import agent
    rows = "\n".join(f"{['Nord', 'Sued', 'West'][i % 3]};{(i * 7) % 9 + 1}" for i in range(90))
    meta = create_session_from_files([("lieferungen.csv", ("region;liefertage\n" + rows).encode())])
    seen = {}
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            code = ("df = query('SELECT * FROM lieferungen')\n"
                    "result_df, result_test = compare_groups(df, 'liefertage', 'region', unit='Tage')")
            yield "turn_end", ("t1", [dict(id="p", name="run_python", arguments={"code": code, "purpose": "Vergleich"})], "")
        else:
            seen.update(json.loads(kwargs["input_payload"][0]["result"])["result_test"])
            share = insights.fmt(seen["effect"]["share_pct"], 1)
            yield "turn_end", ("t2", [], f"**Kein belastbarer Unterschied.** Die Region erklärt {share} % der Schwankung.")
    from services import insights
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Unterschied?", client=object())
    art = msg["artifacts"][0]
    assert art["stat_test"]["verdict"] == seen["verdict"] and art["chart"]["type"] == "none"
    assert not msg["warning"], msg["warning"]


def test_chart_hides_group_sizes_and_spread_next_to_averages():
    cols = ["region", "mean", "median", "count", "std"]
    rows = [["Nord", 3.95, 4.0, 57, 2.1], ["Ost", 3.85, 4.0, 81, 2.06], ["Süd", 4.39, 4.0, 67, 1.98]]
    cfg = chart_service.detect(cols, rows)
    assert "count" not in cfg["y_keys"] and "std" not in cfg["y_keys"] and cfg["secondary_y_key"] is None
    cfg = chart_service.detect(["region", "durchschnitt_bestellwert_eur", "anzahl_bestellungen"],
                               [["Nord", 120.5, 40], ["Süd", 99.0, 55]])
    assert cfg["y_keys"] == ["durchschnitt_bestellwert_eur"]
    # Ohne Durchschnitt bleibt eine Anzahl die eigentliche Kennzahl.
    cfg = chart_service.detect(["region", "anzahl_bestellungen", "umsatz_eur"], [["Nord", 40, 5000.0], ["Süd", 55, 7000.0]])
    assert "anzahl_bestellungen" in cfg["y_keys"]


def test_compare_groups_tool_builds_card_and_tables_are_removed_from_text(monkeypatch):
    from services import agent
    rows = "\n".join(f"{['Nord', 'Sued'][i % 2]};{(i * 5) % 7 + 1}" for i in range(700))
    meta = create_session_from_files([("lieferungen.csv", ("region;liefertage\n" + rows).encode())])
    payloads = []
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="c", name="compare_groups", arguments={
                "sql": "SELECT region, liefertage > 5 AS verspaetet FROM lieferungen", "value": "verspaetet",
                "group": "region", "measure": "share", "label": "verspätet"})], "")
        else:
            payloads.append(json.loads(kwargs["input_payload"][0]["result"]))
            yield "turn_end", ("t2", [], "**Kein belastbarer Unterschied.**\n\n| Region | Anteil |\n| :-- | :-- |\n| Nord | 1 |\n\nFertig.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Signifikant?", client=object())
    art = msg["artifacts"][0]
    assert art["stat_test"]["kind"] == "shares" and art["stat_test"]["n"] == 700  # alle Zeilen, nicht nur 500
    assert payloads[0]["result_test"]["verdict"] == art["stat_test"]["verdict"]
    assert "|" not in msg["answer"] and "Fertig." in msg["answer"]


def test_result_cards_are_rounded_for_reading():
    from services import insights
    cfg = chart_service.detect(["region", "durchschnitt"], [["Süd", 4.38806], ["Österreich", 3.7]])
    cards = insights.describe(dict(chart=cfg, table=dict(columns=["region", "durchschnitt"],
                                                         rows=[["Süd", 4.38806], ["Österreich", 3.7]])))["cards"]
    assert [c["value"] for c in cards] == ["4,39", "3,7", "0,69"]


def test_fallback_model_finishes_text_when_main_model_fails_mid_analysis(monkeypatch):
    from services import agent
    rows = "\n".join(f"{['Nord', 'Sued'][i % 2]};{(i * 5) % 7 + 1}" for i in range(200))
    meta = create_session_from_files([("lieferungen.csv", ("region;liefertage\n" + rows).encode())])
    monkeypatch.setattr(config, "GEMINI_FALLBACK_MODEL", "ersatz-modell")
    calls = []
    def simulated(client, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            yield "turn_end", ("t1", [dict(id="c", name="compare_groups", arguments={
                "sql": "SELECT region, liefertage FROM lieferungen", "value": "liefertage", "group": "region",
                "measure": "mean", "unit": "Tage"})], "")
        elif len(calls) == 2:
            raise RuntimeError("Error code: 503 - currently experiencing high demand")
        else:
            yield "turn_end", ("t3", [], "**Kein belastbarer Unterschied** zwischen Nord und Süd.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Unterschied?", client=object())
    main_model = calls[0]["model"]
    assert len(calls) == 3 and calls[2]["model"] == "ersatz-modell" and calls[2]["previous_interaction_id"] is None
    assert calls[2]["tools"] == [] and "result_test" in calls[2]["input_payload"]
    assert msg["answer"].startswith("**Kein belastbarer Unterschied**")
    assert msg["model"] == "gemini:ersatz-modell" and msg["fallback_from"] == main_model
    assert not msg["warning"] and msg["artifacts"][0]["stat_test"]
    assert any(s["tool"] == "fallback" for s in msg["steps"])


def test_counts_are_never_shown_as_money():
    cols = ["median_umsatz_eur", "anzahl_kunden_mit_umsatz", "umsatz_count", "count_revenue_orders", "anzahl_rabatt_pct"]
    kpis = {k["label"]: k["unit"] for k in chart_service.detect(cols, [[7456.4, 79, 12, 5, 40.0]])["kpis"]}
    assert kpis == {"median_umsatz_eur": "currency", "anzahl_kunden_mit_umsatz": "number", "umsatz_count": "number",
                    "count_revenue_orders": "number", "anzahl_rabatt_pct": "percent"}


@pytest.mark.parametrize("text", [
    "**Kein eindeutiger Modus.**\n\n- **Median:** 7.456,40 €\n- **Modus:** Nicht berechenbar (kein Wert kommt mehrfach vor)",
    "Es gibt keinen eindeutigen Modus beim Kundenumsatz.\n\n* Median-Umsatz: 7.456,40 €",
])
def test_cards_the_answer_declares_invalid_are_removed(monkeypatch, text):
    from services import agent
    meta = create_session_from_files([("k.csv", b"kunde;umsatz\nA;7456.4\nB;6820\n")])
    sql = ("SELECT 7456.4 AS median_umsatz_eur, 10371.47 AS durchschnitt_umsatz_eur, "
           "6820.0 AS modus_umsatz_gerundet_eur")
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="s", name="run_sql", arguments={"sql": sql, "purpose": "Lagemaße"})], "")
        else:
            yield "turn_end", ("t2", [], text)
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    art = agent.run_analysis(meta["session_id"], meta, "Median und Modus?", client=object())["artifacts"][0]
    assert [k["label"] for k in art["chart"]["kpis"]] == ["median_umsatz_eur", "durchschnitt_umsatz_eur"]
    assert "modus_umsatz_gerundet_eur" in art["table"]["columns"]  # bleibt zur Nachprüfung in der Tabelle


def test_zero_values_described_as_none_keep_their_card(monkeypatch):
    from services import agent
    meta = create_session_from_files([("k.csv", b"kunde;umsatz\nA;1\n")])
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="s", name="run_sql", arguments={
                "sql": "SELECT 0 AS retouren, 12 AS bestellungen", "purpose": "Retouren"})], "")
        else:
            yield "turn_end", ("t2", [], "**Keine Retouren im Mai.**\n\n- **Retouren:** keine (0 von 12 Bestellungen)")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    art = agent.run_analysis(meta["session_id"], meta, "Retouren im Mai?", client=object())["artifacts"][0]
    assert [k["label"] for k in art["chart"]["kpis"]] == ["retouren", "bestellungen"]


def test_review_without_shown_results_displays_the_computed_values_not_an_empty_check(monkeypatch):
    from services import agent
    # Mehr als 25 Zeilen: die Tabelle steht nicht vollständig im Prompt, Werte müssen berechnet werden.
    rows = b"".join(f"K{i};{7456.4 if i == 0 else 100 + i}\n".encode() for i in range(30))
    meta = create_session_from_files([("k.csv", b"kunde;umsatz\n" + rows)])
    calls = []
    def simulated(client, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:  # Antwort aus dem Gedächtnis, ohne Rechnung
            yield "turn_end", ("t1", [], "**Median: 7.456,40 €**")
        elif len(calls) == 2:
            yield "turn_end", ("t2", [
                dict(id="a", name="run_sql", arguments={"sql": "SELECT 7456.4 AS median_umsatz_eur", "purpose": "Median"}),
                dict(id="b", name="run_sql", arguments={"sql": "SELECT umsatz, count(*) AS anzahl FROM k GROUP BY 1 HAVING count(*) > 1",
                                                       "purpose": "Modus prüfen", "is_final": False})], "")
        else:
            yield "turn_end", ("t3", [], "**Median: 7.456,40 €**\n\n- **Modus:** nicht vorhanden")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Median und Modus?", client=object())
    assert [a["table"]["columns"] for a in msg["artifacts"]] == [["median_umsatz_eur"]]
    assert not msg["warning"]


@pytest.fixture(autouse=True)
def _fresh_model_availability():
    from routes import query
    getattr(query, "_down", {}).clear()
    yield
    getattr(query, "_down", {}).clear()


def test_outage_reason_is_shown_and_a_down_model_is_skipped_for_a_while(monkeypatch):
    from routes import query
    sid = create_session_from_files([("werte.csv", b"a\n1\n2")])["session_id"]
    calls, now = [], [1000.0]
    monkeypatch.setattr(query, "_now", lambda: now[0])
    monkeypatch.setattr(config, "get_llm_settings", lambda: dict(
        provider="openai_compatible", fast_model="z-ai/glm-5.3:free", fallback_model="deepseek/deepseek-v4.1-flash"))
    def fake(*args, fallback_model=None, **kw):
        calls.append(fallback_model)
        yield {"type": "status", "step": "thinking"}
        if not fallback_model:
            yield {"type": "error", "error": "KI-Anfrage fehlgeschlagen: Das Anfragelimit ist erreicht.",
                   "unavailable": True, "reason": "Anfragelimit erreicht"}
        else:
            yield {"type": "done", "message": dict(id=f"m{len(calls)}", success=True, model="openai_compatible:deepseek")}
    monkeypatch.setattr(query, "stream_analysis", fake)
    api, req = TestClient(main.app), dict(session_id=sid, question="Wie viele?")
    first = api.post("/api/query", json=req).json()
    assert calls == [None, "deepseek/deepseek-v4.1-flash"]
    assert first["fallback_from"] == "z-ai/glm-5.3:free" and first["fallback_reason"] == "Anfragelimit erreicht"
    calls.clear()
    second = api.post("/api/query", json=req).json()  # kein erneutes Warten auf das ausgefallene Modell
    assert calls == ["deepseek/deepseek-v4.1-flash"] and second["fallback_reason"] == "Anfragelimit erreicht"
    calls.clear()
    now[0] += 16 * 60
    api.post("/api/query", json=req)
    assert calls == [None, "deepseek/deepseek-v4.1-flash"]


def test_fallback_model_applies_to_openai_compatible_providers(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"a\n1\n2")])
    monkeypatch.setattr(config, "get_llm_settings", lambda: dict(
        provider="openai_compatible", configured=True, fast_model="erst", deep_model="erst", fallback_model="ersatz",
        openai_base_url="https://openrouter.ai/api/v1", openai_api_key="test", gemini_api_key=""))
    seen = []
    def turn(**kw):
        seen.append(kw["model"])
        yield "turn_end", (None, [], "**Fertig.**")
    monkeypatch.setattr(agent, "_stream_openai_compat_turn", turn)
    list(agent.stream_analysis(meta["session_id"], meta, "Hallo?", fallback_model="ersatz"))
    assert seen == ["ersatz"]


def test_schema_prompt_gives_examples_for_text_columns_with_many_values():
    meta = create_demo_session()
    lines = meta["schema_prompt"].splitlines()
    line = next(l for l in lines if '"produktname"' in l)
    big = next(l for l in lines if l.strip().startswith('- "kunden_id"'))
    assert "Quartile" not in big  # Quartile einer Kennung sagen nichts aus
    # Kleine Tabelle (22 Produkte): alle Zeilen stehen vollständig im Prompt statt fünf Beispielen.
    assert "Beispiele" not in line and sum(1 for l in lines if l.startswith("    ") and "|" in l) >= 22


def test_follow_up_context_keeps_full_query_code_and_result_of_recent_answers():
    from services.agent import _build_conversation_input
    long_sql = "SELECT segment, SUM(umsatz) FROM bestellungen WHERE status = 'abgeschlossen' AND " + " AND ".join(
        f"region <> 'R{i}'" for i in range(60)) + " AND segment = 'B2B' GROUP BY 1"
    msgs = [dict(question=f"Alt {i}", sql="SELECT 1", answer="alt") for i in range(5)] + [dict(
        question="Umsatz je Segment?", sql=long_sql, python_code="df = query('SELECT 1')\nresult_df = df",
        answer="**B2B führt.**", artifacts=[dict(table=dict(columns=["segment", "umsatz_eur"],
                                                           rows=[["B2B", 51680.0], ["B2C", 1200.5]]))])]
    text = _build_conversation_input({"messages": msgs}, "und jetzt nur für Nord?")
    assert "segment = 'B2B' GROUP BY 1" in text and "result_df = df" in text
    assert "51680.0" in text and "neu berechnen" in text


def test_compare_can_filter_and_points_to_business_rules():
    from services.storage import update_session_context
    client = TestClient(main.app)
    text = "region;umsatz;status\nNord;100;abgeschlossen\nNord;900;storniert\nSüd;50;abgeschlossen\nSüd;10;abgeschlossen"
    meta = client.post("/api/import/paste", json={"table_name": "verkauf", "text": text}).json()
    path = "/api/sessions/" + meta["session_id"]
    req = {"table": "verkauf", "group": "region", "metric": "umsatz", "method": "sum",
           "filter_column": "status", "filter_value": "abgeschlossen"}
    result = client.post(path + "/compare", json=req).json()
    assert result["table"]["rows"] == [["Nord", 100, 1], ["Süd", 60, 2]]
    assert "status = abgeschlossen" in result["answer"] and "Fachregeln" not in result["answer"]
    update_session_context(meta["session_id"], semantic_context="Umsatz nur mit status = 'abgeschlossen'.")
    plain = client.post(path + "/compare", json={k: v for k, v in req.items() if not k.startswith("filter")}).json()
    assert plain["table"]["rows"][0] == ["Nord", 1000, 2] and "Fachregeln" in plain["answer"]
    bad = client.post(path + "/compare", json={**req, "filter_column": "gibtsnicht"})
    assert bad.status_code == 400


def test_openrouter_key_from_env_is_used_for_openai_compatible_provider(monkeypatch):
    monkeypatch.setattr(config, "_load_persisted_settings", lambda: {"provider": "openai_compatible"})
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    s = config.get_llm_settings()
    assert s["openai_api_key"] == "sk-or-test" and s["openai_base_url"] == "https://openrouter.ai/api/v1"
    assert s["configured"] and config.get_public_llm_settings()["openai_api_key_masked"] != "sk-or-test"


def test_claim_check_covers_counts_and_days():
    from services import insights
    art = dict(table=dict(columns=["kunde", "menge", "kunden"], rows=[["Firma Kunde 051", 19, 79]]),
               sql="SELECT ... WHERE datum >= max_datum - INTERVAL 30 DAY", insights={})
    assert insights.unsupported("Er bestellte 19 Stück. Basis: 79 Kunden der letzten 30 Tage.", [art]) == []
    assert insights.unsupported("Er bestellte 21 Stück, geliefert in 12 Tagen.", [art]) == ["21 Stück", "12 Tagen"]
    assert insights.unsupported("Das kostet 30 €.", [art]) == ["30 €"]  # Zahl aus dem SQL belegt keinen Betrag


def test_excel_title_rows_summary_rows_and_placeholders_are_handled():
    from openpyxl import Workbook
    from services.agent import _build_system_instruction
    wb = Workbook()
    ws = wb.active
    ws.title = "Bericht"
    for row in [["Umsatzbericht 2026", None, None], ["Stand: 30.11.2026", None, None], [None, None, None],
                ["Region", "Produkt", "Umsatz"], ["Nord", "Total Commander", 100], ["Süd", "Tisch", "k.A."],
                ["West", "Stuhl", 50], ["Gesamt", None, 150]]:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    meta = create_session_from_files([("bericht.xlsx", buf.getvalue())])
    res = execute_safe_sql(meta["session_id"], "SELECT region, produkt, umsatz FROM bericht ORDER BY region")
    assert res.columns == ["region", "produkt", "umsatz"]
    assert res.rows == [["Nord", "Total Commander", 100], ["Süd", "Tisch", None], ["West", "Stuhl", 50]]
    kinds = {c["kind"]: c for c in meta["format_checks"]}
    assert "Umsatzbericht 2026" in kinds["header"]["sample"] and "Gesamt" in kinds["summary"]["sample"]
    assert "Ungeklärtes Format" not in _build_system_instruction(meta)


def test_csv_summary_row_is_removed_but_lookalike_names_stay():
    text = "kategorie;umsatz\nTotal Commander;10\nTische;20\nSumme;30\n".encode()
    meta = create_session_from_files([("umsatz.csv", text)])
    res = execute_safe_sql(meta["session_id"], "SELECT kategorie, umsatz FROM umsatz ORDER BY 1")
    assert res.rows == [["Tische", 20], ["Total Commander", 10]]


def test_decompose_change_contributions_add_up_to_total_change():
    import pandas as pd
    from services.stat_tools import decompose_change
    df = pd.DataFrame({"jahr": [2025, 2025, 2025, 2026, 2026, 2026, 2026],
                       "region": ["Nord", "Süd", "West", "Nord", "Süd", "West", "Ost"],
                       "umsatz": [100.0, 50.0, 30.0, 70.0, 80.0, 30.0, 10.0]})
    result, metrics = decompose_change(df, "jahr", "region", "umsatz", unit="€")
    assert list(result.columns) == ["region", "vorher_eur", "nachher_eur", "veraenderung_eur", "anteil_an_veraenderung_pct"]
    assert result["region"].tolist() == ["Süd", "Nord", "Ost", "West"]
    assert result["veraenderung_eur"].tolist() == [30.0, -30.0, 10.0, 0.0]
    assert metrics == {"von": "2025", "bis": "2026", "vorher_eur": 180.0, "nachher_eur": 190.0,
                       "veraenderung_eur": 10.0, "veraenderung_pct": 5.56}
    with pytest.raises(ValueError, match="genau zwei"):
        decompose_change(df.assign(jahr=[2024, 2025, 2025, 2026, 2026, 2026, 2026]), "jahr", "region", "umsatz")


def test_decompose_change_tool_shows_waterfall(monkeypatch):
    from services import agent
    text = "monat;kanal;umsatz\n" + "\n".join(
        f"{m};{k};{v}" for m, k, v in [("2026-10", "Shop", 500), ("2026-10", "Markt", 300), ("2026-10", "B2B", 200),
                                       ("2026-11", "Shop", 350), ("2026-11", "Markt", 320), ("2026-11", "B2B", 260)])
    meta = create_session_from_files([("kanal.csv", text.encode())])
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="c", name="decompose_change", arguments={
                "sql": "SELECT monat, kanal, umsatz FROM kanal", "period": "monat", "segment": "kanal",
                "value": "umsatz", "unit": "€"})], "")
        else:
            yield "turn_end", ("t2", [], "**Umsatz sank um 70 €**, vor allem im Shop (−150 €).")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Warum sank der Umsatz?", client=object())
    chart = msg["artifacts"][0]["chart"]
    assert chart["type"] == "waterfall"
    assert [(d["label"], d["value"]) for d in chart["data"]] == [
        ("2026-10", 1000.0), ("Shop", -150.0), ("B2B", 60.0), ("Markt", 20.0), ("2026-11", 930.0)]
    assert chart["data"][1]["base"] == 850.0 and chart["data"][2]["base"] == 850.0
    assert msg["warning"] is None or "Zahlen" not in msg["warning"]


def test_import_scan_finds_monthly_change_and_concentration():
    text = ("datum;region;umsatz_eur\n2026-09-10;Nord;100\n2026-09-12;Süd;100\n2026-09-14;West;100\n"
            "2026-10-10;Nord;400\n2026-10-12;Süd;100\n2026-10-31;West;100\n2026-11-05;Nord;50\n")
    meta = create_session_from_files([("verkauf.csv", text.encode())])
    found = {f["kind"]: f for f in meta["profile"]["findings"]}
    trend = found["trend"]  # November ist unvollständig und zählt nicht
    assert "600 €" in trend["text"] and "+100 %" in trend["text"] and "Nord (+300 €)" in trend["text"]
    assert "09/2026" in trend["question"] and "10/2026" in trend["question"]
    share = found["concentration"]
    assert "Nord" in share["text"] and "57,9 %" in share["text"] and share["question"]


def test_import_scan_stays_quiet_without_numbers():
    meta = create_session_from_files([("namen.csv", "name;ort\nA;Bremen\nB;Kiel\n".encode())])
    assert meta["profile"]["findings"] == []


def test_sql_hints_help_the_model_before_it_answers():
    from services.sql_hints import query_hints
    demo = create_demo_session()
    sid = demo["session_id"]
    fan = ("SELECT k.region, SUM(b.versandkosten) AS s FROM bestellungen b JOIN bestellpositionen p ON p.bestellung_id = b.id "
           "JOIN kunden k ON k.id = b.kunden_id GROUP BY 1")
    assert any("vervielfacht" in h and "versandkosten" in h for h in query_hints(sid, demo, fan, ["region", "s"], [["Nord", 1.0]]))
    fine = "SELECT k.region, SUM(b.versandkosten) AS s FROM bestellungen b JOIN kunden k ON k.id = b.kunden_id GROUP BY 1"
    assert query_hints(sid, demo, fine, ["region", "s"], [["Nord", 1.0]]) == []
    distinct = ("SELECT COUNT(DISTINCT b.id) AS n FROM bestellungen b JOIN bestellpositionen p ON p.bestellung_id = b.id")
    assert query_hints(sid, demo, distinct, ["n"], [[420]]) == []

    text = "datum;region;quote_pct\n2026-10-03;Nord;10\n2026-11-04;Süd;20\n2026-11-20;Nord;30\n"
    meta = create_session_from_files([("q.csv", text.encode())])
    s2 = meta["session_id"]
    empty = query_hints(s2, meta, "SELECT * FROM q WHERE region = 'nord'", ["datum", "region", "quote_pct"], [])
    assert len(empty) == 1 and "'Nord'" in empty[0]
    assert any("Prozentwerte" in h for h in query_hints(s2, meta, "SELECT AVG(quote_pct) AS a FROM q", ["a"], [[20.0]]))
    month = query_hints(s2, meta, "SELECT date_trunc('month', datum) AS m, COUNT(*) AS n FROM q GROUP BY 1",
                        ["m", "n"], [["2026-10-01", 1], ["2026-11-01", 2]])
    assert any("unvollständig" in h and "2026-11-20" in h for h in month)
    assert query_hints(s2, meta, "SELECT region, COUNT(*) AS n FROM q GROUP BY 1", ["region", "n"], [["Nord", 2]]) == []


def test_claim_check_accepts_thresholds_and_table_sizes():
    from services import insights
    art = dict(table=dict(columns=["klasse", "kunden"], rows=[["5.000 bis 10.000", 31]]), insights={},
               sql="SELECT CASE WHEN u < 5000 THEN 'a' WHEN u BETWEEN 5000 AND 10000 THEN 'b' END, COUNT(*) FROM x "
                   "WHERE datum >= DATE '2026-01-01' - INTERVAL 30 DAY")
    text = "Größte Gruppe: 5.000 bis 10.000 € (31 von 80 Kunden)."
    assert insights.unsupported(text, [art], known_counts=[80]) == []
    assert insights.unsupported(text, [art]) == ["80 Kunden"]
    assert insights.unsupported("Das kostet 30 €.", [art], known_counts=[80]) == ["30 €"]


def test_model_receives_hint_for_filter_without_match(monkeypatch):
    from services import agent
    meta = create_session_from_files([("v.csv", "region;umsatz\nNord;10\nSüd;20\n".encode())])
    payloads = []
    def simulated(client, **kwargs):
        if not kwargs["previous_interaction_id"]:
            yield "turn_end", ("t1", [dict(id="c", name="run_sql", arguments={
                "sql": "SELECT SUM(umsatz) AS u FROM v WHERE region = 'nord'", "purpose": "x"})], "")
        else:
            payloads.append(json.loads(kwargs["input_payload"][0]["result"]))
            yield "turn_end", ("t2", [], "Fertig.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    agent.run_analysis(meta["session_id"], meta, "Umsatz Nord?", client=object())
    assert "'Nord'" in payloads[0]["hinweise"][0]


def test_claim_check_verifies_simple_arithmetic_within_one_result():
    from services import insights
    art = dict(table=dict(columns=["kunde", "umsatz_eur"], rows=[["Kunde 051", 51680.0], ["Kunde 075", 47120.3]]),
               insights={}, sql="SELECT ...")
    assert insights.unsupported("Abstand zu Platz 2: 4.559,70 €, zusammen 98.800,30 €.", [art]) == []
    assert insights.unsupported("Abstand zu Platz 2: 4.559,80 €.", [art]) == ["4.559,80 €"]
    assert insights.unsupported("Platz 1 liegt 9,7 % vor Platz 2.", [art]) == []
    assert insights.unsupported("Platz 1 liegt 10 % vor Platz 2.", [art]) == ["10 %"]  # ohne Nachkommastelle zu grob


def test_claim_check_accepts_column_totals():
    from services import insights
    rows = [[r, v] for r, v in [("Ost", 221731.1), ("Nord", 183703.5), ("West", 113515.55), ("Süd", 104846.85),
                                ("Schweiz", 102070.55), ("Österreich", 93478.3)]]
    art = dict(table=dict(columns=["region", "umsatz_eur"], rows=rows), insights={}, sql="SELECT ...")
    assert insights.unsupported("Gesamt 819.346 € bzw. 819.345,85 €.", [art]) == []
    assert insights.unsupported("Gesamt 919.345,85 €.", [art]) == ["919.345,85 €"]


def test_prompt_has_rules_for_rankings_recommendations_and_reference_bases():
    from services.agent import _build_system_instruction
    text = _build_system_instruction(create_demo_session())
    assert "EMPFEHLUNGEN" in text and "Abweichung vom eigenen Ranking" in text
    assert "Stärke ausbauen" in text and "Lücke schließen" in text and "Bezugsgröße" in text


@pytest.mark.parametrize("raw, expected", [
    ("**Korrektur: Die drei Werte sind berechnet und bestätigt (A −0,9 %)**\n\n- **A:** 1 €",
     "**Die drei Werte sind berechnet und bestätigt (A −0,9 %)**\n\n- **A:** 1 €"),
    ('**Korrigiert: „Nord-Ost" existiert nicht, Nord und Ost getrennt.**\n- x', '**„Nord-Ost" existiert nicht, Nord und Ost getrennt.**\n- x'),
    ("**Korrigierte Antwort:** Umsatz 5 €", "Umsatz 5 €"),
    ("**Korrekturbuchungen machen 3 % aus**", "**Korrekturbuchungen machen 3 % aus**"),
])
def test_review_wording_does_not_leak_into_the_answer(raw, expected):
    from services.agent import _strip_review_wording
    assert _strip_review_wording(raw) == expected


def test_claim_check_accepts_quantities_quoted_from_text_columns():
    from services import insights
    rows = [["Siemens", "14 Tage 2% Skonto, 30 Tage netto", "A (98/100)"],
            ["Bremische Metall", "14 Tage netto", "B (88/100)"]]
    art = dict(table=dict(columns=["firmenname", "zahlungskonditionen", "bewertung"], rows=rows), insights={},
               sql="SELECT firmenname, zahlungskonditionen, bewertung FROM lieferanten")
    assert insights.unsupported("Siemens gibt 2 % Skonto bei 14 Tagen, sonst 30 Tage netto.", [art]) == []
    assert insights.unsupported("Bremische Metall verlangt 45 Tage netto.", [art]) == ["45 Tage"]


def test_prompt_has_rule_for_missing_links_between_tables():
    from services.agent import _build_system_instruction
    text = _build_system_instruction(create_demo_session())
    assert "FEHLENDE VERKNÜPFUNG" in text and "als Annahme" in text


def test_sql_hint_for_table_without_link_suggests_mapping_as_assumption():
    from services.sql_hints import query_hints
    cols = lambda *names: [{"name": n} for n in names]
    meta = {"profile": {
        "tables": [{"name": "lieferanten", "columns": cols("lieferanten_id", "warengruppe", "bewertung")},
                   {"name": "produkte", "columns": cols("artikel_id", "kategorie", "preis")},
                   {"name": "positionen", "columns": cols("artikel_id", "wert")}],
        "relationships": [{"from_table": "positionen", "from_column": "artikel_id",
                           "to_table": "produkte", "to_column": "artikel_id"}]}}
    hints = query_hints("x", meta, "SELECT * FROM lieferanten", ["lieferanten_id"], [["L1"]])
    assert any("keiner anderen Tabelle" in h and "produkte.kategorie" in h and "Annahme" in h for h in hints)
    assert not any("keiner anderen Tabelle" in h
                   for h in query_hints("x", meta, "SELECT * FROM produkte", ["artikel_id"], [["A1"]]))


def test_claim_check_accepts_share_of_column_total():
    from services import insights
    rows = [["Fördertechnik", 778475.4], ["Qualitätssicherung", 307038.0]] + [[f"K{i}", 70000.0 + i] for i in range(32)]
    art = dict(table=dict(columns=["kategorie", "umsatz_eur"], rows=rows), insights={}, sql="SELECT ...")
    total = sum(r[1] for r in rows)
    share = f"{778475.4 / total * 100:.1f}".replace(".", ",")
    assert insights.unsupported(f"Fördertechnik macht {share} % des Umsatzes aus.", [art]) == []
    assert insights.unsupported("Fördertechnik macht 41,7 % des Umsatzes aus.", [art]) == ["41,7 %"]


def test_claim_check_accepts_combined_share_of_two_rows():
    from services import insights
    rows = [["Fördertechnik", 778475.4], ["Qualitätssicherung", 307038.0], ["Steuerung", 921250.5],
            ["Rest", 1291804.39]]
    art = dict(table=dict(columns=["kategorie", "umsatz_eur"], rows=rows), insights={}, sql="SELECT ...")
    assert insights.unsupported("Zusammen 32,9 % des Umsatzes.", [art]) == []
    assert insights.unsupported("Zusammen 38,4 % des Umsatzes.", [art]) == ["38,4 %"]


@pytest.mark.parametrize("sql", ["SELECT 'abc", 'SELECT 1 AS "x'])
def test_unterminated_sql_returns_error_to_model_instead_of_crashing(sql):
    from services.sql_guard import execute_safe_sql
    from services.sql_hints import query_hints
    from services.storage import load_meta
    sid = create_demo_session()["session_id"]
    res = execute_safe_sql(sid, sql)
    assert res.error and "SQL" in res.error
    assert query_hints(sid, load_meta(sid), sql, [], []) == []


def test_claude_requests_mark_system_prompt_and_last_message_for_caching():
    from services.agent import _with_cache_breakpoints
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "Frage"},
            {"role": "assistant", "content": None, "tool_calls": []}, {"role": "tool", "tool_call_id": "1", "content": "R"}]
    out = _with_cache_breakpoints("anthropic/claude-sonnet-5.5", msgs)
    assert out[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert out[3]["content"][0]["text"] == "R" and out[3]["content"][0]["cache_control"]
    assert out[1]["content"] == "Frage" and msgs[0]["content"] == "S"
    assert _with_cache_breakpoints("deepseek/deepseek-v4.1-flash", msgs) is msgs


def test_table_cut_at_excel_row_limit_is_reported_and_told_to_model():
    from services.agent import _build_system_instruction
    n = 65535
    raw = ("id,menge,datum\n" + "".join(f"{i},{i % 7},2014-01-{i % 28 + 1:02d}\n" for i in range(n))).encode()
    meta = create_session_from_files([("export.csv", raw)])
    issues = meta["data_health"]["issues"]
    assert issues[0]["category"] == "truncated" and "genau 65.535 Zeilen, die Höchstgrenze" in issues[0]["message"]
    assert "abgeschnitten" in _build_system_instruction(meta)


def test_expected_gaps_do_not_crush_data_health_score():
    n = 200
    rows = ["id,name,farbe,groesse,gewicht,stil,klasse,linie,sellenddate,scrapreasonid,bemerkung"]
    for i in range(n):
        gap = i % 3 != 0  # zwei Drittel leer
        rows.append(f"{i},P{i}," + ",".join(["" if gap else f"x{i}"] * 6) + ("," if gap else f",2014-01-{i % 28 + 1:02d}")
                    + ("," if gap else f",{i}") + ("," if gap else f",ok{i}"))
    meta = create_session_from_files([("produkte.csv", "\n".join(rows).encode())])
    health = meta["data_health"]
    by_col = {i["column"]: i for i in health["issues"] if i["category"] == "missing_values"}
    assert by_col["sellenddate"]["severity"] == "info" and by_col["scrapreasonid"]["severity"] == "info"
    assert by_col["farbe"]["severity"] == "high"
    assert health["score"] >= 80


def test_currency_is_only_shown_when_the_data_names_one():
    from services.agent import _build_system_instruction
    from services.chart import session_currency, with_currency
    english = {"profile": {"tables": [{"name": "po", "columns": [{"name": "unitprice"}, {"name": "linetotal"}]}]}}
    german = {"profile": {"tables": [{"name": "b", "columns": [{"name": "umsatz"}]}]}}
    euro_suffix = {"profile": {"tables": [{"name": "r", "columns": [{"name": "nettobetrag_eur"}]}]}}
    assert session_currency(english) == "" and session_currency(german) == "€" and session_currency(euro_suffix) == "€"
    assert session_currency({**english, "semantic_context": "Alle Beträge in USD."}) == "USD"
    cfg = {"units": {"umsatz": "currency", "menge": "number"}, "kpis": [{"label": "umsatz", "unit": "currency"}]}
    out = with_currency(cfg, "")
    assert out["units"]["umsatz"] == "money" and out["kpis"][0]["unit"] == "money" and out["units"]["menge"] == "number"
    assert with_currency(cfg, "USD")["units"]["umsatz"] == "USD" and with_currency(cfg, "€") == cfg
    assert "kein Währungszeichen" in _build_system_instruction({**english, "schema_prompt": ""})
    assert "kein Währungszeichen" not in _build_system_instruction({**german, "schema_prompt": ""})


def _positions_csv() -> bytes:
    # Wie WeserTech: viele Stück-Positionen mit hohem Wert, wenige Stunden-Positionen mit großer Menge.
    rows = ["positions_id,menge,einheit,einzelpreis_netto_eur,positionswert_netto_eur"]
    for i in range(60):
        rows.append(f"P{i},{i % 6 + 2},Stück,900,{(i % 6 + 2) * 900}")
    for i in range(12):
        rows.append(f"S{i},{40 + i * 5},Stunde,95,{(40 + i * 5) * 95}")
    for i in range(8):
        rows.append(f"J{i},1,Jahr,4800,4800")
    return "\n".join(rows).encode()


def test_quick_scan_prefers_money_and_never_sums_quantities_across_units():
    meta = create_session_from_files([("positionen.csv", _positions_csv())])
    texts = [f["text"] for f in meta["profile"]["findings"] if f["kind"] == "concentration"]
    assert texts and all("Menge" not in t for t in texts)
    assert any(t.startswith("Stück:") and "Positionswert" in t for t in texts)


def test_skipped_title_row_note_has_no_nan():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Profil"
    for row in [["Stammdaten & Kennzahlen", None], [None, None], ["Feld", "Wert"], ["Firma", "WeserTech"], ["Ort", "Bremen"]]:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    meta = create_session_from_files([("profil.xlsx", buf.getvalue())])
    header = next(c for c in meta["format_checks"] if c["kind"] == "header")
    assert "Stammdaten & Kennzahlen" in header["sample"] and "nan" not in header["sample"].lower()


def test_gaps_tied_to_a_category_and_outliers_across_units_are_not_flagged_as_errors():
    rows = ["artikel_id,kategorie,einheit,lagerbestand"]
    for i in range(15):
        rows.append(f"A{i},Technik,Stück,{10 + i}")
    for i in range(5):
        rows.append(f"D{i},Dienstleistung,Stunde,-")
    meta = create_session_from_files([("produkte.csv", "\n".join(rows).encode()),
                                      ("positionen.csv", _positions_csv())])
    issues = meta["data_health"]["issues"]
    gap = next(i for i in issues if i["column"] == "lagerbestand")
    assert gap["severity"] == "info" and "Dienstleistung" in gap["message"]
    assert not [i for i in issues if i["category"] == "outliers" and i["column"] == "menge"]


def _profile_and_orders_xlsx(stated: str) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Unternehmensprofil"
    for row in [["Stammdaten", None], [None, None], ["Feld", "Wert"], ["Unternehmensname", "Muster GmbH"],
                ["Mitarbeitende", 35], ["Jahresumsatz (2025)", stated]]:
        ws.append(row)
    orders = wb.create_sheet("Auftraege")
    orders.append(["Auftrags_ID", "Auftragsdatum", "Nettobetrag_EUR", "Bruttobetrag_EUR"])
    for i in range(24):
        orders.append([f"A{i}", f"2025-{i % 12 + 1:02d}-15" if i < 18 else f"2026-{i % 12 + 1:02d}-15", 100000, 119000])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_stated_annual_revenue_is_checked_against_order_totals():
    from services.agent import _build_system_instruction
    meta = create_session_from_files([("firma.xlsx", _profile_and_orders_xlsx("8.420.000,00 €"))])
    issue = next(i for i in meta["data_health"]["issues"] if i["category"] == "revenue_mismatch")
    assert issue["severity"] == "high"
    assert "8.420.000" in issue["message"] and "1.800.000" in issue["message"] and "21,4 %" in issue["message"]
    assert "21,4 %" in _build_system_instruction(meta)
    ok = create_session_from_files([("firma.xlsx", _profile_and_orders_xlsx("1.850.000 €"))])
    assert not [i for i in ok["data_health"]["issues"] if i["category"] == "revenue_mismatch"]


def test_starter_questions_use_business_columns_not_ids():
    pos = ["positions_id,auftrags_id,pos_nr,menge,einheit,positionswert_netto_eur"]
    for i in range(120):
        pos.append(f"P{i},A{i % 40},{i % 3 + 1},{i % 5 + 1},Stück,{(i % 5 + 1) * 100}")
    orders = ["auftrags_id,kunden_id,kundenname,auftragsdatum,nettobetrag_eur,status"]
    for i in range(40):
        orders.append(f"A{i},K{i % 6},Kunde {i % 6},{2025 + i % 2}-{i % 12 + 1:02d}-10,{1000 + i * 37},Bezahlt")
    meta = create_session_from_files([("positionen.csv", "\n".join(pos).encode()),
                                      ("auftraege.csv", "\n".join(orders).encode())])
    qs = meta["starter_questions"]
    assert qs and not [q for q in qs if "_" in q or "pos nr" in q.lower()]
    assert any("Nettobetrag" in q and "Kundenname" in q for q in qs)
    assert any("2026 gegenüber 2025" in q for q in qs)


def test_check_queries_are_not_shown_as_result_tabs():
    from services.agent import _shows_as_result
    assert not _shows_as_result({"purpose": "Prüfen, ob es Transaktionsdaten mit Lieferantenbezug gibt"}, False)
    assert not _shows_as_result({"purpose": "Kontrolle der Summen", "is_final": True}, False)
    assert not _shows_as_result({"title": "Umsatz je Monat", "is_final": False}, False)
    assert not _shows_as_result({"title": "Umsatz je Monat"}, True)
    assert _shows_as_result({"title": "Umsatz je Monat", "purpose": "Prüfen, wie sich der Umsatz entwickelt"}, False)
    assert _shows_as_result({"purpose": "Umsatz je Region"}, False)


def test_schema_prompt_shows_small_tables_whole_and_exact_compact_numbers():
    profile = ["feld,wert", "Unternehmensname,Muster GmbH", "Jahresumsatz (2025),\"8.420.000,00 €\"", "Mitarbeitende,35"]
    kunden = ["kunden_id,name"] + [f"K{i},Kunde {i}" for i in range(5)]
    orders = ["auftrags_id,kunden_id,nettobetrag_eur"] + [f"A{i},K{i % 5},{1000 + i / 3:.4f}" for i in range(85)]
    meta = create_session_from_files([("profil.csv", "\n".join(profile).encode()),
                                      ("kunden.csv", "\n".join(kunden).encode()),
                                      ("auftraege.csv", "\n".join(orders).encode())])
    prompt = meta["schema_prompt"]
    assert "Jahresumsatz (2025) | 8.420.000,00 €" in prompt
    assert '"auftrags_id" (VARCHAR, 85 eindeutig' in prompt and "~" not in prompt
    assert not re.search(r"\d\.\d{5,}", prompt)
    join = next(line for line in prompt.splitlines() if 'JOIN "kunden"' in line)
    assert "alle Werte haben ein Gegenstück" in join


def test_reanalyze_refreshes_profile_without_reimport():
    from services.storage import load_meta, save_meta
    meta = create_session_from_files([("firma.xlsx", _profile_and_orders_xlsx("8.420.000,00 €"))])
    sid = meta["session_id"]
    stale = load_meta(sid)
    stale["data_health"] = {"score": 15, "issues": []}
    stale["schema_prompt"] = "alt"
    stale["starter_questions"] = ["Vergleiche pos_nr nach artikel_id?"]
    stale["messages"] = [{"id": "m1", "question": "Frage", "answer": "Antwort"}]
    save_meta(sid, stale)
    res = TestClient(main.app).post(f"/api/sessions/{sid}/reanalyze")
    assert res.status_code == 200
    body = res.json()
    assert any(i["category"] == "revenue_mismatch" for i in body["data_health"]["issues"])
    assert body["schema_prompt"] != "alt" and "pos_nr" not in " ".join(body["starter_questions"])
    assert load_meta(sid)["messages"][0]["id"] == "m1"
    assert TestClient(main.app).post("/api/sessions/00000000-0000-0000-0000-000000000000/reanalyze").status_code == 404


def test_answer_records_duration_tokens_and_cost(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    turns = []
    def simulated(client, **kwargs):
        turns.append(kwargs)
        yield "usage", {"prompt_tokens": 1000, "completion_tokens": 50, "cost": 0.002,
                        "prompt_tokens_details": {"cached_tokens": 800}}
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte"})], "")
        else:
            yield "turn_end", ("t2", [], "**Die Summe ist 6.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    usage = msg["usage"]
    assert usage["requests"] == 2 and usage["prompt_tokens"] == 2000 and usage["cached_tokens"] == 1600
    assert usage["completion_tokens"] == 100 and usage["cost"] == pytest.approx(0.004)
    assert usage["total_ms"] >= usage["llm_ms"] >= 0 and usage["tool_result_chars"] > 0


def test_openai_stream_reports_usage_from_final_chunk(monkeypatch):
    from services import agent
    import httpx
    sse = ('data: {"choices":[{"delta":{"content":"Hallo"}}]}\n\n'
           'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":12,"completion_tokens":3,"cost":0.0001}}\n\n'
           'data: [DONE]\n\n')
    client = httpx.Client
    monkeypatch.setattr(agent.httpx, "Client", lambda **kw: client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, content=sse.encode())), **kw))
    events = list(agent._stream_openai_compat_turn(base_url="https://x.test/v1", api_key="k", model="m",
                                                   messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert ("usage", {"prompt_tokens": 12, "completion_tokens": 3, "cost": 0.0001}) in events


def test_eval_suite_recognizes_rounded_german_numbers():
    from eval_real import mentions_value
    assert mentions_value("Auftragseingang 1,49 Mio. €", 1_490_123.4)
    assert mentions_value("Summe: 1.490.123,40 €", 1_490_123.4)
    assert not mentions_value("Auftragseingang 1,6 Mio. €", 1_490_123.4)
    assert not mentions_value("Vergleich 2026 zu 2025", 1_490_123.4)


def test_claim_check_accepts_gap_between_two_rows_of_a_long_ranking():
    from services import insights
    rows = [[f"Kunde {i}", 390686.16 - i * 37888.51 - (i > 1) * 1000, 10 - i % 5] for i in range(20)]
    art = {"table": {"columns": ["kundenname", "nettobetrag_eur", "anzahl_auftraege"], "rows": rows}}
    assert insights.unsupported("Abstand zum Zweiten: 37.888,51 €.", [art]) == []
    assert insights.unsupported("Abstand zum Zweiten: 37.000,00 €.", [art]) == ["37.000,00 €"]


def test_facts_from_small_tables_in_the_prompt_count_as_evidence(monkeypatch):
    from services import agent
    meta = create_session_from_files([("firma.xlsx", _profile_and_orders_xlsx("8.420.000,00 €"))])
    turns = []
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={
                "sql": "SELECT sum(nettobetrag_eur) AS summe_eur FROM auftraege WHERE year(auftragsdatum) = 2025"})], "")
        else:
            yield "turn_end", ("t2", [], "**Die Aufträge 2025 ergeben 1.800.000,00 €, das Profil nennt 8.420.000,00 €.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Passt der Umsatz?", client=object())
    assert len(turns) == 2 and not any(s["tool"] == "review" for s in msg["steps"])


def test_tool_call_markup_in_answer_text_is_never_shown(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    turns = []
    leak = '<｜DSML｜ calls>\n<｜DSML｜ invoke name="run_sql">\n<｜DSML｜ parameter name="sql">SELECT 1'
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte"})], "")
        elif len(turns) == 2:
            yield "turn_end", ("t2", [], leak)
        else:
            assert kwargs["tools"] == []
            yield "turn_end", ("t3", [], "**Die Summe ist 6.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "**Die Summe ist 6.**" and "DSML" not in msg["answer"] and len(turns) == 3


def test_amounts_from_data_quality_notes_in_the_prompt_count_as_evidence():
    from services import agent, insights
    meta = create_session_from_files([("firma.xlsx", _profile_and_orders_xlsx("8.420.000,00 €"))])
    note = next(i["message"] for i in meta["data_health"]["issues"] if i.get("category") == "revenue_mismatch")
    amount = re.search(r"beträgt ([\d.]+ €)", note).group(1)
    assert insights.unsupported(f"Die Aufträge 2025 ergeben {amount}.", agent._prompt_evidence(meta)) == []


def test_compare_groups_tool_handles_more_than_50000_rows():
    """Der Gruppenvergleich darf bei großen Tabellen nicht an der Python-Grenze von 50.000 Zeilen scheitern."""
    from services.agent import _compare_code
    from services.python_sandbox import execute_safe_python
    rows = "\n".join(f"{'Nord' if i % 3 else 'Sued'};{10 + (i % 7) + (2 if i % 3 == 0 else 0)}" for i in range(60_000))
    meta = create_session_from_files([("gross.csv", ("region;wert\n" + rows).encode())])
    code = _compare_code({"sql": "SELECT region, wert FROM gross", "value": "wert", "group": "region", "measure": "mean"})
    res = execute_safe_python(meta["session_id"], code)
    assert res.error is None, res.error
    assert res.stat_test["verdict"] == "yes"
    assert any("Stichprobe" in n and "60.000" in n for n in res.stat_test["notes"])


def test_openai_request_limits_output_tokens(monkeypatch):
    """Ohne max_tokens reserviert OpenRouter die volle Ausgabelänge des Modells und lehnt bei wenig Guthaben ab."""
    from services import agent
    import httpx
    bodies = []
    sse = 'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'

    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, content=sse.encode())
    client = httpx.Client
    monkeypatch.setattr(agent.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    list(agent._stream_openai_compat_turn(base_url="https://x.test/v1", api_key="k", model="m",
                                          messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert bodies[0]["max_tokens"] == config.MAX_OUTPUT_TOKENS


_LARGE_CSV_CASES = [
    "kunde;plz;umsatz;anteil;rabatt_quote;datum;zeit;leer;menge;mix;preis\n"
    "A;01234;1.234,56 €;11%;0,25;31.12.2025;2025-12-31 10:00:00;;5;10 CHF;15 CHF\n"
    "B;20095;k.A.;20%;0,5;01.01.2026;2026-01-01 08:30:00;;7;20 EUR;17 CHF\n"
    "Gesamt;;1.234,56 €;;;;;;12;;\n"
    "C;28195;99,10 €;5%;0;15.02.2026;2026-02-15 12:00:00;;;30 EUR;19 CHF\n",
    "artikel,stück,preis,code\nx,1.234,\"1,234.50\",007\ny,2.000,99.00,008\nz,3.500,\"12,000.00\",009\n",
    "monat;umsatz_eur;notiz;anzahl\n2025-01;1200;-;3\n2025-02;;n/a;4\n2025-03;1000,5;ok;\n;;;\n2025-04;7,25;x;99999999999999999999\n",
    "betrag;bestelldatum\n10 USD;1/2/2024\n20 USD;3/4/2024\n",  # Dollar und freie Datumsangaben: pandas-Weg
]


@pytest.mark.parametrize("text", _LARGE_CSV_CASES)
def test_large_csv_path_matches_pandas_path(text, monkeypatch):
    """Der DuckDB-Weg für große CSV-Dateien muss dieselben Tabellen, Typen und Prüfhinweise liefern."""
    from services import ingest
    from services.storage import open_readonly
    results, native = [], []
    real = ingest._ingest_large_csv
    monkeypatch.setattr(ingest, "_ingest_large_csv", lambda *a: native.append(real(*a)) or native[-1])
    for limit in (10**12, 0):  # erst pandas-Weg, dann DuckDB-Weg
        monkeypatch.setattr(ingest, "_LARGE_CSV_BYTES", limit)
        meta = create_session_from_files([("daten.csv", text.encode())])
        with open_readonly(meta["session_id"]) as conn:
            desc = conn.execute('DESCRIBE "daten"').fetchall()
            rows = conn.execute('SELECT * FROM "daten"').fetchall()
        checks = sorted(json.dumps(c, sort_keys=True, ensure_ascii=False) for c in meta.get("format_checks", []))
        results.append(([(d[0], d[1]) for d in desc], rows, checks))
    assert results[1] == results[0]
    assert bool(native[0]) is ("USD" not in text)  # der DuckDB-Weg wurde wirklich genommen


def test_sql_hint_warns_when_year_comparison_includes_incomplete_last_year():
    """Jahresvergleich über eine Monatstabelle (Monatserster), deren Daten laut Auftragstabelle mitten im Dezember enden."""
    from services.sql_hints import query_hints
    months = "monat;umsatz_eur\n" + "".join(f"{y}-{m:02d}-01;100\n" for y in (2025, 2026) for m in range(1, 13))
    # Lieferdaten reichen ins Folgejahr und dürfen das Datenende nicht verschieben
    orders = "auftrag;datum;lieferdatum;betrag_eur\n1;2025-01-05;2025-01-20;10\n2;2026-12-03;2027-02-04;20\n"
    meta = create_session_from_files([("monate.csv", months.encode()), ("auftraege.csv", orders.encode())])
    sid = meta["session_id"]
    year = query_hints(sid, meta, "SELECT STRFTIME(monat, '%Y') AS jahr, SUM(umsatz_eur) AS u FROM monate GROUP BY 1",
                       ["jahr", "u"], [["2025", 1200], ["2026", 1200]])
    assert any("2026" in h and "2026-12-03" in h and "Januar bis November" in h for h in year)
    assert not any("2027" in h for h in year)
    filtered = ("SELECT SUM(umsatz_eur) FILTER (WHERE STRFTIME(monat, '%Y') = '2025') AS u25, "
                "SUM(umsatz_eur) FILTER (WHERE STRFTIME(monat, '%Y') = '2026') AS u26 FROM monate")
    assert any("2026-12-03" in h for h in query_hints(sid, meta, filtered, ["u25", "u26"], [[1200, 1200]]))
    full = "auftrag;datum;betrag_eur\n1;2025-01-05;10\n2;2026-12-30;20\n"
    meta2 = create_session_from_files([("monate.csv", months.encode()), ("auftraege.csv", full.encode())])
    assert query_hints(meta2["session_id"], meta2, "SELECT YEAR(monat) AS jahr, SUM(umsatz_eur) AS u FROM monate GROUP BY 1",
                       ["jahr", "u"], [[2025, 1200], [2026, 1200]]) == []


@pytest.mark.parametrize("last_turn", ["markup", "call"])
def test_answer_is_written_from_results_when_step_limit_is_reached(monkeypatch, last_turn):
    """Am Schrittlimit (keine Werkzeuge mehr) schreibt das Modell einen Aufruf als Text oder ruft trotzdem ein
    Werkzeug auf. Dann soll die Antwort aus den berechneten Ergebnissen entstehen, nicht nur ein Diagrammtitel."""
    from services import agent
    monkeypatch.setattr(config, "MAX_AGENT_TOOL_STEPS", 2)
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    turns = []
    call = dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte", "title": "Summe der Mengen",
                                                   "is_final": True})
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if kwargs["tools"]:
            yield "turn_end", (f"t{len(turns)}", [call], "")
        elif kwargs["previous_interaction_id"]:
            if last_turn == "markup":
                yield "turn_end", ("tx", [], '<｜DSML｜ invoke name="run_sql">SELECT 1')
            else:
                yield "turn_end", ("tx", [call], "")
        else:
            assert "Ergebnisse der Werkzeuge" in str(kwargs["input_payload"])
            yield "turn_end", ("fresh", [], "**Die Summe ist 6.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "**Die Summe ist 6.**"
    assert not msg.get("warning")


def test_working_note_at_step_limit_is_replaced_by_an_answer(monkeypatch):
    """Am Schrittlimit schreibt das Modell manchmal eine Arbeitsnotiz ("Ich rechne sie neu") statt der Antwort."""
    from services import agent
    monkeypatch.setattr(config, "MAX_AGENT_TOOL_STEPS", 2)
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    call = dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte", "title": "Summe der Mengen",
                                                   "is_final": True})
    def simulated(client, **kwargs):
        if kwargs["tools"]:
            yield "turn_end", ("t", [call], "")
        elif kwargs["previous_interaction_id"]:
            yield "turn_end", ("tx", [], "Die zweite Abfrage war fehlerhaft. Ich rechne sie neu.")
        else:
            yield "turn_end", ("fresh", [], "**Die Summe ist 6.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "**Die Summe ist 6.**"


def test_plain_answer_before_step_limit_is_kept(monkeypatch):
    from services import agent
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    turns = []
    def simulated(client, **kwargs):
        turns.append(kwargs)
        if len(turns) == 1:
            yield "turn_end", ("t1", [dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte"})], "")
        else:
            yield "turn_end", ("t2", [], "Die Summe ist 6.")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "Die Summe ist 6." and len(turns) == 2


def test_claim_check_accepts_round_thresholds_in_the_text():
    """'drei Aufträge über 100.000 €' beschreibt eine Schwelle, kein Rechenergebnis."""
    from services import insights
    art = dict(table=dict(columns=["auftrag", "nettobetrag_eur"], rows=[["A", 124800.0], ["B", 118675.9], ["C", 116422.0]]),
               insights={}, sql="SELECT auftrag, nettobetrag_eur FROM auftraege ORDER BY 2 DESC LIMIT 3")
    assert insights.unsupported("Drei Aufträge über 100.000 € tragen den Monat.", [art]) == []
    assert insights.unsupported("Kein Auftrag lag unter 5.000 € oder bei mehr als 20 %.", [art]) == []
    # Nicht runde Beträge hinter "über" bleiben Behauptungen, die belegt sein müssen.
    assert insights.unsupported("Der Umsatz lag über 123.456 €.", [art]) == ["123.456 €"]
    # Runde Beträge ohne Schwellenwort auch.
    assert insights.unsupported("Der Umsatz betrug 100.000 €.", [art]) == ["100.000 €"]


def test_empty_rewrite_at_step_limit_is_retried_once(monkeypatch):
    from services import agent
    monkeypatch.setattr(config, "MAX_AGENT_TOOL_STEPS", 2)
    meta = create_session_from_files([("werte.csv", b"menge\n2\n4")])
    call = dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(menge) AS gesamt FROM werte", "title": "Summe der Mengen",
                                                   "is_final": True})
    fresh = []
    def simulated(client, **kwargs):
        if kwargs["tools"]:
            yield "turn_end", ("t", [call], "")
        elif kwargs["previous_interaction_id"]:
            yield "turn_end", ("tx", [], '<｜DSML｜ invoke name="run_sql">SELECT 1')
        else:
            fresh.append(kwargs)
            yield "turn_end", ("fresh", [], "" if len(fresh) == 1 else "**Die Summe ist 6.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "**Die Summe ist 6.**" and len(fresh) == 2


def test_claim_check_accepts_sum_of_largest_values_and_rounded_amounts():
    from services import insights
    art = dict(table=dict(columns=["auftrag", "nettobetrag_eur"],
                          rows=[["A", 124800.0], ["B", 118675.9], ["C", 116422.0], ["D", 40000.0], ["E", 20000.0]]),
               insights={}, sql="SELECT auftrag, nettobetrag_eur FROM auftraege")
    # Die drei größten zusammen
    assert insights.unsupported("Drei Aufträge tragen 359.897,90 €.", [art]) == []
    # Auf Tausender gerundet: 118.675,90 € als "119.000 €"
    assert insights.unsupported("Der zweitgrößte Auftrag hat rund 119.000 €.", [art]) == []
    # Falsche Werte bleiben auffällig
    assert insights.unsupported("Drei Aufträge tragen 352.897,90 €.", [art]) == ["352.897,90 €"]
    assert insights.unsupported("Der Auftrag hat 117.000 €.", [art]) == ["117.000 €"]


def test_wrong_numbers_at_step_limit_are_rewritten_from_results(monkeypatch):
    """Am Schrittlimit gibt es keine Nachrechenrunde mehr. Abschreibfehler sollen trotzdem nicht stehen bleiben."""
    from services import agent
    monkeypatch.setattr(config, "MAX_AGENT_TOOL_STEPS", 2)
    meta = create_session_from_files([("werte.csv", b"betrag_eur\n2\n4")])
    call = dict(id="f", name="run_sql", arguments={"sql": "SELECT sum(betrag_eur) AS gesamt_eur FROM werte",
                                                   "title": "Summe", "is_final": True})
    fresh = []
    def simulated(client, **kwargs):
        if kwargs["tools"]:
            yield "turn_end", ("t", [call], "")
        elif kwargs["previous_interaction_id"]:
            yield "turn_end", ("tx", [], "**Die Summe beträgt 7,00 €.**")
        else:
            fresh.append(kwargs)
            assert "7,00 €" in str(kwargs["input_payload"])
            yield "turn_end", ("fresh", [], "**Die Summe beträgt 6,00 €.**")
    monkeypatch.setattr(agent, "_stream_gemini_turn", simulated)
    msg = agent.run_analysis(meta["session_id"], meta, "Summe?", client=object())
    assert msg["answer"] == "**Die Summe beträgt 6,00 €.**" and len(fresh) == 1
    assert "Nicht durch die Rechenergebnisse belegt" not in (msg.get("warning") or "")


def test_compare_periods_cuts_both_years_to_the_same_months():
    from services.stat_tools import compare_periods
    months = pd.date_range("2025-01-01", "2026-12-01", freq="MS")
    df = pd.DataFrame({"monat": months, "umsatz": [100.0] * 11 + [500.0] + [90.0] * 11 + [5.0]})
    table, metrics = compare_periods(df, "monat", ["umsatz"], unit="€", end="2026-12-03")
    row = table.iloc[0]
    assert metrics["zeitraum"] == "Januar bis November"
    assert row["jahr_2025_eur"] == 1100.0 and row["jahr_2026_eur"] == 990.0
    assert row["veraenderung_eur"] == -110.0 and row["veraenderung_pct"] == -10.0


def test_compare_periods_uses_full_years_when_the_last_year_is_complete():
    from services.stat_tools import compare_periods
    days = pd.date_range("2024-01-01", "2025-12-31", freq="D")
    df = pd.DataFrame({"datum": days, "menge": 1.0})
    table, metrics = compare_periods(df, "datum", ["menge"], end="2025-12-31")
    assert metrics["zeitraum"] == "ganzes Jahr"
    assert table.iloc[0]["jahr_2024"] == 366.0 and table.iloc[0]["jahr_2025"] == 365.0


def test_compare_periods_on_daily_data_ending_mid_month_uses_complete_months():
    from services.stat_tools import compare_periods
    days = pd.date_range("2025-01-01", "2026-03-10", freq="D")
    df = pd.DataFrame({"datum": days, "menge": 1.0})
    table, metrics = compare_periods(df, "datum", ["menge"], end="2026-03-10")
    assert metrics["zeitraum"] == "Januar bis Februar"
    assert table.iloc[0]["jahr_2025"] == 59.0 and table.iloc[0]["jahr_2026"] == 59.0


def test_agent_offers_compare_periods_with_data_end_from_the_session():
    from services import agent
    assert any(t["name"] == "compare_periods" for t in agent._build_tools())
    meta = {"profile": {"tables": [
        {"name": "auftraege", "columns": [{"name": "auftragsdatum", "is_temporal": True, "max": "2026-12-03"},
                                          {"name": "lieferdatum", "is_temporal": True, "max": "2027-01-20"}]},
        {"name": "monate", "columns": [{"name": "monat", "is_temporal": True, "max": "2026-12-01"}]}]}}
    code = agent._periods_code({"sql": "SELECT monat, umsatz FROM monate", "date": "monat", "values": ["umsatz"],
                                "unit": "€"}, meta)
    assert "'2026-12-03'" in code and "compare_periods(" in code


def test_compare_periods_runs_in_the_sandbox():
    from services import agent
    from services.python_sandbox import execute_safe_python
    rows = "\n".join(f"{m:%Y-%m-%d},{v}" for m, v in zip(pd.date_range("2025-01-01", "2026-12-01", freq="MS"),
                                                          [100] * 11 + [500] + [90] * 11 + [5]))
    meta = create_session_from_files([("monate.csv", ("monat,umsatz_eur\n" + rows).encode())])
    code = agent._periods_code({"sql": "SELECT monat, umsatz_eur FROM monate", "date": "monat", "values": ["umsatz_eur"],
                                "unit": "€"}, {"profile": {"tables": [{"name": "x", "columns": [
                                    {"name": "d", "is_temporal": True, "max": "2026-12-03"}]}]}})
    res = execute_safe_python(meta["session_id"], code)
    assert not res.error, res.error
    assert res.rows[0][2:6] == [1100.0, 990.0, -110.0, -10.0]
