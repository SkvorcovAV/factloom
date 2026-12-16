"""One FastAPI process per installation. Serve behind a limiting HTTPS proxy."""
import os
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field

from .core import Fact, Source, Record, Text, Short, extract, chat_model, augment, dedupe
from .payments import Billing
from .store import Store

HERE = Path(__file__).parent
Batch = Annotated[list[Fact], Field(min_length=1, max_length=100)]


class Contribution(Record):
    facts: Batch
    rights_confirmed: Literal[True]


class Download(Record):
    limit: int = Field(default=10, ge=1, le=100)
    history: bool = False
    offset: int = Field(default=0, ge=0, le=1000000000)


class Input(Record):
    text: str = Field(min_length=1, max_length=30000)
    source: Source
    scope: Text
    condition: Short = ""


def create_app(path=None, billing=None, generate=None):
    store = Store(path or os.getenv("FACTLOOM_DB", "factloom.db"))
    billing = billing or Billing.load()
    model = os.getenv("FACTLOOM_MODEL", "")
    if model and generate is None:
        generate = chat_model(os.getenv("MODEL_URL", "http://127.0.0.1:11434/v1"),
                              model, os.getenv("MODEL_KEY", ""))
    app = FastAPI(title="Factloom", version="0.1.0")
    app.state.store = store

    def user(authorization: str = Header("")):
        uid = store.identify(authorization[7:]) if authorization.startswith("Bearer ") else None
        if not uid:
            raise HTTPException(401, "Укажите действующий ключ участника")
        return uid

    @app.middleware("http")
    async def privacy(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        return response

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(HERE / "index.html")

    @app.get("/app.js", include_in_schema=False)
    def script():
        return FileResponse(HERE / "app.js")

    @app.get("/style.css", include_in_schema=False)
    def styles():
        return FileResponse(HERE / "style.css")

    @app.get("/v1/config")
    def config():
        pack = dict(cents=billing.cents, credits=billing.credits, live=billing.live)
        return {"pack": pack if billing.enabled else None,
                "model": model or bool(generate)}

    @app.post("/v1/register")
    def register():
        return {"token": store.register()}

    @app.get("/v1/account")
    def account(uid=Depends(user)):
        return store.account(uid)

    @app.post("/v1/extract")
    def parse(data: Input, uid=Depends(user)):
        if not generate:
            raise HTTPException(503, "Модель не настроена. Задайте FACTLOOM_MODEL при запуске.")
        try:
            facts = extract(data.text, data.source, data.scope, generate, data.condition)
            return list(dedupe(facts))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, httpx.HTTPError):
            raise HTTPException(502, "Проверьте подключение модели, JSON и дословные цитаты.") from None

    @app.post("/v1/augment")
    def training(facts: Batch):
        return list(augment(facts))

    @app.post("/v1/submit")
    def submit(data: Contribution, uid=Depends(user)):
        if any(not f.source.license for f in data.facts):
            raise HTTPException(422, "Для каждого факта укажите условия распространения.")
        return store.submit(uid, data.facts)

    @app.post("/v1/download")
    def download(data: Download, uid=Depends(user)):
        return store.download(uid, data.limit, data.history, data.offset)

    @app.post("/v1/checkout")
    def checkout(uid=Depends(user)):
        if not billing.enabled:
            raise HTTPException(503, "Платежи отключены")
        try:
            return {"url": billing.checkout(store, uid)}
        except (ValueError, KeyError, httpx.HTTPError):
            raise HTTPException(502, "Stripe Checkout недоступен") from None

    @app.post("/v1/webhook")
    async def webhook(request: Request, stripe_signature: str = Header("")):
        try:
            changed = billing.receive(store, await request.body(), stripe_signature)
            return {"credited": changed}
        except (ValueError, TypeError, KeyError):
            raise HTTPException(400, "Invalid payment notification") from None

    return app
