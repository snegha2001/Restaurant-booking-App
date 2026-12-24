"""Try the agent in the terminal (no web UI needed):   python chat_cli.py [session-name]
Needs: Ollama running with the model pulled, restaurants running, `python seed_registry.py` done.
Memory is saved per session name, so running with the same name again continues the conversation."""
import asyncio, sys, uuid
from agent import build_agent, chat, checkpointer, OLLAMA_MODEL

async def main():
    sid = sys.argv[1] if len(sys.argv) > 1 else str(uuid.uuid4())
    async with checkpointer() as saver:
        agent = await build_agent(saver=saver)
        print(f"Restaurant concierge ({OLLAMA_MODEL}), session '{sid}'. Type 'quit' to exit.\n")
        while True:
            msg = input("you> ").strip()
            if msg.lower() in {"quit", "exit"}:
                break
            if msg:
                print("bot>", await chat(agent, sid, msg), "\n")

asyncio.run(main())
