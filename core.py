"""Timing rules for "one machine in charge", kept separate from all input and output.

FORGET  the witness forgets a silent machine after this long
LIMIT   a machine without a fresh answer stops being in charge after this long
HOLD    a machine that was away waits this long before it takes charge again

Safe because LIMIT < FORGET (a silent machine has stopped before anyone replaces it) and
LIMIT < HOLD (a stand-in has stopped, or has heard of the return, before the owner resumes)."""
FORGET, LIMIT, HOLD = 155.0, 110.0, 240.0


class Witness:
    """Remembers who was heard recently. After a restart it stays silent for FORGET seconds,
    because a witness without memory could name a stand-in while the owner is still at work."""

    def __init__(self, order, now):
        if len(set(order)) != len(order) or not order:
            raise ValueError("order must list each machine once")
        self.order, self.ready_at, self.heard = list(order), now + FORGET, {}

    def beat(self, node, now):
        if node not in self.order:
            raise ValueError("unknown machine")
        self.heard[node] = now
        seen = [n for n in self.order if n in self.heard and now - self.heard[n] < FORGET]
        return {"ready": now >= self.ready_at, "seen": seen, "first": seen[0]}


def record(state, answer, asked):
    """Store an answer. `asked` is the time just before the question was sent, which is the safe side."""
    state = dict(state)
    if not answer["ready"]:
        return state
    if asked - state.get("asked", float("-inf")) > LIMIT:
        state["hold_until"] = asked + HOLD
    state.update(asked=asked, first=answer["first"], seen=answer["seen"])
    return state


def in_charge(node, state, now):
    """Return (allowed, reason)."""
    if "asked" not in state:
        return False, "no answer from the witness yet"
    age = now - state["asked"]
    if not 0 <= age < LIMIT:
        return False, "no recent answer from the witness"
    if state["first"] != node:
        return False, state["first"] + " is in charge"
    if now < state.get("hold_until", 0):
        return False, "just came back; waiting"
    return True, "in charge"
