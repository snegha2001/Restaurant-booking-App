"""Aggregator web app (port 8000): chat page, POST /chat, admin UI.   Run:  uvicorn app:app --port 8000"""
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import registry
from admin import router as admin_router
from pages import router as pages_router
from agent import build_agent, chat, checkpointer

templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))

class ChatIn(BaseModel):
    session_id: str
    message: str

class ChatOut(BaseModel):
    reply: str

@asynccontextmanager
async def lifespan(app: FastAPI):
    registry.init_db()
    async with checkpointer() as saver:       # chat memory in SQLite (survives restarts)
        app.state.agent = await build_agent(saver=saver)   # built once; tools are generic so it never needs rebuilding
        yield

app = FastAPI(title="Restaurant Aggregator", lifespan=lifespan)
app.include_router(admin_router)
app.include_router(pages_router)

@app.get("/", response_class=HTMLResponse)
def chat_page(request: Request):
    return templates.TemplateResponse(request, "chat.html", {})

@app.post("/chat", response_model=ChatOut)
async def chat_endpoint(body: ChatIn):
    return ChatOut(reply=await chat(app.state.agent, body.session_id, body.message))

@app.get("/health")
def health():
    return {"ok": True, "restaurants": [r.name for r in registry.list_restaurants()]}
