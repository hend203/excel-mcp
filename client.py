"""MCP Client + LLM (Groq): question -> model -> tool -> model -> final answer."""
import asyncio
import json
import os
import sys
from pathlib import Path

from groq import AsyncGroq
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
SERVER = StdioServerParameters(
    command=sys.executable,
    args=[str(Path(__file__).with_name("excel_server.py"))],
)
SYSTEM = ("You are an assistant that works on an Excel file using the tools. "
          "Read the sheet first if you do not know its columns or row numbers. "
          "Never invent data. Answer in the user's language.")


async def ask(llm, mcp_client, tools, messages) -> str:
    for _ in range(8):  # limit tool-call rounds
        reply = await llm.chat.completions.create(
            model=MODEL, messages=messages, tools=tools)
        msg = reply.choices[0].message
        if not msg.tool_calls:  # final answer
            messages.append({"role": "assistant", "content": msg.content})
            return msg.content

        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [c.model_dump() for c in msg.tool_calls],
        })
        for call in msg.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
                print(f"  [tool] {call.function.name} {args}")
                print(args.get("code", ""))
                if input("Run? (y/n) ").strip().lower() != "y":
                    raise RuntimeError("User refused to run the code")
                result = await mcp_client.call_tool(call.function.name, args)
                text = "\n".join(c.text for c in result.content if c.type == "text")
            except Exception as e:
                text = f"Tool error: {e}"
            messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
    return "Stopped: too many tool calls."


async def main() -> None:
    llm = AsyncGroq()  # reads GROQ_API_KEY
    async with Client(stdio_client(SERVER)) as mcp_client:  # initialize happens here
        listed = await mcp_client.list_tools()
        tools = [{"type": "function", "function": {
            "name": t.name,
            "description": t.description,
            "parameters": t.input_schema,
        }} for t in listed.tools]
        print("Tools:", ", ".join(t.name for t in listed.tools))

        messages = [{"role": "system", "content": SYSTEM}]
        while True:
            question = input("\nYou (exit to quit): ").strip()
            if question.lower() == "exit":
                break
            if question:
                messages.append({"role": "user", "content": question})
                print("Answer:", await ask(llm, mcp_client, tools, messages))


if __name__ == "__main__":
    asyncio.run(main())
