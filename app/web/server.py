"""FastAPI server for the web UI (D59). Same Pipeline, auth, sessions and privacy code as the Streamlit app;
this file only adds HTTP. Run:  uv run uvicorn app.web.server:app --port 8000

One Pipeline is shared by every login. Each turn gets the caller's own app clock, so one person's test date never
leaks into another's turn, and turns of different people run at the same time (D65). One person's turns run one
after the other, because the next message builds on the reply before it.
"""
from __future__ import annotations

import json
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import auth, db, logs, privacy, seed
from app.clock import Clock
from app.config import Settings, load_settings
from app.guardrails.templates import contacts_footer
from app.llm import LLM, LLMError
from app.memory import facts as facts_mod
from app.memory import sessions as sess
from app.pipeline import Pipeline

from . import guides, insights, views
from .sessions import COOKIE, SessionStore, UserLocks, WebSession

STATIC = Path(__file__).parent / "static"
COUNTRIES = ("IN", "US", "GB", "OTHER")
MAX_MESSAGE_CHARS = 2000
TROUBLE = "I'm having trouble replying right now. Please try again in a minute."


@dataclass
class Services:
    settings: Settings
    llm: LLM
    db_path: str
    pipeline: Pipeline
    store: SessionStore
    turn_locks: UserLocks

    def conn(self):
        return db.connect(self.db_path)


def running_console() -> str:
    """Address of the developer console, or "" when it is switched off or not running (the page then hides the link)."""
    url = os.environ.get("WEB_CONSOLE_URL", "http://localhost:8501").strip()
    if not url:
        return ""
    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname or "", u.port or (443 if u.scheme == "https" else 80)), timeout=0.3):
            return url
    except OSError:
        return ""


# ------------------------------------------------------------------------------------------------ request bodies
class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class SignupIn(LoginIn):
    country: str = "IN"


class DateIn(BaseModel):
    date: str | None = None            # ISO date, or null for the real date


class CountryIn(BaseModel):
    country: str


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    client_turn_id: str | None = Field(default=None, max_length=64)


class DeleteIn(BaseModel):
    confirm_username: str


