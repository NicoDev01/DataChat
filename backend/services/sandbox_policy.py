"""Gemeinsame Regeln der Python-Sandbox (AST-Prüfung im Backend und Laufzeitschutz im Worker).

Bewusst ohne Seiteneffekte: Der Worker importiert dieses Modul, ohne config (und damit .env-Secrets) zu laden.
"""
from __future__ import annotations

import os
import sys

# Module und alle Untermodule (Präfix-Regel) dürfen importiert werden.
ALLOWED_IMPORTS = (
    "math", "statistics", "datetime", "collections", "itertools", "json", "re",
    "numpy", "pandas", "scipy",
    "statsmodels.api", "statsmodels.formula.api", "statsmodels.stats", "statsmodels.tsa",
    "statsmodels.regression", "statsmodels.discrete", "statsmodels.genmod",
    "sklearn.cluster", "sklearn.preprocessing", "sklearn.linear_model", "sklearn.metrics",
    "sklearn.decomposition", "sklearn.ensemble", "sklearn.model_selection", "sklearn.tree",
    "sklearn.neighbors", "sklearn.mixture", "sklearn.inspection",
)

# Attributnamen, über die Bibliotheken Dateien, Netzwerk oder Prozesse erreichen.
BLOCKED_ATTRIBUTES = frozenset({
    "os", "sys", "subprocess", "ctypes", "ctypeslib", "builtins", "importlib", "io", "iolib", "pickle",
    "shutil", "socket", "urllib", "request", "http", "pathlib", "Path", "glob", "tempfile", "webbrowser",
    "datasets", "get_rdataset", "webuse", "eval", "query", "open",
    "load", "loadtxt", "genfromtxt", "fromfile", "tofile", "memmap", "DataSource",
    "save", "savez", "savez_compressed", "savetxt", "dump", "ExcelWriter", "HDFStore",
    "read_text", "read_bytes", "write_text", "write_bytes",
    "to_pickle", "to_csv", "to_excel", "to_parquet", "to_feather", "to_hdf", "to_sql", "to_json",
    "to_html", "to_xml", "to_stata", "to_latex", "to_clipboard", "to_orc", "to_markdown",
})
BLOCKED_ATTRIBUTE_PREFIXES = ("read_", "fetch_", "load_")


def import_allowed(name: str) -> bool:
    return any(name == mod or name.startswith(mod + ".") for mod in ALLOWED_IMPORTS)


def attribute_blocked(name: str) -> bool:
    return name in BLOCKED_ATTRIBUTES or name.startswith(BLOCKED_ATTRIBUTE_PREFIXES)


_BLOCKED_EVENTS = (
    "socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile",
    "os.fork", "os.kill", "os.remove", "os.unlink", "os.rename", "os.replace", "os.rmdir", "os.mkdir",
    "os.chmod", "os.chown", "os.truncate", "os.link", "os.symlink",
    "shutil.", "winreg.", "urllib.", "http.", "webbrowser.", "ftplib.", "smtplib.", "telnetlib.",
)


def _norm(path) -> str:
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    return os.path.normcase(os.path.abspath(str(path)))


def install_runtime_guard(deny_roots: list[str]) -> None:
    """Python-Audit-Hook: nur lesende Zugriffe auf die Python-Installation, kein Netzwerk, keine Prozesse.

    Fängt auch Wege ab, die die AST-Prüfung nicht sieht (z. B. Dateizugriff tief in einer Bibliothek).
    Ein Audit-Hook lässt sich im selben Prozess nicht mehr entfernen.
    """
    sys.dont_write_bytecode = True
    allow = sorted({_norm(p) + os.sep for p in (sys.prefix, sys.base_prefix, sys.exec_prefix) if p})
    deny = [_norm(p) for p in deny_roots if p]

    def denied(event: str) -> PermissionError:
        return PermissionError(f"Zugriff ({event}) ist in der Analyse-Sandbox gesperrt.")

    def hook(event: str, args: tuple) -> None:
        if event == "open":
            path, mode, flags = args
            if path is None or isinstance(path, int):
                return
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or bool(
                (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))
            target = _norm(path)
            if writing or any(target == d or target.startswith(d + os.sep) for d in deny) \
                    or not any(target.startswith(a) for a in allow):
                raise denied("Datei")
        elif event in ("os.listdir", "os.scandir") and args and args[0] is not None:
            target = _norm(args[0]) + os.sep
            if not any(target.startswith(a) for a in allow):
                raise denied("Verzeichnis")
        elif event.startswith(_BLOCKED_EVENTS):
            raise denied(event)

    sys.addaudithook(hook)
