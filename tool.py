"""Run shared jobs on exactly one of several machines, down to the last one left.

  tool.py witness CONFIG         on a small server outside your sites
  tool.py beat CONFIG            on every machine, every 30 seconds
  tool.py check CONFIG           exit 0 if this machine may run shared jobs, 1 if not
  tool.py run CONFIG -- COMMAND  run COMMAND only while this machine is in charge

Created and owned by Shoukhin."""
import argparse, hashlib, hmac, json, os, secrets, signal, subprocess, sys, tempfile, threading, time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import core

SKEW = 60  # seconds a machine's clock may differ from the witness


def sign(key, kind, data):
    return hmac.new(bytes.fromhex(key), kind + b"\n" + data, hashlib.sha256).hexdigest()


def read_config(path, need):
    path = Path(path)
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("the config holds a key; run: chmod 600 " + str(path))
    config = json.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in need if k not in config]
    if missing:
        raise ValueError("config needs " + ", ".join(missing))
    for key in [config["key"]] if "key" in config else config["keys"].values():
        if len(bytes.fromhex(key)) < 32:
            raise ValueError("keys must be at least 32 random bytes in hex")
    return config


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *a): pass

    def answer(self, code, data=b"", mac=""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        if mac:
            self.send_header("X-Signature", mac)
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        s = self.server
        try:
            size = int(self.headers["Content-Length"])
            if self.path != "/beat" or not 0 < size <= 1000:
                return self.answer(404)
            data = self.rfile.read(size)
            message = json.loads(data)
            node, sent = message["node"], message["sent"]
            key = s.keys.get(node) if isinstance(node, str) else None
            if key is None or not hmac.compare_digest(sign(key, b"beat", data), self.headers.get("X-Signature", "")):
                return self.answer(403)
            with s.lock:
                if abs(time.time() - sent) > SKEW or sent <= s.last.get(node, 0):  # old or repeated message
                    return self.answer(409)
                s.last[node] = sent
                reply = s.witness.beat(node, time.monotonic())
        except (ValueError, KeyError, TypeError):
            return self.answer(400)
        body = json.dumps({**reply, "nonce": message.get("nonce")}).encode()
        self.answer(200, body, sign(key, b"answer", body))


def witness_server(config):
    if set(config["keys"]) != set(config["order"]):
        raise ValueError("order and keys must name the same machines")
    s = ThreadingHTTPServer((config.get("listen", "127.0.0.1"), config["port"]), Handler)
    s.daemon_threads = True
    s.keys, s.last, s.lock = config["keys"], {}, threading.Lock()
    s.witness = core.Witness(config["order"], time.monotonic())
    return s


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(path, value):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".state-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(name, path)


def beat(config):
    asked, tick, nonce = time.time(), time.monotonic(), secrets.token_hex(16)
    data = json.dumps({"node": config["node"], "sent": asked, "nonce": nonce}).encode()
    request = urllib.request.Request(config["witness"].rstrip("/") + "/beat", data=data,
                                     headers={"X-Signature": sign(config["key"], b"beat", data)})
    with urllib.request.urlopen(request, timeout=10) as r:
        body = r.read(5000)
        if not hmac.compare_digest(sign(config["key"], b"answer", body), r.headers.get("X-Signature", "")):
            raise ValueError("the answer is not from the witness")
    answer = json.loads(body)
    if answer["nonce"] != nonce:
        raise ValueError("the answer belongs to another question")
    state = core.record(load(config["state"]), answer, asked)
    if answer["ready"]:
        state["tick"] = tick
    save(config["state"], state)
    return answer


def check(config):
    """Uses two clocks: the wall clock covers sleep, the steady clock covers a wall clock that was set back."""
    state = load(config["state"])
    if "tick" in state and not 0 <= time.monotonic() - state["tick"] < core.LIMIT:
        return False, "no recent answer from the witness"
    return core.in_charge(config["node"], state, time.time())


def run(config, command, every=5.0):
    ok, why = check(config)
    if not ok:
        print("not started:", why, file=sys.stderr)
        return 75
    child = subprocess.Popen(command)
    try:
        while True:
            try:
                return child.wait(every)
            except subprocess.TimeoutExpired:
                ok, why = check(config)
                if not ok:
                    print("stopping:", why, file=sys.stderr)
                    child.terminate()
                    try:
                        child.wait(10)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                    return 75
    except KeyboardInterrupt:
        child.terminate()
        return child.wait()


def main(argv=None):
    p = argparse.ArgumentParser(description="One machine in charge, down to the last one left")
    p.add_argument("action", choices=("witness", "beat", "check", "run", "key"))
    p.add_argument("config", nargs="?")
    p.add_argument("command", nargs=argparse.REMAINDER)
    a = p.parse_args(argv)
    if a.action == "key":
        print(secrets.token_hex(32))
        return 0
    if not a.config:
        p.error("give a config file")
    try:
        if a.action == "witness":
            server = witness_server(read_config(a.config, ("order", "keys", "port")))
            if os.name == "posix":
                signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            server.serve_forever()
        config = read_config(a.config, ("node", "key", "witness", "state"))
        if a.action == "beat":
            print(json.dumps(beat(config)))
            return 0
        if a.action == "check":
            ok, why = check(config)
            print(why)
            return 0 if ok else 1
        command = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not command:
            p.error("give a command after --")
        return run(config, command)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, KeyError) as e:
        print("error:", e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
