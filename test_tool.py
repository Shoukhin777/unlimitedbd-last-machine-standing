import contextlib, io, json, os, random, sys, tempfile, threading, time, unittest, urllib.error
from pathlib import Path
from unittest import mock
import core, tool

ORDER = ["a", "b", "c", "d", "e"]


def simulate(seed, hours=6, rules=None):
    """Random outages of machines, their links and the witness. Yields who is in charge every second."""
    r, now = random.Random(seed), 0.0
    witness, state = core.Witness(ORDER, now), {n: {} for n in ORDER}
    link = {n: True for n in ORDER}
    nxt = {n: r.uniform(0, 30) for n in ORDER}
    for step in range(hours * 3600):
        now = float(step)
        if r.random() < 1 / 900:
            n = r.choice(ORDER)
            link[n] = not link[n]
        if r.random() < 1 / 5000:
            witness = core.Witness(ORDER, now)
        for n in ORDER:
            if now >= nxt[n]:
                nxt[n] = now + 30
                if link[n]:
                    delay = r.choice((0, 0, 0, 2, 9))  # the answer may arrive late
                    answer = witness.beat(n, now)
                    state[n] = core.record(state[n], answer, now - delay)
        yield now, [n for n in ORDER if core.in_charge(n, state[n], now)[0]], [n for n in ORDER if link[n]]


class RulesTest(unittest.TestCase):
    def test_never_two_in_charge(self):
        for seed in range(12):
            for now, chiefs, _ in simulate(seed):
                self.assertLessEqual(len(chiefs), 1, f"seed {seed} at {now}")

    def test_the_simulation_finds_a_broken_rule(self):
        """Without the wait after a return, the same simulation must catch two in charge."""
        with mock.patch.object(core, "HOLD", 0):
            self.assertTrue(any(len(c) > 1 for s in range(12) for _, c, _ in simulate(s)))

    def test_every_machine_can_carry_on_alone(self):
        for alone in ORDER:
            w, state, now = core.Witness(ORDER, -1000), {}, 0
            while now < 1000:
                state = core.record(state, w.beat(alone, now), now)
                now += 30
            self.assertTrue(core.in_charge(alone, state, now)[0])

    def test_takeover_and_return(self):
        w, a, b = core.Witness(["a", "b"], -1000), {}, {}
        for t in range(0, 600, 30):
            a, b = core.record(a, w.beat("a", t), t), core.record(b, w.beat("b", t), t)
        self.assertEqual((core.in_charge("a", a, 590)[0], core.in_charge("b", b, 590)[0]), (True, False))
        for t in range(600, 900, 30):
            b = core.record(b, w.beat("b", t), t)
        self.assertEqual((core.in_charge("a", a, 890)[0], core.in_charge("b", b, 890)[0]), (False, True))
        a, b = core.record(a, w.beat("a", 900), 900), core.record(b, w.beat("b", 901), 901)
        self.assertEqual((core.in_charge("a", a, 902)[1], core.in_charge("b", b, 902)[1]), ("just came back; waiting", "a is in charge"))

    def test_new_witness_stays_silent(self):
        w = core.Witness(ORDER, 0)
        self.assertFalse(w.beat("e", 10)["ready"])
        self.assertEqual(core.record({}, w.beat("e", 10), 10), {})
        self.assertTrue(w.beat("e", core.FORGET)["ready"])

    def test_margins(self):
        self.assertLess(core.LIMIT, core.FORGET)
        self.assertLess(core.LIMIT, core.HOLD)


class NetworkTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir, self.keys = Path(d.name), {"a": "11" * 32, "b": "22" * 32}
        s = self.server = tool.witness_server({"order": ["a", "b"], "keys": self.keys, "port": 0})
        s.witness.ready_at = 0
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def config(self, node, **more):
        c = {"node": node, "key": self.keys[node], "witness": f"http://127.0.0.1:{self.server.server_port}",
             "state": str(self.dir / (node + ".json")), **more}
        path = self.dir / (node + ".conf")
        path.write_text(json.dumps(c))
        path.chmod(0o600)
        return c, str(path)

    def waited(self, node):
        path = self.dir / (node + ".json")
        path.write_text(json.dumps({**json.loads(path.read_text()), "hold_until": 0}))

    def cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
            return tool.main(list(args)), out.getvalue()

    def test_beat_check_and_run(self):
        a, path = self.config("a")
        self.assertEqual(self.cli("check", path)[0], 1)
        self.assertEqual(self.cli("beat", path)[0], 0)
        self.assertEqual(self.cli("check", path), (1, "just came back; waiting\n"))
        self.waited("a")
        self.assertEqual(self.cli("check", path), (0, "in charge\n"))
        self.assertEqual(self.cli("run", path, "--", sys.executable, "-c", "raise SystemExit(7)")[0], 7)
        _, other = self.config("b")
        self.cli("beat", other)
        self.waited("b")
        self.assertEqual(self.cli("check", other), (1, "a is in charge\n"))
        self.assertEqual(self.cli("run", other, "--", sys.executable, "-c", "pass")[0], 75)

    def test_job_is_stopped_when_charge_is_lost(self):
        a, _ = self.config("a")
        tool.beat(a)
        self.waited("a")
        threading.Timer(0.5, lambda: Path(a["state"]).write_text("{}")).start()
        start = time.monotonic()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(tool.run(a, [sys.executable, "-c", "import time;time.sleep(60)"], every=0.2), 75)
        self.assertLess(time.monotonic() - start, 20)

    def test_wrong_key_and_repeated_message_are_refused(self):
        a, _ = self.config("a", key="33" * 32)
        with self.assertRaises(urllib.error.HTTPError) as e:
            tool.beat(a)
        self.assertEqual(e.exception.code, 403)
        e.exception.close()
        a, _ = self.config("a")
        with mock.patch.object(tool.time, "time", return_value=time.time()):
            tool.beat(a)
            with self.assertRaises(urllib.error.HTTPError) as e:
                tool.beat(a)
        self.assertEqual(e.exception.code, 409)
        e.exception.close()

    def test_clock_set_back_does_not_extend_charge(self):
        a, _ = self.config("a")
        tool.beat(a)
        self.waited("a")
        state = json.loads(Path(a["state"]).read_text())
        Path(a["state"]).write_text(json.dumps({**state, "tick": state["tick"] - core.LIMIT}))
        self.assertFalse(tool.check(a)[0])

    @unittest.skipUnless(os.name == "posix", "file modes")
    def test_config_readable_by_others_is_refused(self):
        _, path = self.config("a")
        os.chmod(path, 0o644)
        self.assertEqual(self.cli("check", path)[0], 2)


if __name__ == "__main__":
    unittest.main()
