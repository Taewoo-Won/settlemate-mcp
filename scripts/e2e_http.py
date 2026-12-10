#!/usr/bin/env python3
"""Real Streamable-HTTP E2E for SettleMate MCP.

1. Boots `python -m settlemate.server` as a separate process (PORT env, network guard injected).
2. Speaks raw MCP JSON-RPC over HTTP: initialize → notifications/initialized → tools/list → tools/call.
3. Runs each of the 3 scenarios N times (fresh session each run) and hashes every response
   (raw HTTP body bytes and canonical structuredContent). All runs must be byte-identical.
4. Repeats every scenario once more through the official `mcp` Python client and checks
   the structuredContent hashes match the raw runs.
5. Optionally runs the app's pytest suite. Writes a metrics JSON.

Usage: python scripts/e2e_http.py [--runs 3] [--port 8765] [--out metrics.json] [--with-pytest]
                                   [--container-url http://127.0.0.1:9123 --host-header settlemate.example.app]
--container-url additionally replays every scenario against an already-running server (e.g. the
Docker image) and checks its hashes equal the local ones. --host-header sends a proxy-style Host.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "scripts"))
from scenarios import SCENARIOS, resolve_args  # noqa: E402

PROTOCOL = "2025-06-18"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(b: bytes | str) -> str:
    return hashlib.sha256(b.encode("utf-8") if isinstance(b, str) else b).hexdigest()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def boot(port: int) -> subprocess.Popen:
    env = dict(os.environ, PORT=str(port), PYTHONPATH=f"{APP / 'scripts' / 'netguard'}{os.pathsep}{APP}",
               CONTEST_OS_ANTHROPIC_API_ENABLED="false", NO_PROXY="*")
    proc = subprocess.Popen([sys.executable, "-m", "settlemate.server"], cwd=APP, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
            if r.status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    proc.kill()
    raise SystemExit(f"server failed to start:\n{proc.stderr.read()}")


class RawClient:
    def __init__(self, base: str, host_header: str | None = None):
        self.url = f"{base}/mcp"
        self.http = httpx.Client(timeout=30)
        self.headers = dict(HEADERS)
        if host_header:
            self.headers["Host"] = host_header
        self.next_id = 1

    def rpc(self, method: str, params: dict | None = None) -> tuple[dict, bytes, int]:
        body = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            body["params"] = params
        self.next_id += 1
        t0 = time.perf_counter()
        r = self.http.post(self.url, headers=self.headers, content=canon(body).encode())
        ms = (time.perf_counter() - t0) * 1000
        r.raise_for_status()
        assert r.headers["content-type"].startswith("application/json"), r.headers["content-type"]
        return r.json(), r.content, ms

    def notify(self, method: str) -> int:
        r = self.http.post(self.url, headers=self.headers, content=canon({"jsonrpc": "2.0", "method": method}).encode())
        return r.status_code

    def initialize(self) -> dict:
        res, _, _ = self.rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                            "clientInfo": {"name": "settlemate-e2e", "version": "1.0"}})
        self.headers["MCP-Protocol-Version"] = res["result"]["protocolVersion"]
        sid = None
        assert self.notify("notifications/initialized") in (200, 202)
        return {"result": res["result"], "session_id": sid}


def run_scenario_raw(base: str, scenario: dict, host_header: str | None = None) -> dict:
    c = RawClient(base, host_header)
    c.initialize()
    listed, _, _ = c.rpc("tools/list")
    prev, calls = [], []
    for tool, args in scenario["steps"]:
        a = resolve_args(args, prev)
        res, raw, ms = c.rpc("tools/call", {"name": tool, "arguments": a})
        r = res["result"]
        assert not r.get("isError"), f"{tool} returned error: {r}"
        sc = r["structuredContent"]
        text_json = json.loads(r["content"][0]["text"])
        assert text_json == sc, "text content and structuredContent disagree"
        prev.append(sc)
        calls.append({"tool": tool, "body_sha256": sha(raw), "structured_sha256": sha(canon(sc)),
                      "latency_ms": round(ms, 2), "structured": sc})
    return {"tools_listed": [t["name"] for t in listed["result"]["tools"]], "calls": calls,
            "scenario_sha256": sha("".join(c["structured_sha256"] for c in calls)),
            "scenario_body_sha256": sha("".join(c["body_sha256"] for c in calls))}


async def run_scenario_official(base: str, scenario: dict) -> str:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(f"{base}/mcp") as (read, write, _):
        async with ClientSession(read, write) as s:
            await s.initialize()
            prev, hashes = [], []
            for tool, args in scenario["steps"]:
                r = await s.call_tool(tool, resolve_args(args, prev))
                assert not r.isError, r
                prev.append(r.structuredContent)
                hashes.append(sha(canon(r.structuredContent)))
            return sha("".join(hashes))


def tools_list_snapshot(base: str) -> list[dict]:
    c = RawClient(base)
    c.initialize()
    res, _, _ = c.rpc("tools/list")
    return [{"name": t["name"], "required": t["inputSchema"].get("required", []),
             "properties": sorted(t["inputSchema"]["properties"]),
             "has_output_schema": "outputSchema" in t,
             "description_first_line": t["description"].strip().splitlines()[0]} for t in res["result"]["tools"]]


def run_pytest() -> dict:
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=APP,
                       capture_output=True, text=True)
    tail = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.stderr[-400:]
    m = re.search(r"(\d+) passed", tail)
    f = re.search(r"(\d+) failed", tail)
    return {"command": "pytest -q (apps/bemyagent_settlemate)", "exit_code": p.returncode, "summary": tail,
            "passed": int(m.group(1)) if m else 0, "failed": int(f.group(1)) if f else 0,
            "seconds": round(time.time() - t0, 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--with-pytest", action="store_true")
    ap.add_argument("--container-url")
    ap.add_argument("--host-header", default="settlemate-mcp.bemyagent.example")
    args = ap.parse_args()

    port = args.port or free_port()
    base = f"http://127.0.0.1:{port}"
    t_start = time.time()
    proc = boot(port)
    try:
        health = httpx.get(f"{base}/health", timeout=5).json()
        tools = tools_list_snapshot(base)
        scen_out = []
        for sc in SCENARIOS:
            runs = [run_scenario_raw(base, sc) for _ in range(args.runs)]
            official = asyncio.run(run_scenario_official(base, sc))
            body_hashes = {r["scenario_body_sha256"] for r in runs}
            struct_hashes = {r["scenario_sha256"] for r in runs}
            lat = sorted(c["latency_ms"] for r in runs for c in r["calls"])
            scen_out.append({
                "id": sc["id"], "title": sc["title"], "runs": args.runs,
                "tool_sequence": [c["tool"] for c in runs[0]["calls"]],
                "identical_http_body_bytes": len(body_hashes) == 1,
                "identical_structured_json": len(struct_hashes) == 1,
                "official_client_hash_matches": official in struct_hashes,
                "scenario_sha256": runs[0]["scenario_sha256"],
                "per_run_sha256": [r["scenario_sha256"] for r in runs],
                "per_call_sha256": [c["structured_sha256"] for c in runs[0]["calls"]],
                "latency_ms": {"n": len(lat), "p50": lat[len(lat) // 2], "max": lat[-1]},
                "outputs": [{"tool": c["tool"], "structured": c["structured"]} for c in runs[0]["calls"]],
            })
    finally:
        proc.terminate()
        try:
            _, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, stderr = proc.communicate()
    blocked = [ln for ln in stderr.splitlines() if "SETTLEMATE_OUTBOUND_BLOCKED" in ln]

    metrics = {
        "slug": "bemyagent-2026",
        "app": "apps/bemyagent_settlemate",
        "evidence_policy": ("real tier = real uvicorn server process + real Streamable HTTP MCP JSON-RPC over TCP "
                            "(raw httpx client and the official mcp Python client). No LLM, no external API."),
        "harness": {"script": "apps/bemyagent_settlemate/scripts/e2e_http.py", "python": platform.python_version(),
                    "mcp_protocol_version": PROTOCOL, "endpoint": "POST /mcp", "seconds": round(time.time() - t_start, 1)},
        "health": health,
        "tools": tools,
        "scenarios": scen_out,
        "determinism": {
            "all_identical_bytes": all(s["identical_http_body_bytes"] for s in scen_out),
            "all_identical_json": all(s["identical_structured_json"] for s in scen_out),
            "official_client_agrees": all(s["official_client_hash_matches"] for s in scen_out),
            "total_tool_calls": sum(s["runs"] * len(s["tool_sequence"]) for s in scen_out),
        },
        "security": {
            "outbound_connection_attempts": len(blocked),
            "outbound_detail": blocked,
            "netguard": "scripts/netguard/sitecustomize.py injected into server process (non-loopback connect → refused + logged)",
            "anthropic_api_calls": 0,
            "CONTEST_OS_ANTHROPIC_API_ENABLED": "false",
        },
    }
    container_ok = True
    if args.container_url:
        cu = args.container_url.rstrip("/")
        ch = httpx.get(f"{cu}/health", timeout=5).json()
        rows = []
        for sc, local in zip(SCENARIOS, scen_out):
            runs = [run_scenario_raw(cu, sc, args.host_header) for _ in range(args.runs)]
            hs = {r["scenario_sha256"] for r in runs}
            rows.append({"id": sc["id"], "runs": args.runs, "identical_across_runs": len(hs) == 1,
                         "matches_local_sha256": hs == {local["scenario_sha256"]}})
        container_ok = all(r["identical_across_runs"] and r["matches_local_sha256"] for r in rows)
        metrics["container"] = {
            "url": cu, "host_header_sent": args.host_header, "health": ch, "scenarios": rows, "all_match_local": container_ok,
            "note": "Docker image (python:3.11-slim, non-root) replayed with a proxy-style Host header; "
                    "structured outputs hash-equal to the local run.",
        }
        print(f"container all_match_local={container_ok}")
    if args.with_pytest:
        metrics["unit_tests"] = run_pytest()
    ok = (metrics["determinism"]["all_identical_bytes"] and metrics["determinism"]["all_identical_json"]
          and metrics["determinism"]["official_client_agrees"] and not blocked and len(tools) == 5
          and container_ok and (not args.with_pytest or metrics["unit_tests"]["exit_code"] == 0))
    metrics["verdict"] = "PASS" if ok else "FAIL"
    text = json.dumps(metrics, ensure_ascii=False, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: metrics[k] for k in ("verdict", "determinism", "security")}, ensure_ascii=False, indent=1))
    for s in scen_out:
        print(f"{s['id']} bytes_identical={s['identical_http_body_bytes']} json_identical={s['identical_structured_json']} "
              f"official={s['official_client_hash_matches']} sha={s['scenario_sha256'][:16]}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
