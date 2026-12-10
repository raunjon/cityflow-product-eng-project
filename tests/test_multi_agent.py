"""U1 multi-agent integration: several agents, one server instance, racing for work.

Each agent has its own client and its own name cookie. Handlers run on the server's thread pool,
so these requests really are concurrent against one Workspace.
"""
from __future__ import annotations

import threading
from collections import Counter

from fastapi.testclient import TestClient

from cityflo_triage.audit import EventKind, read_log
from cityflo_triage.pipeline import Mode, run
from cityflo_triage.web import create_app
from cityflo_triage.workspace import Workspace
from tests.test_workspace import SAFETY, write_dataset

AGENTS = [f"agent.{n}" for n in "abcdef"]
TICKETS = {f"TCK-M-{i:02d}": (SAFETY if i % 5 == 0 else f"Bus {i} was late today.") for i in range(1, 19)}


def start(tmp_path):
    data = tmp_path / "data"
    write_dataset(data, TICKETS)
    ws = Workspace(run(Mode.OFFLINE, data_dir=data, runs_dir=tmp_path / "runs"), tmp_path / "actions.jsonl")
    app = create_app(ws)
    clients = {}
    for name in AGENTS:
        c = TestClient(app, follow_redirects=False)
        c.cookies.set("agent", name)
        clients[name] = c
    return ws, clients


def race(clients, work):
    """Run work(name, client) for every agent at once; return {name: result}."""
    gate, out, errors = threading.Barrier(len(clients)), {}, []

    def go(name, c):
        try:
            gate.wait(5)
            out[name] = work(name, c)
        except Exception as e:  # surfaced below, not swallowed by the thread
            errors.append(e)
    threads = [threading.Thread(target=go, args=item) for item in clients.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors, errors
    return out


def test_agents_pulling_next_never_share_a_ticket(tmp_path):
    ws, clients = start(tmp_path)
    try:
        def drain(name, c):
            mine = []
            while (r := c.post("/next")).headers["location"].startswith("/tickets/"):
                assert r.status_code == 303
                mine.append(r.headers["location"].rsplit("/", 1)[1])
            return mine
        got = race(clients, drain)
        every = [t for mine in got.values() for t in mine]
        assert Counter(every).most_common(1)[0][1] == 1  # no ticket twice
        assert sorted(every) == sorted(TICKETS)  # and none left behind
        assert sum(1 for mine in got.values() if mine) > 1  # the work really was shared

        # The log agrees: one claim per ticket, by the agent the server handed it to.
        claims = [r for r in read_log(ws.actions_path) if r["kind"] == EventKind.TICKET_CLAIMED.value]
        assert len(claims) == len(TICKETS)
        owner = {t: name for name, mine in got.items() for t in mine}
        assert all(r["actor"] == owner[r["ticket_id"]] for r in claims)

        # Every agent sees everyone's ownership on the queue.
        for name, c in clients.items():
            html = c.get("/queue/rows").text
            for t, who in owner.items():
                row = next(line for line in html.split("<tr")[1:] if f'data-ticket="{t}"' in line)
                assert who in row
    finally:
        ws.close()


def test_agents_claiming_the_same_ticket_get_one_owner(tmp_path):
    ws, clients = start(tmp_path)
    try:
        target = "TCK-M-07"
        codes = race(clients, lambda name, c: c.post(f"/tickets/{target}/claim").status_code)
        assert sorted(codes.values()) == [303] + [409] * (len(AGENTS) - 1)
        winner = next(n for n, code in codes.items() if code == 303)
        assert ws.state(target).claimed_by == winner
        claims = [r for r in read_log(ws.actions_path) if r["kind"] == EventKind.TICKET_CLAIMED.value]
        assert [(r["ticket_id"], r["actor"]) for r in claims] == [(target, winner)]
    finally:
        ws.close()


def test_actions_are_attributed_to_the_agent_who_made_them(tmp_path):
    ws, clients = start(tmp_path)
    try:
        tickets = sorted(TICKETS)
        race(clients, lambda name, c: [c.post(f"/tickets/{t}/claim") for t in tickets[AGENTS.index(name)::len(AGENTS)]])
        race(clients, lambda name, c: [c.post(f"/tickets/{t}/release") for t in tickets[AGENTS.index(name)::len(AGENTS)]])
        recs = [r for r in read_log(ws.actions_path) if r["kind"] in (EventKind.TICKET_CLAIMED.value,
                                                                       EventKind.TICKET_RELEASED.value)]
        assert len(recs) == 2 * len(TICKETS)
        assert all(tickets.index(r["ticket_id"]) % len(AGENTS) == AGENTS.index(r["actor"]) for r in recs)
        assert all(s.claimed_by is None for s in ws.states().values())
        assert ws.integrity()["actions"][0]  # the chain survived concurrent writers
    finally:
        ws.close()
