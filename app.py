"""Streamlit UI for the Excel MCP assistant.

Run:  streamlit run app.py --server.address localhost
"""
import asyncio
import json
import os
import sys

import pandas as pd
import streamlit as st
from groq import Groq
from mcp import Client
from mcp.client.stdio import stdio_client
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from client import MODEL, SERVER, SYSTEM
from excel_server import FILE, init_file

MAX_ROUNDS = 8  # same limit as client.py

st.set_page_config(page_title="Excel Assistant", page_icon="📊", layout="wide")
# Let every paragraph pick its own direction (Arabic RTL, English LTR).
st.markdown(
    """<style>
    [data-testid="stMarkdownContainer"] :is(p, li, h1, h2, h3),
    [data-testid="stChatInput"] textarea {unicode-bidi: plaintext; text-align: start;}
    </style>""",
    unsafe_allow_html=True,
)


# ---------- MCP ----------
def run_async(coro):
    # Streamlit switches Windows to an event loop that cannot start subprocesses,
    # so ask for the right one explicitly.
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@st.cache_data(show_spinner="بتوصل بسيرفر MCP...")
def get_tools() -> list[dict]:
    async def go():
        async with Client(stdio_client(SERVER)) as mcp_client:
            return (await mcp_client.list_tools()).tools

    return [{"type": "function", "function": {
        "name": t.name, "description": t.description, "parameters": t.input_schema,
    }} for t in run_async(go())]


def call_tool(name: str, args: dict) -> tuple[str, bool]:
    """Run one MCP tool. Returns (text, succeeded)."""
    async def go():
        async with Client(stdio_client(SERVER)) as mcp_client:
            return await mcp_client.call_tool(name, args)

    try:
        result = run_async(go())
        text = "\n".join(c.text for c in result.content if c.type == "text")
        return text, not result.is_error
    except Exception as e:
        return f"Tool error: {e}", False


# ---------- Conversation state ----------
def reset_chat() -> None:
    st.session_state.messages = [{"role": "system", "content": SYSTEM}]
    st.session_state.pending = []      # tool calls waiting for the user's approval
    st.session_state.need_llm = False  # True when it is the model's turn
    st.session_state.rounds = 0


if "messages" not in st.session_state:
    reset_chat()
S = st.session_state


def parse_args(call: dict) -> dict | None:
    try:
        args = json.loads(call["function"]["arguments"] or "{}")
        return args if isinstance(args, dict) else None
    except json.JSONDecodeError:
        return None


def ask_model(api_key: str) -> None:
    if S.rounds >= MAX_ROUNDS:
        S.messages.append({"role": "assistant", "content": "وقفت: عدد خطوات التنفيذ زاد عن الحد."})
        S.need_llm = False
        return
    reply = Groq(api_key=api_key).chat.completions.create(
        model=MODEL, messages=S.messages, tools=get_tools())
    msg = reply.choices[0].message
    entry = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        entry["tool_calls"] = [c.model_dump() for c in msg.tool_calls]
        S.pending = list(entry["tool_calls"])
        S.rounds += 1
    S.messages.append(entry)
    S.need_llm = False


def finish_call(approved: bool) -> None:
    """Approve/refuse the first pending call, then hand over to the model if it was the last."""
    call = S.pending[0]
    args = parse_args(call)
    if not approved:
        text = "Tool error: User refused to run the code"
    elif args is None:
        text = "Tool error: invalid JSON arguments"
    else:
        text, _ = call_tool(call["function"]["name"], args)
    S.messages.append({"role": "tool", "tool_call_id": call["id"], "content": text})
    S.pending.pop(0)
    S.need_llm = not S.pending


def show_code(call: dict) -> None:
    args = parse_args(call)
    code = (args or {}).get("code") or call["function"]["arguments"]
    st.code(code, language="python")


# ---------- Sidebar ----------
with st.sidebar:
    st.header("⚙️ الإعدادات")
    api_key = st.text_input("Groq API Key", type="password",
                            help="لو GROQ_API_KEY متسجل على جهازك سيبيه فاضي.") or os.getenv("GROQ_API_KEY", "")
    st.caption(f"Model: `{MODEL}`")
    st.button("🗑️ محادثة جديدة", on_click=reset_chat, width="stretch")

st.title("📊 Excel Assistant")
chat_col, sheet_col = st.columns([3, 2], gap="large")

# Must stay outside the columns so it is pinned to the bottom of the page.
question = st.chat_input("اسألي عن الملف أو اطلبي تعديل...",
                         disabled=not api_key or bool(S.pending) or S.need_llm)
if question:
    S.messages.append({"role": "user", "content": question})
    S.need_llm, S.rounds = True, 0

# ---------- Chat ----------
with chat_col:
    if not api_key:
        st.info("اكتبي الـ Groq API Key في القائمة الجانبية عشان تبدئي.")

    results = {m["tool_call_id"]: m["content"] for m in S.messages if m["role"] == "tool"}
    for m in S.messages:
        if m["role"] not in ("user", "assistant"):
            continue
        done = [c for c in m.get("tool_calls", []) if c["id"] in results]
        if not m["content"] and not done:
            continue
        with st.chat_message(m["role"]):
            if m["content"]:
                st.markdown(m["content"])
            for call in done:
                with st.expander(f"🔧 {call['function']['name']}"):
                    show_code(call)
                    st.text(results[call["id"]])

    if S.pending:
        with st.chat_message("assistant"):
            st.warning("المساعد عايز يشغل الكود ده على الملف. راجعيه الأول:")
            show_code(S.pending[0])
            yes, no = st.columns(2)
            if yes.button("✅ تشغيل", type="primary", width="stretch"):
                with st.spinner("بيتنفذ..."):
                    finish_call(approved=True)
                st.rerun()
            if no.button("❌ رفض", width="stretch"):
                finish_call(approved=False)
                st.rerun()

    elif S.need_llm and api_key:
        try:
            with st.spinner("بيفكر..."):
                ask_model(api_key)
        except Exception as e:
            st.error(f"حصل خطأ: {e}")
            st.button("🔄 حاولي تاني")  # a click reruns the script, which retries
        else:
            st.rerun()

# ---------- Workbook preview ----------
with sheet_col:
    init_file()
    st.subheader(FILE.name)
    try:
        wb = load_workbook(FILE)
        for tab, ws in zip(st.tabs([w.title for w in wb.worksheets]), wb.worksheets):
            rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(
                min_row=1, min_col=1, values_only=True)]
            df = pd.DataFrame(rows, index=range(1, len(rows) + 1))
            df.columns = [get_column_letter(i + 1) for i in range(df.shape[1])]
            tab.dataframe(df, width="stretch")
        st.download_button("⬇️ تحميل الملف", FILE.read_bytes(), file_name=FILE.name,
                           width="stretch")
    except Exception as e:
        st.error(f"مش قادر أفتح الملف: {e}")
