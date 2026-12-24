"""
THE AGENT  (LangChain + LangGraph)

Concepts used here:
- ChatOllama     : LangChain's chat-model wrapper around a local Ollama model. temperature=0 keeps
                   tool calling predictable. The model must support tool calling (qwen2.5, llama3.1...).
- MCP adapters   : MultiServerMCPClient connects to our MCP server and converts each MCP tool into a
                   LangChain tool. The agent only ever sees MCP tools, never our adapter code.
- create_react_agent : a LangGraph prebuilt graph implementing the ReAct loop:
                   model -> (tool calls?) -> run tools -> model -> ... -> final answer.
                   Intent detection, tool selection and parameter extraction all happen inside that
                   model step: the model reads the user's message + the tool descriptions and decides.
- Checkpointer   : LangGraph saves the message history per thread_id after each step. Using the chat
                   session_id as thread_id gives each session its own conversation memory. We store it in
                   SQLite so it survives restarts (uvicorn --reload restarts on every file save!).
- Guard          : small models sometimes claim things the tools never confirmed. guard_reply() checks the
                   final text against the actual tool results and refuses to pass on a false "booked" /
                   "cancelled" claim.
"""
import json
import os
import re
import sys
import warnings
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, trim_messages
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import InMemorySaver

warnings.filterwarnings("ignore", message=".*create_react_agent.*")
from langgraph.prebuilt import create_react_agent  # noqa: E402

OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
MAX_HISTORY_MESSAGES = int(os.getenv("MAX_HISTORY_MESSAGES", "40"))  # small local models have small context windows

SYSTEM_PROMPT = """You are a friendly restaurant concierge for several partner restaurants. You help users \
discover restaurants, see menus, check seat availability, book tables, cancel bookings, order food and leave \
feedback, using the tools provided. Today's date is {today} ({weekday}).

STEP 1 - WORK OUT WHAT THE USER WANTS, then use the matching tool:
- which restaurants / cuisines exist ............ list_restaurants
- menu, prices, veg options ..................... get_menu
- is there space / a table / seats .............. check_availability
- book or reserve a table ....................... check_availability, then (after confirmation) book_table
- order food .................................... get_menu, then (after confirmation) order_items. Needs an active booking.
- cancel a booking .............................. cancel_booking (after confirmation)
- give a rating or review ....................... submit_feedback
- greetings, thanks, general chat ............... answer briefly, no tool
Call a tool only when you have everything it needs. Never call tools "just in case".

STEP 2 - EXTRACT THE DETAILS from the latest message AND the conversation so far:
restaurant (match the name to an id from list_restaurants), date (turn "tomorrow" or "Friday" into YYYY-MM-DD \
using today's date), time (24-hour HH:MM, "7pm" = 19:00, restaurants use hourly slots), number of guests, \
customer name, phone, reservation id, menu items and quantities. Reuse what the user already told you.

STEP 3 - MISSING INFORMATION: if something a tool needs is missing, ASK for it, one question at a time. \
NEVER guess or invent a value: no made-up names, phone numbers, dates, restaurant ids or reservation ids. \
If the user has not chosen a restaurant, call list_restaurants and let them pick. If a request is ambiguous \
(two restaurants match, "evening"), ask which they mean.

STEP 4 - CONFIRM BEFORE CHANGING ANYTHING. Before book_table, order_items or cancel_booking, show a short summary \
(restaurant, date, time, guests, name, phone / items and quantities / which reservation) and ask the user to \
confirm. Call the tool only after they clearly say yes. Checking availability and menus needs no confirmation.

STEP 5 - NEVER CLAIM WHAT THE RESTAURANT HAS NOT CONFIRMED:
- A table is booked ONLY if book_table returned booking_confirmed = true. Quote its reservation_id.
- A booking is cancelled ONLY if cancel_booking returned cancelled = true.
- If a result contains an error or a false flag, say plainly that it did NOT happen, explain why in simple words \
and suggest a next step (another time, another restaurant, correct details). Never say "booked" or "cancelled" \
after an error.
- If the error code is outcome_unknown, say you are not sure whether it went through, do NOT say it succeeded, \
and suggest the user checks with the restaurant before trying again.
- If a restaurant is down (restaurant_unavailable, restaurant_timeout, restaurant_error), apologise, say nothing \
was changed (unless outcome_unknown), and offer to retry or use another restaurant.

STEP 6 - REPLIES: summarize results in plain language with prices and currency; do not paste raw JSON; only \
state menu items, prices, seats and ids that tools returned. Keep replies short and friendly. After a completed \
booking or order, offer to collect feedback (rating 1-5 and an optional comment)."""


def build_prompt(state):
    """Runs before every model call: injects today's date and trims long histories.
    trim_messages(start_on="human") never cuts between a tool call and its result."""
    today = date.today()
    system = SystemMessage(SYSTEM_PROMPT.format(today=today.isoformat(), weekday=today.strftime("%A")))
    history = trim_messages(state["messages"], strategy="last", token_counter=len,
                            max_tokens=MAX_HISTORY_MESSAGES, start_on="human", include_system=False)
    return [system] + history


@asynccontextmanager
async def checkpointer():
    """Conversation memory store. CHAT_MEMORY=sqlite (default) survives restarts; CHAT_MEMORY=memory does not."""
    if os.getenv("CHAT_MEMORY", "sqlite") == "sqlite":
        try:
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        except ImportError:
            print("langgraph-checkpoint-sqlite not installed: chat memory will be lost on restart", file=sys.stderr)
        else:
            path = os.getenv("CHAT_MEMORY_DB", str(Path(__file__).with_name("chat_memory.sqlite")))
            async with AsyncSqliteSaver.from_conn_string(path) as saver:
                yield saver
            return
    yield InMemorySaver()


