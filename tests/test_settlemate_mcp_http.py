"""Boots the real server process and drives it over Streamable HTTP (raw JSON-RPC)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
httpx = pytest.importorskip("httpx")

import e2e_http  # noqa: E402  (apps/bemyagent_settlemate/scripts)
from scenarios import SCENARIOS  # noqa: E402

APP = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def base():
    port = e2e_http.free_port()
    proc = e2e_http.boot(port)
    yield f"http://127.0.0.1:{port}"
    proc.terminate()
    _, err = proc.communicate(timeout=10)
    assert "SETTLEMATE_OUTBOUND_BLOCKED" not in err


def test_health(base):
    h = httpx.get(f"{base}/health").json()
    assert h["status"] == "ok" and len(h["tools"]) == 5 and h["path"] == "/mcp"


def test_tools_list_exposes_five_tools_with_schemas(base):
    tools = e2e_http.tools_list_snapshot(base)
    assert [t["name"] for t in tools] == [
        "calculate_korean_withholding", "audit_expense_ledger", "compute_min_transfers",
        "reconcile_settlement_batch", "format_settlement_package"]
    assert all(t["has_output_schema"] and t["description_first_line"] for t in tools)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["id"])
def test_scenarios_repeat_byte_identical(base, scenario):
    runs = [e2e_http.run_scenario_raw(base, scenario) for _ in range(3)]
    assert len({r["scenario_body_sha256"] for r in runs}) == 1
    assert len({r["scenario_sha256"] for r in runs}) == 1


def test_invalid_input_is_a_tool_error_not_a_crash(base):
    c = e2e_http.RawClient(base)
    c.initialize()
    res, _, _ = c.rpc("tools/call", {"name": "calculate_korean_withholding",
                                     "arguments": {"income_type": "business", "amount": 1.5}})
    assert res["result"]["isError"] is True
    res, _, _ = c.rpc("tools/call", {"name": "compute_min_transfers",
                                     "arguments": {"participants": ["A"], "expenses": [{"payer": "Z", "amount": 1}]}})
    assert res["result"]["isError"] is True
    # server still healthy afterwards
    assert httpx.get(f"{base}/health").status_code == 200


def test_netguard_positive_control():
    """The guard used during E2E really does refuse a non-loopback connect."""
    code = "import socket; s=socket.socket(); s.settimeout(1);\ntry: s.connect(('203.0.113.7', 80))\nexcept Exception as e: print(type(e).__name__)"
    env = dict(os.environ, PYTHONPATH=str(APP / "scripts" / "netguard"))
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=20)
    assert "SETTLEMATE_OUTBOUND_BLOCKED 203.0.113.7" in p.stderr and "ConnectionRefusedError" in p.stdout
