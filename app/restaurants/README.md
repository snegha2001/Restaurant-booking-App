# Restaurant Aggregator: LangChain + MCP + Ollama (learning project)

A chatbot that talks to several independent restaurant backends through ONE MCP layer. New restaurants are added
from an admin UI (a database row + a JSON mapping): no code change, no restart.

    Chat UI -> Agent (LangGraph + ChatOllama) -> MCP tools -> Adapter engine -> Restaurant API (A / B / C ...)

## Folder structure
    docker-compose.yml, init.sql      MySQL only (creates restaurant_a_db, restaurant_b_db, aggregator_db)
    .env.example
    restaurant_a/   REST, X-API-Key, YYYY-MM-DD            port 8001  (MySQL)
    restaurant_b/   RPC style, Bearer, DD-MM-YYYY, paise    port 8002  (MySQL)
    restaurant_c/   JSON-RPC, no auth, USD strings          port 8003  (SQLite; the DEMO restaurant for step 3)
    aggregator/                                             port 8000
      models.py registry.py adapter.py unified.py   registry table, generic adapter engine, unified schema
      seed_registry.py                              registers A and B as plain rows (no special cases)
      mcp_server.py                                 7 generic MCP tools (incl. cancel_booking)
      agent.py chat_cli.py                          LangGraph agent, terminal chat
      app.py admin.py pages.py templates/           chat page, POST /chat, admin UI, restaurant browse pages
      test_phase2.py ... test_phase6.py, test_pages.py   checks (phase 6 = cancellation, validation, failures, guard, memory)

## Setup
Python 3.11+, Docker, Ollama.

    ollama pull qwen2.5:7b            # or llama3.1:8b (set OLLAMA_MODEL). The model MUST support tool calling.
    docker compose up -d              # MySQL
    cp .env.example .env && export $(grep -v '^#' .env | xargs)
    for d in restaurant_a restaurant_b restaurant_c aggregator; do pip install -r $d/requirements.txt; done

## Run order (one terminal each; restaurants create their tables and seed data on startup)
    cd restaurant_a && uvicorn main:app --port 8001
    cd restaurant_b && uvicorn main:app --port 8002
    cd aggregator   && python seed_registry.py && uvicorn app:app --port 8000
    ollama serve                      # if not already running
Open http://127.0.0.1:8000 (chat), http://127.0.0.1:8000/restaurants (browse each restaurant's menu and check seats)
and http://127.0.0.1:8000/admin. Restaurant C is started later, in the demo.
Terminal chat instead of the web page: `cd aggregator && python chat_cli.py`.

## Example curl calls
    # Restaurant A
    curl -H "X-API-Key: restaurant-a-secret" localhost:8001/menu
    curl -H "X-API-Key: restaurant-a-secret" "localhost:8001/tables/availability?date=2026-11-20&time=19:00&guests=4"
    curl -H "X-API-Key: restaurant-a-secret" -H "Content-Type: application/json" localhost:8001/reservations \
      -d '{"customer_name":"Snegha","phone":"9999999999","date":"2026-11-20","time":"19:00","guests":4}'
    # Restaurant B
    curl -X POST -H "Authorization: Bearer restaurant-b-secret" localhost:8002/api/v2/getMenu
    curl -X POST -H "Authorization: Bearer restaurant-b-secret" -H "Content-Type: application/json" localhost:8002/api/v2/checkSeats \
      -d '{"slot":{"day":"20-11-2026","hour":"20:00"},"party_size":4}'
    # Restaurant C (JSON-RPC, no auth)
    curl localhost:8003/rpc -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"menu.list","params":{}}'
    # The chatbot API
    curl localhost:8000/chat -H "Content-Type: application/json" -d '{"session_id":"demo","message":"Which restaurants do you have?"}'
Errors: A `{"error":{"code":"slot_full|invalid_item|unknown_reservation|..."}}`, B `{"status":"error","code":"SLOT_FULL|..."}`.