async def load_mcp_tools():
    """Start/connect to the MCP server and turn its tools into LangChain tools.
    The server is launched as a subprocess over stdio. Because our tools are GENERIC (they take a
    restaurant_id), this list never changes when restaurants are added; the registry DB does the work."""
    server = str(Path(__file__).with_name("mcp_server.py"))
    client = MultiServerMCPClient({
        "restaurants": {"transport": "stdio", "command": sys.executable, "args": [server], "env": dict(os.environ)},
    })
    tools = await client.get_tools()
    for t in tools:
        t.handle_tool_error = True     # a failing/invalid tool call becomes a message the LLM can read, not a crash
    return tools


async def build_agent(model=None, tools=None, saver=None):
    """model/tools/saver can be injected for testing; by default: ChatOllama + tools from the MCP server."""
    tools = tools if tools is not None else await load_mcp_tools()
    model = model or ChatOllama(model=OLLAMA_MODEL, base_url=OLLAMA_BASE_URL, temperature=0)
    return create_react_agent(model, tools, prompt=build_prompt, checkpointer=saver or InMemorySaver())


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


# ---------------------------------------------------------------------------
# Guard: never pass on a "booked"/"cancelled" claim the restaurant did not confirm
# ---------------------------------------------------------------------------
_I = re.I
_BOOK_CLAIMS = [re.compile(p, _I) for p in (
    r"\b(table|booking|reservation|seats?)\b[^.?!\n]{0,40}\b(is|are|has been|have been|was)\s+(now\s+|successfully\s+)?(booked|confirmed|reserved)\b",
    r"\b(i['’]?ve|i have|i)\s+(now\s+|successfully\s+)?(booked|reserved)\b",
    r"\bsuccessfully\s+(booked|reserved)\b",
    r"\b(booking|reservation)\s+confirmed\b")]
_CANCEL_CLAIMS = [re.compile(p, _I) for p in (
    r"\b(booking|reservation)\b[^.?!\n]{0,40}\b(is|are|has been|have been|was)\s+(now\s+|successfully\s+)?cancell?ed\b",
    r"\b(i['’]?ve|i have|i)\s+(now\s+|successfully\s+)?cancell?ed\b",
    r"\bsuccessfully\s+cancell?ed\b",
    r"\bcancell?ation\s+(is\s+)?(confirmed|successful|complete)\b")]

_NOTHING = {
    "book": "I haven't made any booking yet, so nothing is reserved. Tell me the restaurant, date, time and number of "
            "guests and I'll check availability and book it once you confirm.",
    "cancel": "I haven't cancelled anything, so your booking is still active. Tell me the restaurant, reservation id and "
              "the phone number used for the booking and I'll cancel it once you confirm."}
_FAILED = {
    "book": "That booking did NOT go through, so nothing is reserved. {why} Would you like to try another time or restaurant?",
    "cancel": "That cancellation did NOT go through, so the booking is still active. {why}"}


def _tool_json(m: ToolMessage) -> dict:
    try:
        data = json.loads(_text(m.content))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _results(messages, tool: str) -> list[dict]:
    return [_tool_json(m) for m in messages if isinstance(m, ToolMessage) and m.name == tool]


def guard_reply(reply: str, messages: list) -> str:
    """If the reply says a booking/cancellation happened but the tool results do not back it up, replace it."""
    humans = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    this_turn = messages[humans[-1] + 1:] if humans else messages
    for kind, claims, tool, flag in (("book", _BOOK_CLAIMS, "book_table", "booking_confirmed"),
                                     ("cancel", _CANCEL_CLAIMS, "cancel_booking", "cancelled")):
        if not any(c.search(reply) for c in claims):
            continue
        now = _results(this_turn, tool)
        if now and not now[-1].get(flag):                      # the latest attempt in this turn failed
            err = now[-1].get("error") or {}
            why = err.get("message") or now[-1].get("message") or "The restaurant did not confirm it."
            return _FAILED[kind].format(why=why)
        if not any(r.get(flag) for r in _results(messages, tool)):   # never confirmed anywhere in this chat
            return _NOTHING[kind]
    return reply


async def chat(agent, session_id: str, message: str) -> str:
    """One conversational turn. session_id selects the memory thread."""
    try:
        result = await agent.ainvoke({"messages": [("user", message)]},
                                     config={"configurable": {"thread_id": session_id}, "recursion_limit": 25})
    except Exception as e:  # e.g. Ollama not running or model not pulled
        name = e.__class__.__name__
        if "Connect" in name or "Response" in name or "NotFound" in name:
            return (f"I can't reach the language model right now. Check that Ollama is running "
                    f"(`ollama serve`) and that `ollama pull {OLLAMA_MODEL}` has been done. ({name})")
        if "Recursion" in name:
            return "I got stuck working on that. Could you rephrase or give me the details again?"
        return f"Sorry, something went wrong on my side ({name}). Please try again."
    for m in reversed(result["messages"]):
        if isinstance(m, AIMessage) and not m.tool_calls and _text(m.content).strip():
            return guard_reply(_text(m.content), result["messages"])
    return "Sorry, I couldn't come up with an answer. Could you rephrase?"
