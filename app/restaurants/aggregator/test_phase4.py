"""Phase 4 wiring test WITHOUT Ollama: a scripted fake model drives the real agent graph, the real MCP
tool loading and the real restaurant APIs. It proves tool loading, the ReAct loop, memory and error text.
(Whether a real LLM chooses the right tools is checked by chat_cli.py on a machine with Ollama.)
Needs A and B running + registry seeded.   python test_phase4.py"""
import asyncio
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
import agent as ag
import seed_registry; seed_registry.seed()   # make sure A and B are registered

class ScriptedModel(BaseChatModel):
    script: list = []
    calls: int = 0
    seen_system: list = []
    @property
    def _llm_type(self): return "scripted"
    def bind_tools(self, tools, **kw): return self
    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen_system.append(messages[0].content)
        msg = self.script[self.calls]; self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])

def call(name, args, i): return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{i}"}])

async def main():
    tools = await ag.load_mcp_tools()
    print("tools loaded via MCP:", [t.name for t in tools])
    assert {t.name for t in tools} == {"list_restaurants", "get_menu", "check_availability", "book_table", "cancel_booking", "order_items", "submit_feedback"}

    model = ScriptedModel(script=[
        call("list_restaurants", {}, 1), call("get_menu", {"restaurant_id": 2}, 2),
        AIMessage(content="Bella Trattoria has a Hummus Platter. Want a table?"),   # turn 1 final
        call("get_menu", {"restaurant_id": 99}, 3),
        AIMessage(content="Sorry, that restaurant doesn't exist."),                  # turn 2 final
    ])
    agent = await ag.build_agent(model=model, tools=tools)
    r1 = await ag.chat(agent, "s1", "What can I eat?")
    print("turn 1 reply:", r1)
    state = await agent.aget_state({"configurable": {"thread_id": "s1"}})
    tool_msgs = [m for m in state.values["messages"] if isinstance(m, ToolMessage)]
    print("tool results seen by the model:", len(tool_msgs), "| first:", str(tool_msgs[0].content)[:90].replace("\n", " "))
    assert "Spice Garden" in str(tool_msgs[0].content) and "Hummus" in str(tool_msgs[1].content)
    r2 = await ag.chat(agent, "s1", "And restaurant 99?")
    print("turn 2 reply:", r2)
    state = await agent.aget_state({"configurable": {"thread_id": "s1"}})
    print("messages kept in session s1:", len(state.values["messages"]))
    assert len(state.values["messages"]) >= 9                         # memory carried across turns
    other = await agent.aget_state({"configurable": {"thread_id": "s2"}})
    assert not other.values                                           # other sessions are isolated
    assert "Today's date is" in model.seen_system[0]
    print("system prompt head:", model.seen_system[0][:80].replace("\n", " "))

    # Real ChatOllama but no Ollama server: the user should get a helpful message, not a crash.
    import os; os.environ["OLLAMA_BASE_URL"] = "http://127.0.0.1:9"
    ag.OLLAMA_BASE_URL = "http://127.0.0.1:9"
    real = await ag.build_agent(tools=tools)
    print("\nOllama down ->", await ag.chat(real, "s3", "hi"))
    print("\nPHASE 4 OK")
asyncio.run(main())
