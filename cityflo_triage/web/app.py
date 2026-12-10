"""Agent UI (docs/ui-plan.md §2): server-rendered pages over the Workspace.

Identity is self-declared and unauthenticated: the agent types a name, kept in a cookie, and it
becomes the audit `actor`. Anyone can type any name. This is a documented prototype limitation
(ui-plan §3.6; docs/future-improvements.md). One server process serves every agent; the
Workspace's lock makes claims atomic, so two agents never own the same ticket.

Route handlers are plain `def`s, so FastAPI runs them on its thread pool and concurrent requests
really do race on the Workspace (that is what the multi-agent test exercises).
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..audit import DOWNGRADE_REASONS, PRIORITY_RANK, REFUND_DECISIONS, SAFETY_OUTCOMES, AuditError
from ..domain import Priority
from ..workspace import Workspace
from ..refunds import verified_fare
from ..refunds.reconcile import scanner_overlaps
from . import alerts, queue
from .lead import lead_view
from .panels import PANELS, PanelContext

HERE = Path(__file__).parent
COOKIE = "agent"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")  # no ":", so "channel:sms"-style actors can't be typed
RESERVED = {"system"}  # actors the system writes as; the audit log refuses them for human actions
REFRESH_SECONDS = 15
NOTICES = {  # fixed texts only: nothing from the query string is echoed back
    "empty": "No unclaimed tickets need a human right now.",
    "released": "Ticket released back to the queue.",
    "resolved": "Ticket resolved.",
}


TICKET_ACTION = re.compile(r"/tickets/([^/]+)/[a-z]+")


def safe_back(raw: str | None) -> str:
    """A return address on this site only: a local path, never `//host` or a full URL."""
    raw = raw or ""
    return raw if raw.startswith("/") and not raw.startswith("//") and "\\" not in raw else "/"


def return_to(request: Request) -> str:
    """Where the name form sends the agent afterwards: always a page that opens with GET. After a
    refused POST that is the page the action belongs to (a ticket), or the queue."""
    if request.method == "GET":
        q = request.url.query
        return request.url.path + (f"?{q}" if q else "")
    m = TICKET_ACTION.fullmatch(request.url.path)
    return f"/tickets/{m.group(1)}" if m else "/"


def valid_name(raw: str | None) -> str | None:
    name = (raw or "").strip()
    return name if NAME.fullmatch(name) and name.casefold() not in RESERVED else None


async def form_data(request: Request) -> dict[str, str]:
    """URL-encoded form fields (the only kind these pages post), without a multipart dependency."""
    body = (await request.body()).decode("utf-8", "replace")
    return {k: v[-1] for k, v in parse_qs(body, keep_blank_values=True).items()}


def create_app(ws: Workspace) -> FastAPI:
    """The app serves the given Workspace; its owner (scripts/serve.py, or a test) closes it."""
    app = FastAPI(title="Cityflo support", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    app.state.workspace = ws
    overlaps = scanner_overlaps(ws.run.dataset.trips)  # the run's trips don't change while it is served

    def panel_views(ticket_id: str) -> dict:
        ctx = PanelContext(ws, ws.outcomes[ticket_id], ws.state(ticket_id), overlaps)
        return {name: p.build(ctx) for name, p in PANELS.items()}

    def agent(request: Request) -> str | None:
        return valid_name(request.cookies.get(COOKIE))

    def page(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"agent": agent(request), "lead": False,
                                                          "back": return_to(request),
                                                          "refresh_seconds": REFRESH_SECONDS, **ctx},
                                          status_code=status)

    def problem(request: Request, status: int, message: str, **ctx) -> HTMLResponse:
        return page(request, "problem.html", status, message=message, **ctx)

    def need_agent(request: Request) -> str | HTMLResponse:
        name = agent(request)
        return name or problem(request, 403, "Enter your name before taking actions. Every action is recorded "
                                             "under that name.")

    # --- identity ---------------------------------------------------------------------------------

    @app.post("/identity")
    def set_identity(request: Request, form: dict = Depends(form_data)) -> Response:
        name = valid_name(form.get("name"))
        if not name:
            return problem(request, 400, "Names are 1–40 characters: letters, digits, spaces, dots, dashes "
                                         "or underscores, starting with a letter or digit. "
                                         "\u201csystem\u201d is reserved for automated events.",
                           back=safe_back(form.get("back")))  # keep where they were going
        resp = RedirectResponse(safe_back(form.get("back")), status_code=303)
        resp.set_cookie(COOKIE, name, httponly=True, samesite="lax", max_age=60 * 60 * 12)
        return resp

    @app.post("/identity/clear")
    def clear_identity() -> Response:
        resp = RedirectResponse("/", status_code=303)
        resp.delete_cookie(COOKIE)
        return resp

    # --- queue ------------------------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def queue_page(request: Request, automated: bool = False, notice: str = "") -> HTMLResponse:
        ws.tick()
        return page(request, "queue.html", rows=queue.rows(ws, automated), automated=automated,
                    notice=NOTICES.get(notice), alerts=alerts.band(ws))

    @app.get("/alerts")
    def alert_band() -> JSONResponse:
        """The alert band as JSON, polled by the queue page. A failure is an error status, which the
        page shows as "alerts unavailable": never an empty band that looks like "no alerts"."""
        try:
            ws.tick()
            return JSONResponse(alerts.band(ws), headers={"Cache-Control": "no-store"})
        except AuditError as e:
            return JSONResponse({"error": str(e)}, status_code=503, headers={"Cache-Control": "no-store"})

    @app.get("/queue/rows", response_class=HTMLResponse)
    def queue_rows(request: Request, automated: bool = False) -> HTMLResponse:
        """The queue body alone, for the page's periodic refresh."""
        ws.tick()
        return page(request, "_queue_rows.html", rows=queue.rows(ws, automated))

    @app.post("/next")
    def next_ticket(request: Request) -> Response:
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        try:
            rec = ws.claim_next(name, queue.next_order(ws))
        except AuditError as e:  # shown like any other refusal, never a server error
            return problem(request, 409, str(e))
        if rec is None:
            return RedirectResponse("/?notice=empty", status_code=303)
        return RedirectResponse(f"/tickets/{rec['ticket_id']}", status_code=303)

    # --- ticket -----------------------------------------------------------------------------------

    def known(ticket_id: str) -> bool:
        return ticket_id in ws.outcomes

    @app.get("/tickets/{ticket_id}", response_class=HTMLResponse)
    def ticket_page(request: Request, ticket_id: str) -> HTMLResponse:
        if not known(ticket_id):
            return problem(request, 404, "No such ticket in this run.")
        ws.tick()
        o, s = ws.outcomes[ticket_id], ws.state(ticket_id)
        return page(request, "ticket.html", o=o, s=s, automated=queue.is_automated(o),
                    reason=queue.reason_text(o, s), views=panel_views(ticket_id), open_alert=alerts.OPEN_ALERT)

    @app.get("/tickets/{ticket_id}/panels/{name}", response_class=HTMLResponse)
    def ticket_panel(request: Request, ticket_id: str, name: str) -> HTMLResponse:
        """One panel alone, for refreshing a part of the page."""
        if not known(ticket_id) or name not in PANELS:
            return problem(request, 404, "No such ticket or panel.")
        ws.tick()
        p = PANELS[name]
        return page(request, p.template, view=p.build(PanelContext(ws, ws.outcomes[ticket_id],
                                                                   ws.state(ticket_id), overlaps)))

    @app.post("/tickets/{ticket_id}/claim")
    def claim(request: Request, ticket_id: str) -> Response:
        return act(request, ticket_id, lambda name: ws.claim(ticket_id, name), f"/tickets/{ticket_id}")

    @app.post("/tickets/{ticket_id}/release")
    def release(request: Request, ticket_id: str) -> Response:
        return act(request, ticket_id, lambda name: ws.release(ticket_id, name), "/?notice=released")

    @app.post("/tickets/{ticket_id}/acknowledge")
    def acknowledge(request: Request, ticket_id: str) -> Response:
        return act(request, ticket_id, lambda name: ws.acknowledge(ticket_id, name), f"/tickets/{ticket_id}")

    @app.post("/tickets/{ticket_id}/refund")
    def refund_decision(request: Request, ticket_id: str, form: dict = Depends(form_data)) -> Response:
        """A human refund decision. A reason is required; an amount above the verified fare is
        allowed, but only after the agent confirms it on a second screen."""
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        if not known(ticket_id):
            return problem(request, 404, "No such ticket in this run.")
        decision, reason = form.get("decision", ""), form.get("reason", "").strip()
        if decision not in REFUND_DECISIONS:
            return problem(request, 400, "Choose one of the listed decisions.")
        if not reason:
            return problem(request, 400, "A refund decision needs a reason. Nothing was recorded.")
        amount = None
        if form.get("amount", "").strip():
            try:
                amount = float(form["amount"].replace(",", "").replace("₹", "").strip())
            except ValueError:
                return problem(request, 400, "The amount must be a number of rupees. Nothing was recorded.")
            if not math.isfinite(amount) or amount < 0:
                return problem(request, 400, "The amount must be zero or more. Nothing was recorded.")
        ra = ws.run.refunds.get(ticket_id)
        fare = verified_fare(ra)
        if amount is not None and fare is not None and amount > fare and form.get("confirm_above_fare") != "yes":
            return page(request, "confirm_refund.html", ticket_id=ticket_id, decision=decision, reason=reason,
                        amount=amount, fare=fare)
        return act(request, ticket_id, lambda n: ws.decide_refund(ticket_id, n, decision, reason, amount),
                   f"/tickets/{ticket_id}")

    def act(request: Request, ticket_id: str, action, then: str) -> Response:
        """Every write: needs a name, a known ticket, and the Workspace's own checks (it refuses a
        ticket someone else holds). Refusals are shown, never silently ignored."""
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        if not known(ticket_id):
            return problem(request, 404, "No such ticket in this run.")
        try:
            action(name)
        except AuditError as e:
            return problem(request, 409, str(e))
        return RedirectResponse(then, status_code=303)

    @app.post("/tickets/{ticket_id}/priority")
    def change_priority(request: Request, ticket_id: str, form: dict = Depends(form_data)) -> Response:
        """A human override. Lowering needs a reason code (it feeds the false-escalation metric);
        raising doesn't. The ticket keeps its system assessment alongside the new priority."""
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        if not known(ticket_id):
            return problem(request, 404, "No such ticket in this run.")
        to, code = form.get("to", ""), form.get("reason_code", "").strip() or None
        if to not in ("P1", "P2", "P3"):
            return problem(request, 400, "Choose P1, P2 or P3. Nothing was changed.")
        lowering = PRIORITY_RANK[to] > PRIORITY_RANK[ws.state(ticket_id).priority.value]
        if lowering and code not in DOWNGRADE_REASONS:
            return problem(request, 400, "Lowering a priority needs a reason code. Nothing was changed.")
        comment = form.get("comment", "").strip()
        return act(request, ticket_id, lambda n: ws.change_priority(ticket_id, n, to, code if lowering else None,
                                                                    comment), f"/tickets/{ticket_id}")

    @app.post("/tickets/{ticket_id}/note")
    def add_note(request: Request, ticket_id: str, form: dict = Depends(form_data)) -> Response:
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        text = form.get("text", "").strip()
        if known(ticket_id) and not text:
            return problem(request, 400, "A note needs text. Nothing was recorded.")
        return act(request, ticket_id, lambda n: ws.add_note(ticket_id, n, text), f"/tickets/{ticket_id}")

    @app.post("/tickets/{ticket_id}/resolve")
    def resolve(request: Request, ticket_id: str, form: dict = Depends(form_data)) -> Response:
        """Resolving a P1 records whether the safety call was right (ui-plan §3.3)."""
        name = need_agent(request)
        if not isinstance(name, str):
            return name
        if not known(ticket_id):
            return problem(request, 404, "No such ticket in this run.")
        outcome = form.get("safety_outcome", "").strip() or None
        if ws.state(ticket_id).priority is Priority.P1:
            if outcome not in SAFETY_OUTCOMES:
                return problem(request, 400, "Resolving a P1 needs a safety outcome: confirmed, or a false "
                                             "escalation. Nothing was recorded.")
        else:
            outcome = None
        comment = form.get("comment", "").strip()
        return act(request, ticket_id, lambda n: ws.resolve(ticket_id, n, outcome, comment), "/?notice=resolved")

    # --- lead view --------------------------------------------------------------------------------

    @app.get("/lead", response_class=HTMLResponse)
    def lead(request: Request) -> HTMLResponse:
        ws.tick()
        return page(request, "lead.html", lead=True, escalations=alerts.escalations(ws), **lead_view(ws))

    return app