# ------------------------------------------------------------------------------------------------ app factory
def create_app(settings: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    s = settings or load_settings()
    logs.configure(s.log_level, s.log_hmac_salt, s.log_content)
    path = str(s.path(s.sqlite_path))
    conn = db.connect(path)
    db.init_schema(conn)
    llm = llm or LLM(s)
    if conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0:
        seed.seed_demo(conn, llm, "fixture", Clock())
    conn.close()
    svc = Services(s, llm, path, Pipeline(s, llm, Clock(s.app_today_override or None), db_path=path),
                   SessionStore(s.app_today_override or None), UserLocks())

    api = FastAPI(title="BA coaching assistant", docs_url=None, redoc_url=None)

    @api.middleware("http")
    async def no_stale_page(request: Request, call_next):
        """The page and its files are always re-checked (ETag keeps it cheap), so an update never runs old JS."""
        resp = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    def current(ba_session: str | None = Cookie(default=None)) -> WebSession:
        ws = svc.store.get(ba_session)
        if ws is None:
            raise HTTPException(401, "Please log in.")
        return ws

    def _start(req: Request, resp: Response, uid: int, username: str) -> dict:
        token = svc.store.create(uid, username)
        https = "https" in (req.url.scheme, req.headers.get("x-forwarded-proto"))     # hosted behind an https proxy
        resp.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=https, max_age=12 * 3600)
        return {"ok": True}

    # ---------------------------------------------------------------------------- auth
    @api.post("/api/login")
    def login(body: LoginIn, req: Request, resp: Response):
        c = svc.conn()
        try:
            uid = auth.verify(c, body.username, body.password)
        finally:
            c.close()
        if not uid:
            raise HTTPException(401, "Wrong username or password.")
        return _start(req, resp, uid, auth.normalise_username(body.username))

    @api.post("/api/signup")
    def signup(body: SignupIn, req: Request, resp: Response):
        if body.country not in COUNTRIES:
            raise HTTPException(400, "Unknown country.")
        c = svc.conn()
        try:
            uid = auth.create_user(c, body.username, body.password, body.country)
        except auth.AuthError as e:
            raise HTTPException(400, str(e)) from e
        finally:
            c.close()
        return _start(req, resp, uid, auth.normalise_username(body.username))

    @api.post("/api/logout")
    def logout(resp: Response, ba_session: str | None = Cookie(default=None)):
        svc.store.drop(ba_session)
        resp.delete_cookie(COOKIE)
        return {"ok": True}

    @api.get("/api/me")
    def me(ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            u = auth.get_user(c, ws.user_id)
        finally:
            c.close()
        if u is None:
            raise HTTPException(401, "Please log in.")
        return {"username": ws.username, "country": u["country"], "risk_state": u["risk_state"],
                "app_date": ws.clock.today().isoformat(), "real_date": date.today().isoformat(),
                "countries": list(COUNTRIES),
                "console_url": running_console()}

    # ---------------------------------------------------------------------------- settings in the sidebar
    @api.post("/api/date")
    def set_date(body: DateIn, ws: WebSession = Depends(current)):
        try:
            ws.clock.set_date(body.date or None)
        except ValueError as e:
            raise HTTPException(400, "Use a date like 2026-12-17.") from e
        return {"app_date": ws.clock.today().isoformat()}

    @api.post("/api/country")
    def set_country(body: CountryIn, ws: WebSession = Depends(current)):
        if body.country not in COUNTRIES:
            raise HTTPException(400, "Unknown country.")
        c = svc.conn()
        try:
            auth.set_country(c, ws.user_id, body.country)
        finally:
            c.close()
        return {"country": body.country}

    @api.post("/api/new-session")
    def new_session(ws: WebSession = Depends(current)):
        ws.force_new = True
        return {"ok": True}

    @api.post("/api/safe")
    def confirm_safe(ws: WebSession = Depends(current)):
        ws.confirmed_safe = True
        return {"ok": True}

    # ---------------------------------------------------------------------------- chat
    @api.get("/api/chat")
    def chat(ws: WebSession = Depends(current)):
        today = ws.clock.today()
        if ws.force_new:
            return {"session_id": None, "messages": []}
        c = svc.conn()
        try:
            rs = sess.load_session_for_resume(c, ws.user_id, ws.clock, svc.settings)
        finally:
            c.close()
        return {"session_id": rs.session_id,
                "messages": [views.message(m, today) for m in rs.messages] if rs.resumable else []}

    @api.post("/api/chat")
    def send(body: MessageIn, ws: WebSession = Depends(current)):
        text = body.text.strip()
        if not text:
            raise HTTPException(400, "Empty message.")
        c = svc.conn()
        try:
            with svc.turn_locks.of(ws.user_id):
                now = ws.clock.now().isoformat(timespec="seconds")
                try:
                    turn = svc.pipeline.handle_turn(c, ws.user_id, text, body.client_turn_id or str(uuid.uuid4()),
                                                    force_new_session=ws.force_new,
                                                    user_confirmed_safe=ws.confirmed_safe, clock=ws.clock)
                    reply = {"role": "assistant", "text": turn.reply_text, "rendered": turn.segments,
                             "created_at": now, "route": turn.route}
                except Exception as e:      # noqa: BLE001  any failure still shows the crisis contacts
                    if not isinstance(e, LLMError):
                        logs.event("web_turn_failed", level="ERROR", error=logs.redact_exc(e))
                    u = auth.get_user(c, ws.user_id)
                    footer = contacts_footer(u["country"] if u else None)
                    reply = {"role": "assistant", "text": f"{TROUBLE} {footer}",
                             "rendered": [{"text": TROUBLE, "labels": []}, {"text": footer, "labels": [], "code": True}],
                             "created_at": now, "route": "error"}
                ws.force_new = ws.confirmed_safe = False
            u = auth.get_user(c, ws.user_id)
            risk = u["risk_state"] if u else "none"
        finally:
            c.close()
        today = ws.clock.today()
        return {"user": views.message({"role": "user", "text": text, "created_at": now}, today),
                "assistant": views.message(reply, today), "risk_state": risk}

    # ---------------------------------------------------------------------------- past chats (D50, D53)
    @api.get("/api/chats")
    def chats(ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            rs = sess.load_session_for_resume(c, ws.user_id, ws.clock, svc.settings)
            cur = None if ws.force_new else rs.session_id
            items = sess.list_chats(c, ws.user_id, current_session_id=cur)
        finally:
            c.close()
        return {"chats": [views.chat_item(it, ws.clock.today()) for it in items]}

    @api.get("/api/chats/{session_id}")
    def chat_view(session_id: int, ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            msgs = sess.chat_messages(c, ws.user_id, session_id)
        finally:
            c.close()
        if not msgs:
            raise HTTPException(404, "Chat not found.")
        return {"messages": [views.message(m, ws.clock.today()) for m in msgs]}

    @api.post("/api/chats/{session_id}/continue")
    def chat_continue(session_id: int, ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            ok = sess.reopen_session(c, ws.user_id, session_id, ws.clock)
        finally:
            c.close()
        if not ok:
            raise HTTPException(404, "Chat not found.")
        ws.force_new = False
        return {"ok": True}

    # ---------------------------------------------------------------------------- my data (privacy, G4)
    @api.get("/api/data")
    def my_data(ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            current_facts = [views.fact_row(f) for f in facts_mod.current_facts(c, ws.user_id)]
            history = privacy.export_user(c, ws.user_id).get("facts", [])
        finally:
            c.close()
        return {"facts": current_facts, "history": history}

    @api.get("/api/data/export")
    def export(ws: WebSession = Depends(current)):
        c = svc.conn()
        try:
            data = privacy.export_user(c, ws.user_id)
        finally:
            c.close()
        return Response(json.dumps(data, indent=2, default=str), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="my_data.json"'})

    @api.post("/api/data/delete")
    def delete(body: DeleteIn, resp: Response, ws: WebSession = Depends(current)):
        if auth.normalise_username(body.confirm_username) != ws.username:
            raise HTTPException(400, "Type your username to confirm.")
        c = svc.conn()
        try:
            with svc.turn_locks.of(ws.user_id):              # never while one of this user's turns is being written
                privacy.delete_user_data(c, ws.user_id, ws.clock, svc.settings.log_hmac_salt)
        finally:
            c.close()
        svc.store.drop_user(ws.user_id)
        resp.delete_cookie(COOKIE)
        return {"ok": True}

    # ---------------------------------------------------------------------------- observability
    @api.get("/api/observability")
    def observability(ws: WebSession = Depends(current)):
        c = svc.conn()                       # counts, codes and timings only (no text, facts or user ids)
        try:
            return insights.observability(c)
        finally:
            c.close()

    # ---------------------------------------------------------------------------- the cited guide
    @api.get("/guides/{doc_id}")
    def guide(doc_id: str, ws: WebSession = Depends(current)):
        """The PDF the index was built from, so "#page=12" is the page that was cited. If the file is not on this
        machine, or SERVE_GUIDE_PDFS=false (public hosting: some guides are "all rights reserved"), the publisher's
        copy opens instead."""
        spec = guides.by_id(doc_id)
        if spec is None:
            raise HTTPException(404, "Guide not found.")
        pdf = s.path(s.raw_docs_dir) / spec.file
        if s.serve_guide_pdfs and pdf.is_file():
            return FileResponse(pdf, media_type="application/pdf", filename=spec.file,
                                content_disposition_type="inline")
        return RedirectResponse(spec.source_url)

    # ---------------------------------------------------------------------------- page
    @api.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    api.mount("/static", StaticFiles(directory=STATIC), name="static")
    api.state.services = svc
    return api


def __getattr__(name: str):
    """`uvicorn app.web.server:app` builds the app on first access (importing this module stays cheap)."""
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