## How the agent covers the 8 requirements
| # | Requirement | Where |
|---|---|---|
| 1 | Intent detection (menu / availability / booking / cancellation / order / feedback) | `SYSTEM_PROMPT` step 1 in `agent.py` (intent -> tool table); the LLM decides |
| 2 | Tool selection by the LLM | `create_react_agent` + the tool docstrings in `mcp_server.py` |
| 3 | Parameter extraction (restaurant, date, time, guests, name, phone, ids) | prompt step 2 (name -> id, "tomorrow" -> date, "7pm" -> 19:00) + validation in `adapter.py` that rejects bad values with a hint |
| 4 | Missing info -> ask, never guess | prompt step 3 + `missing_information` errors for placeholder names/phones/ids (`adapter.py`) |
| 5 | MCP standardises different API formats | `adapter.py` + registry mappings (A, B, C all look identical to the agent) |
| 6 | Conversation memory | LangGraph checkpointer per `session_id`, stored in SQLite (`chat_memory.sqlite`) so it survives restarts |
| 7 | API failure handling | `adapter._call`: reads retried once, writes never retried, timeouts on writes -> `outcome_unknown`, 5xx / garbage replies -> never treated as success; tool errors become messages, not crashes |
| 8 | Never confirm before the restaurant confirms | tools return `booking_confirmed` / `cancelled` flags set only from the restaurant's reply; prompt step 5; `guard_reply()` in `agent.py` blocks a "booked"/"cancelled" claim the tool results do not back up |

