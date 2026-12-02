#!/usr/bin/env python3
"""Traffic agent of a server: starts and stops its iperf3 clients over HTTP.

The control panel of the lab runs in Kubernetes and cannot start a process in
a server, so each server runs this agent. It works on the same iperf3 clients
as traffic.sh: one per address that a server sends to, with 8 TCP streams.

  GET    /flows                    the iperf3 clients that run
  PUT    /flows/<address>/<port>   {"rate": "200K"} starts or replaces one,
                                   the rate is the one of each stream
  DELETE /flows/<address>/<port>   stops it

usage: traffic-agent.py [-D]

  -D  run in the background and write to /tmp/traffic-agent.log

An agent that runs already is replaced. Its iperf3 clients keep running.
"""

import ipaddress
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 5200
STREAMS = 8
MAX_RATE = 10_000_000  # bit/s of a stream
CLIENT_LOG = "/tmp/iperf3-{port}.log"  # as in traffic.sh
AGENT_LOG = "/tmp/traffic-agent.log"
UNITS = {"": 1, "K": 10**3, "M": 10**6, "G": 10**9}

# One change of a flow at a time: it is replaced by stopping and starting it.
# Flows to other addresses change meanwhile.
changing = {}
# The iperf3 clients that this agent started, to collect them when they end.
started = []
collecting = threading.Lock()


def processes():
    """The arguments of all processes, by process ID."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as cmdline:
                args = cmdline.read().decode(errors="replace").split("\0")
        except OSError:
            continue  # ended meanwhile
        if args[0]:
            yield int(pid), args


def option(args, name):
    return args[args.index(name) + 1] if name in args[:-1] else None


def clients():
    """The iperf3 clients that run, whoever started them."""
    with collecting:
        started[:] = [child for child in started if child.poll() is None]
    found = []
    for pid, args in processes():
        if os.path.basename(args[0]) == "iperf3" and option(args, "-c"):
            found.append(
                {
                    "pid": pid,
                    "address": option(args, "-c"),
                    "port": int(option(args, "-p") or 5201),
                    "streams": int(option(args, "-P") or 1),
                    "rate": option(args, "-b"),
                }
            )
    return found


def measured(port):
    """What an iperf3 client sent in its last second in bit/s, from its log."""
    try:
        with open(CLIENT_LOG.format(port=port), "rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 4096))
            lines = log.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        match = re.search(r"\[SUM\].* ([\d.]+) ([KMG]?)bits/sec", line)
        if match:
            return float(match[1]) * UNITS[match[2]]
    return None


def stop(address):
    """Ends the iperf3 clients that send to an address. Tells whether there was one."""
    pids = [client["pid"] for client in clients() if client["address"] == address]
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    while any(client["address"] == address for client in clients()) and time.monotonic() < deadline:
        time.sleep(0.1)
    return bool(pids)


def start(address, port, rate):
    """Starts an iperf3 client in place of the one that sends to the address.

    Returns what iperf3 reported when it could not start.
    """
    stop(address)
    log_path = CLIENT_LOG.format(port=port)
    # As traffic.sh starts it: for a day at most, one packet per write (-l 1400)
    # for an even rate. The log has the rate of every second.
    command = ["iperf3", "-c", address, "-p", str(port), "-t", "86400", "-i", "1"]
    command += ["-P", str(STREAMS), "-b", rate, "-l", "1400", "--forceflush"]
    for _ in range(8):
        with open(log_path, "wb") as log:
            child = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
            )
        with collecting:
            started.append(child)
        try:
            child.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            return None  # it runs
        # The iperf3 server needs a moment before it accepts the next test.
        time.sleep(1)
    with open(log_path, encoding="utf-8", errors="replace") as log:
        reason = (log.read().strip().splitlines() or ["iperf3 did not start"])[-1]
    return reason.removeprefix("iperf3: error - ")


class Handler(BaseHTTPRequestHandler):
    server_version = "traffic-agent"

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def flow(self):
        """The address and the port in the path, when both are allowed."""
        match = re.fullmatch(r"/flows/(\d+\.\d+\.\d+\.\d+)/(\d+)", self.path)
        if not match:
            self.reply(404, {"error": "not found"})
            return None
        try:
            private = ipaddress.ip_address(match[1]).is_private
        except ValueError:
            private = False
        if not private or not 1024 <= int(match[2]) <= 65535:
            self.reply(400, {"error": "a flow goes to a private address and a port from 1024 to 65535"})
            return None
        return match[1], int(match[2])

    def do_GET(self):
        if self.path != "/flows":
            self.reply(404, {"error": "not found"})
            return
        flows = [
            {**{key: client[key] for key in ("address", "port", "streams", "rate")}, "measured": measured(client["port"])}
            for client in clients()
        ]
        self.reply(200, {"server": os.uname().nodename, "flows": flows})

    def do_PUT(self):
        flow = self.flow()
        if not flow:
            return
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1000)))
            rate = str(body["rate"])
        except (ValueError, KeyError, TypeError):
            self.reply(400, {"error": 'expected {"rate": "200K"}'})
            return
        match = re.fullmatch(r"([1-9]\d{0,7})([KMG]?)", rate)
        if not match or int(match[1]) * UNITS[match[2]] > MAX_RATE:
            self.reply(400, {"error": f"the rate of a stream is a number with K or M, {MAX_RATE // 10**6}M at most"})
            return
        with changing.setdefault(flow[0], threading.Lock()):
            error = start(*flow, rate)
        if error:
            self.reply(502, {"error": error})
        else:
            self.reply(200, {"address": flow[0], "port": flow[1], "streams": STREAMS, "rate": rate})

    def do_DELETE(self):
        flow = self.flow()
        if not flow:
            return
        with changing.setdefault(flow[0], threading.Lock()):
            self.reply(200, {"stopped": stop(flow[0])})

    def log_message(self, format, *args):
        # not the requests for the state, which come every few seconds
        if self.command != "GET":
            super().log_message(format, *args)


def replace_running_agent():
    def is_agent(args):
        return len(args) > 1 and os.path.basename(args[0]).startswith("python") and os.path.basename(args[1]) == script

    script = os.path.basename(__file__)
    others = [pid for pid, args in processes() if pid != os.getpid() and is_agent(args)]
    for pid in others:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    while others and time.monotonic() < deadline:
        time.sleep(0.1)
        others = [pid for pid in others if os.path.exists(f"/proc/{pid}")]


def daemonize():
    """Detaches from the shell that started the agent, which then returns."""
    if os.fork():
        os._exit(0)
    os.setsid()
    if os.fork():
        os._exit(0)
    with open(os.devnull, "rb") as devnull, open(AGENT_LOG, "ab") as log:
        os.dup2(devnull.fileno(), 0)
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)


def main():
    if sys.argv[1:] not in ([], ["-D"]):
        sys.exit(__doc__.strip())
    replace_running_agent()
    server = ThreadingHTTPServer(("", PORT), Handler)
    if sys.argv[1:] == ["-D"]:
        daemonize()
    server.serve_forever()


if __name__ == "__main__":
    main()
