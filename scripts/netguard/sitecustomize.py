"""Test-only network guard, injected via PYTHONPATH into the server process by e2e_http.py.

Any socket connect() to a non-loopback address is recorded on stderr with the marker
SETTLEMATE_OUTBOUND_BLOCKED and refused. The E2E harness fails if the marker appears.
"""
import socket
import sys

_LOOPBACK = ("127.", "::1", "localhost", "0.0.0.0")
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex


def _target(addr):
    return str(addr[0]) if isinstance(addr, tuple) and addr else str(addr)


def _check(addr):
    host = _target(addr)
    if not host.startswith(_LOOPBACK) and not host.startswith("/"):
        sys.stderr.write(f"SETTLEMATE_OUTBOUND_BLOCKED {host}\n")
        sys.stderr.flush()
        raise ConnectionRefusedError(f"outbound blocked by settlemate netguard: {host}")


def connect(self, addr):
    _check(addr)
    return _orig_connect(self, addr)


def connect_ex(self, addr):
    _check(addr)
    return _orig_connect_ex(self, addr)


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex
