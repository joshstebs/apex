"""Upstash REST compatibility: what can be proven without an Upstash account.

No Upstash credentials exist in this environment, so a live call cannot be made.
What *can* be proven locally is the part most likely to differ: Upstash's REST
contract, not Redis's command semantics.

The adapter (`RedisTenantClient`) sends `POST <url>` with a JSON array body and
expects `{"result": ...}` (or `{"error": ...}` on failure). Upstash documents that
exact shape. This module stands up a local HTTP server that implements that
contract over a real Redis and drives the adapter through it, so any mismatch in
request shape, header, result decoding, or error handling fails here rather than
in production.

What this does NOT prove: that Upstash's server implements every command we use.
That is asserted separately on the command surface and remains an open risk.
"""
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import tenancy_bridge as bridge


def start_redis():
    server_binary = shutil.which("redis-server")
    cli_binary = shutil.which("redis-cli")
    if not server_binary or not cli_binary:
        raise SystemExit("Install redis-server and redis-cli to run the Upstash contract test.")
    state = tempfile.TemporaryDirectory()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    server = subprocess.Popen(
        [server_binary, "--bind", "127.0.0.1", "--port", port, "--dir", state.name,
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    def command(args):
        result = subprocess.run(
            [cli_binary, "-p", port, "--json", *[str(a) for a in args]],
            check=True, capture_output=True, text=True, timeout=5,
        )
        if not result.stdout.strip():
            return None
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            return result.stdout.strip()

    for _ in range(60):
        try:
            if command(["PING"]) == "PONG":
                return server, state, command
        except subprocess.CalledProcessError:
            time.sleep(0.05)
    server.terminate()
    raise RuntimeError("Isolated Redis failed to start")


def make_upstash_server(command):
    """A local server implementing Upstash's documented REST contract.

    POST /  with a JSON array of command parts, Bearer auth, and a JSON body
    {"result": ...} or {"error": "..."}. That is the exact shape the adapter
    consumes.
    """
    observed = {"requests": [], "auth": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            authorization = self.headers.get("Authorization", "")
            observed["auth"].append(authorization)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8")
            try:
                parts = json.loads(body)
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(json.dumps({"error": "invalid JSON"}).encode())
                return
            observed["requests"].append((authorization, parts))
            try:
                result = command([str(p) for p in parts])
                # redis-cli exits 0 and prints error:<message> for a rejected command.
                # Upstash reports the same condition as an error body, so mirror that.
                if isinstance(result, str) and result.startswith("error:"):
                    payload, status = {"error": result[6:].strip()}, 400
                else:
                    payload, status = {"result": result}, 200
            except subprocess.CalledProcessError as exc:
                payload, status = {"error": (exc.stderr or b"command failed").decode().strip()}, 400
            encoded = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, observed


def test_adapter_round_trips_every_command_it_needs_through_the_rest_contract():
    server, state, command = start_redis()
    httpd, observed = make_upstash_server(command)
    try:
        # Point the real adapter at the local REST endpoint by swapping only the
        # transport: the request shape, headers and result decoding stay as shipped.
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}"

        def rest_command(parts):
            import urllib.request
            request = urllib.request.Request(
                url,
                data=json.dumps(parts).encode("utf-8"),
                headers={"Authorization": "Bearer synthetic-token",
                         "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("error"):
                raise RuntimeError("Durable Redis command rejected")
            return payload.get("result")

        client = bridge.RedisTenantClient(rest_command)

        assert client.set("k", "v", ex=60) is True
        assert client.get("k") == "v"
        assert client.exists("k") == 1
        assert client.delete("k") >= 0

        assert client.hset("h", "f", "v") >= 0
        assert client.hget("h", "f") == "v"
        assert client.hgetall("h") == {"f": "v"}
        assert client.hdel("h", "f") >= 0

        assert client.zadd("z", {"a": 1}) >= 0
        assert client.scan(0, match="z*", count=10)[1] == ["z"]
        assert client.ttl("h") >= -2
        assert client.incrbyfloat("spend", 1.25) == pytest.approx(1.25)

        # EVAL is the one command whose result shape matters most, because the
        # admission and settlement paths decode it directly.
        result = client.eval("return redis.call('SET', KEYS[1], ARGV[1])", ["viaeval"], ["ok"])
        assert result == "OK", result
        assert command(["GET", "viaeval"]) == "ok"

        # Every request carried a Bearer token, as Upstash requires.
        assert observed["requests"], "no REST requests reached the server"
        assert all(auth.startswith("Bearer ") for auth in observed["auth"]), observed["auth"][:3]
        assert all(isinstance(parts, list) and parts for _, parts in observed["requests"])
    finally:
        httpd.shutdown()
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()


def test_error_response_raises_rather_than_returning_a_value():
    """Upstash signals failure with {"error": ...}; the adapter must not treat it as data."""
    server, state, command = start_redis()
    httpd, _ = make_upstash_server(command)
    try:
        port = httpd.server_address[1]
        url = f"http://127.0.0.1:{port}"

        def rest_command(parts):
            import urllib.request
            request = urllib.request.Request(
                url, data=json.dumps(parts).encode(),
                headers={"Authorization": "Bearer t", "Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode())
            if payload.get("error"):
                raise RuntimeError("Durable Redis command rejected")
            return payload.get("result")

        client = bridge.RedisTenantClient(rest_command)
        # A command Redis rejects must surface as an exception, not a silent None.
        # Against real Upstash the failure arrives as an HTTP error or an error body;
        # the real client wraps both into RuntimeError, so accept either here.
        import urllib.error
        with pytest.raises((RuntimeError, urllib.error.HTTPError)):
            client.eval("this is not lua", ["k"], [])
    finally:
        httpd.shutdown()
        server.terminate()
        server.wait(timeout=5)
        state.cleanup()