Cancellation needs the reservation id AND the phone number used to book (the restaurant APIs check it, so nobody can
cancel someone else's booking). Cancelling gives the seats back; food cannot be ordered on a cancelled booking.
A restaurant whose mapping has no `cancel` operation simply answers "does not support cancellation here".

## Example conversation (what good behaviour looks like; exact wording varies by model)
    you> Hi, what restaurants are there?
    bot> Two options: Spice Garden (North Indian) and Bella Trattoria (Italian). Which one?
    you> Spice Garden. Table for 4 tomorrow at 7pm.
    bot> What name and phone number should I put the booking under?
    you> Snegha, 9999999999
    bot> Please confirm: Spice Garden, 2026-11-15 at 19:00, 4 guests, Snegha (9999999999). Shall I book it?
    you> yes
    bot> Booked! Your reservation id is 1. Would you like to see the menu and order food?
    you> 2 paneer tikka and 4 butter naan
    bot> To confirm: 2 x Paneer Tikka (220 INR), 4 x Butter Naan (45 INR). Place the order?
    you> yes
    bot> Order placed, total 620 INR. Would you like to leave feedback?
    you> Actually I need to cancel the booking
    bot> Sure. Which restaurant, and what phone number did you book with?
    you> Spice Garden, 9876501234
    bot> To confirm: cancel reservation 1 at Spice Garden (2026-11-15, 19:00, 4 guests)?
    you> yes
    bot> Done: reservation 1 is cancelled and the seats are released.

## Demo script
**(a) Book at A and order.** In the chat: "Book a table for 4 at Spice Garden tomorrow 19:00 under Snegha, 9999999999."
Confirm, then "order 2 paneer tikka". Check the database: `SELECT * FROM restaurant_a_db.reservations;` (seats in `slots`
went down by 4).

**(b) Book at B and leave feedback.** New chat (reload the page): "Table for 2 at Bella Trattoria, day after tomorrow 20:00."
Confirm; order a Margherita Pizza; then give "5 stars, loved it". B stores dates as DD-MM-YYYY and prices in paise, but you
never see that: the adapter converts. Check `restaurant_b_db.reviews`.

**(c) Add a NEW restaurant with no restart.**
1. Start the third API: `cd restaurant_c && uvicorn main:app --port 8003`
2. In the chat ask "which restaurants do you have?" (two are listed).
3. Open /admin -> **+ Add restaurant**. Fill in: Name `Sushi Zen`, Cuisine `Japanese`, Base URL `http://127.0.0.1:8003`,
   Auth type `none`, Currency `USD`, and replace the JSON box with the contents of `restaurant_c/mapping.json`. Save.
4. Click **Test connection** on the new row: "OK (10 menu items)".
5. Back in the SAME chat: "which restaurants do you have?" Sushi Zen is now listed. Book a table and order a Dragon Roll;
   prices show in USD. Nothing was restarted.
6. Click **Disable** in /admin and ask again: it disappears. Enable it to bring it back.
Why it works: MCP tools are generic (`restaurant_id` is an argument) and read the registry DB on every call.

## Mapping format (what the admin form edits)
Per operation (`menu, availability, book, order, feedback`): `method`, `path`, `query`/`body` templates and `response`.
- Templates use Jinja2 `{{placeholders}}`: `date, time, guests, customer_name, phone, reservation_id, rating, comment, items`.
  A lone `"{{guests}}"` keeps its type (int stays int); `"{{date}} {{time}}"` makes a string; `"{{x | int}}"` converts.
  `{"$for": "items", "as": "it", "template": {...}}` repeats a template per ordered item.
- `response`: JSONPath. `menu` needs `items_path` + `fields` (id, name, price, veg). Use `null` for fields the API lacks
  (availability's `available` is then derived from seats vs guests).
- `options`: `date_format`/`time_format` (strftime), `price_unit` (`major` or `minor`), `auth_header` (for api_key).
- `errors`: JSONPaths for `code` and `message` in error bodies; `detect` = a path that exists only on failure, for APIs
  that return errors inside HTTP 200 (JSON-RPC, like C).
Compare `seed_registry.py` (A, B) and `restaurant_c/mapping.json` (C): three very different APIs, one engine.

## LangChain / MCP concepts, and where to read them
- MCP server and tool descriptions (docstrings are what the LLM reads): `aggregator/mcp_server.py`
- Loading MCP tools into LangChain (`MultiServerMCPClient`), ChatOllama, `create_react_agent`, checkpointer memory,
  system prompt rules: `aggregator/agent.py`

## Tests (no Ollama needed)
With A, B (and C for phase 5) running and `AGG_DATABASE_URL=sqlite:///agg.db` if you want to skip MySQL for the aggregator:
    cd aggregator && for t in test_phase2 test_phase3 test_phase4 test_phase5 test_pages test_phase6; do python $t.py; done   # use a fresh aggregator DB per run
`test_phase6.py` also covers cancellation on A, B and C, validation, failure handling, the claim guard and persistent memory.
These prove the plumbing. Whether your local model calls the right tools and asks for confirmation can only be judged by
chatting with it. If it misbehaves, try `OLLAMA_MODEL=llama3.1:8b` and tweak `SYSTEM_PROMPT` in `agent.py`.

## Notes / troubleshooting
- `mcp` is pinned `>=1.2,<2` (mcp 2.x renamed FastMCP). To explore tools interactively: `npx @modelcontextprotocol/inspector python aggregator/mcp_server.py`
  (add `AGG_DATABASE_URL` under Environment Variables in its UI if you don't use the default MySQL URL).
- Conversation memory is saved in `aggregator/chat_memory.sqlite` (`CHAT_MEMORY=memory` to turn that off) and trimmed to the last `MAX_HISTORY_MESSAGES` messages when sent to the model. Delete the file to wipe all chats.
- The admin UI has no login. Keep it local. Auth values are stored in plain text in the registry (fine for learning).
- "I can't reach the language model": start `ollama serve` and check `ollama list` shows your model.
- The admin page loads HTMX from a CDN, so it needs internet access in the browser.

## Upgrading an existing install to the cancellation update
1. Stop everything, copy the new files over (keep your database files).
2. `pip install -r aggregator/requirements.txt` (adds `langgraph-checkpoint-sqlite`, `aiosqlite`).
3. Re-register A and B so their mappings get the new `cancel` operation: `cd aggregator && python seed_registry.py`
   (this resets the A and B rows to the shipped mappings; other restaurants are untouched).
4. Sushi Zen (C) or any restaurant you added: Admin -> Edit -> paste the new `restaurant_c/mapping.json` (it now contains `cancel`).
5. Restart. Restaurant C's SQLite file is upgraded in place (adds `bookings.status`); A and B need no schema change.
