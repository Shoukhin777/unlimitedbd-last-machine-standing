# Last Machine Standing

Let exactly one of several machines run shared jobs, even when only one is left, without a quorum.

**Created and owned by Shoukhin.** Python 3.10 or later, standard library only.

A quorum needs more than half of the machines. With five machines, three failures stop everything, although two are fine. Many small setups would rather keep going down to the last machine.

This tool uses an outside witness instead: one small server that every machine reports to. The first machine on your list that the witness still hears is in charge.

## Timing

| Rule | Seconds |
| --- | --- |
| A machine without an answer stops being in charge | 110 |
| The witness forgets a silent machine | 155 |
| A machine that was away waits before it takes charge again | 240 |

A silent machine has therefore stopped before anyone replaces it. A witness that restarts names nobody for its first 155 seconds, because it has forgotten who was at work.

The tests simulate 72 hours of random outages of machines, links and the witness, and check every second that never two machines are in charge. They also remove a rule on purpose and check that the simulation catches it.

## Set up

Make one key per machine with `python tool.py key`. On the outside server, `witness.json`:

```json
{"port": 8700, "order": ["server", "nas", "laptop"],
 "keys": {"server": "KEY1", "nas": "KEY2", "laptop": "KEY3"}}
```

    python tool.py witness witness.json

It listens on this computer only. Put an HTTPS reverse proxy in front of it. On each machine, `machine.json`:

```json
{"node": "nas", "key": "KEY2", "witness": "https://witness.example.org", "state": "/var/lib/standing/state.json"}
```

Run `python tool.py beat machine.json` every 30 seconds from a timer. Both files must be readable by their owner only (`chmod 600`).

## Use

In a systemd service or timer job:

    ExecCondition=/usr/bin/python3 /opt/standing/tool.py check /etc/standing/machine.json

For a longer job, let the tool stop it when the machine loses charge:

    python tool.py run machine.json -- ./nightly-report.sh

Messages are signed in both directions, and old or repeated ones are refused. Clocks may differ by up to 60 seconds.

## Limits

While the witness is unreachable, no machine is in charge after 110 seconds. It decides who runs a job; it does not copy your data.

**What it touches:** `run` starts and stops the command you give it. `witness` opens one port.

## Tests

    python -m unittest -v

The tests run on Linux and Windows with Python 3.10 and 3.13. They use made-up data and no outside service.

## License

MIT
