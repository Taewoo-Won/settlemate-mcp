"""Static guarantees: no network clients, no file/DB writes, no LLM SDKs in the engine."""
import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "settlemate"
FORBIDDEN_IMPORTS = {"requests", "httpx", "httpx2", "aiohttp", "urllib", "urllib3", "socket", "http.client", "ftplib",
                     "smtplib", "sqlite3", "psycopg", "psycopg2", "pymongo", "redis", "boto3", "anthropic", "openai",
                     "subprocess", "pickle", "shelve"}


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_engine_has_no_network_db_or_llm_imports():
    for f in PKG.glob("*.py"):
        for mod in _imports(ast.parse(f.read_text(encoding="utf-8"))):
            root = mod.split(".")[0]
            assert root not in FORBIDDEN_IMPORTS and mod not in FORBIDDEN_IMPORTS, f"{f.name} imports {mod}"


def test_engine_never_opens_or_writes_files():
    for f in PKG.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                assert name not in {"open", "write_text", "write_bytes", "mkdir", "unlink", "system", "popen"}, f"{f.name}: {name}()"


def test_no_floats_used_for_money():
    for f in PKG.glob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            assert not (isinstance(node, ast.Constant) and isinstance(node.value, float)), f"float literal in {f.name}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "float", f"float() in {f.name}"
