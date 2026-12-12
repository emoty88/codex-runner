#!/usr/bin/env python3
"""Run Codex browser sign-in in a remote container from your local computer."""

import argparse
import re
import shlex
import socketserver
import subprocess
import threading

CALLBACK_PORT = 1455

# Run inside the container over a separate SSH channel for each browser connection.
RELAY = """
import os
import select
import socket

with socket.create_connection(("127.0.0.1", 1455), timeout=10) as callback:
    inputs = [0, callback]
    while inputs:
        ready, _, _ = select.select(inputs, [], [], 15)
        if not ready:
            break
        for source in ready:
            if source == 0:
                data = os.read(0, 65536)
                if not data:
                    callback.shutdown(socket.SHUT_WR)
                    inputs.remove(0)
                else:
                    callback.sendall(data)
            else:
                data = callback.recv(65536)
                if not data:
                    raise SystemExit(0)
                output = memoryview(data)
                while output:
                    output = output[os.write(1, output):]
"""

# Open stdin keeps the login process alive. Closing the SSH channel cancels it.
LOGIN = """
import os
import select
import socket
import subprocess

if os.environ.get("RUNNER_ENABLE_CODEX", "").lower() not in ("true", "1", "yes", "on"):
    raise SystemExit("Set RUNNER_ENABLE_CODEX=true and recreate the runner first.")
if os.environ.get("OPENAI_API_KEY"):
    raise SystemExit("Leave OPENAI_API_KEY empty for ChatGPT subscription sign-in.")

env = os.environ.copy()
env["CODEX_HOME"] = env.get("RUNNER_CODEX_HOME") or "/data/codex"

def status():
    return subprocess.run(
        ["codex", "login", "status"], env=env, capture_output=True, text=True, timeout=30
    )

current = status()
if current.returncode == 0:
    if "Logged in using ChatGPT" in current.stdout + current.stderr:
        print("Codex is already logged in using ChatGPT.", flush=True)
        raise SystemExit(0)
    raise SystemExit("Codex already has credentials. Review them before replacing sign-in.")
if "Not logged in" not in current.stdout + current.stderr:
    raise SystemExit("Could not verify existing sign-in. Check codex login status inside the container.")

with socket.socket() as check:
    check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        check.bind(("127.0.0.1", 1455))
    except OSError:
        raise SystemExit("Container port 1455 is busy. End the previous sign-in and retry.")

with subprocess.Popen(["codex", "login"], env=env, stdin=subprocess.DEVNULL) as login:
    try:
        while login.poll() is None:
            if select.select([0], [], [], 0.25)[0] and not os.read(0, 1):
                raise SystemExit("Sign-in canceled.")
        if login.returncode:
            raise SystemExit(login.returncode)
        result = status()
        if result.returncode or "Logged in using ChatGPT" not in result.stdout + result.stderr:
            raise SystemExit("Could not verify ChatGPT sign-in.")
        print("Verified: logged in using ChatGPT.", flush=True)
    finally:
        if login.poll() is None:
            login.terminate()
            try:
                login.wait(timeout=3)
            except subprocess.TimeoutExpired:
                login.kill()
"""


def ssh_command(host, container, program):
    remote = shlex.join(["docker", "exec", "-i", container, "python", "-c", program])
    return [
        "ssh",
        "-T",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=2",
        "--",
        host,
        remote,
    ]


class CallbackServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


def run(host, container):
    relay_command = ssh_command(host, container, RELAY)
    stopping = threading.Event()

    class Callback(socketserver.BaseRequestHandler):
        def handle(self):
            with subprocess.Popen(
                relay_command, stdin=self.request, stdout=self.request, stderr=subprocess.DEVNULL
            ) as relay:
                while relay.poll() is None:
                    if stopping.wait(0.1):
                        relay.terminate()
                        try:
                            relay.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            relay.kill()
                        return

    with CallbackServer(("127.0.0.1", CALLBACK_PORT), Callback) as server:
        forwarding = threading.Thread(target=server.serve_forever, daemon=True)
        forwarding.start()
        try:
            with subprocess.Popen(
                ssh_command(host, container, LOGIN), stdin=subprocess.PIPE
            ) as login:
                try:
                    return login.wait()
                finally:
                    login.stdin.close()
                    try:
                        login.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        login.kill()
        finally:
            stopping.set()
            server.shutdown()
            forwarding.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ssh_host", help="SSH host alias or user@host")
    parser.add_argument("container", help="Docker container name or ID on that host")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.container):
        parser.error("Expected a Docker container name or ID.")
    try:
        raise SystemExit(run(args.ssh_host, args.container))
    except KeyboardInterrupt:
        parser.exit(130, "Sign-in canceled.\n")
    except OSError as error:
        parser.exit(1, f"Could not start browser sign-in: {error}\n")


if __name__ == "__main__":
    main()
