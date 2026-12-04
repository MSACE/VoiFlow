"""LLM streaming service — streams token responses from Groq API,
executes TelcoStore tool calls when invoked, and yields complete sentences
as soon as a decimal-safe sentence boundary is detected."""

import json
import re
import time
from typing import AsyncGenerator, Optional

import httpx
from config import GROQ_API_KEY, GROQ_LLM_MODEL, SYSTEM_PROMPT
from services.telco_store import TELCO_TOOLS, TelcoStore, execute_telco_tool

SENTENCE_SPLIT_RE = re.compile(
    r'^(.+?(?<!\bRs)(?<!\bMr)(?<!\bDr)[.?!।])\s+(.+)$',
    re.DOTALL,
)


def pop_complete_sentences(buffer: str) -> tuple[list[str], str]:
    """Extract complete sentences from buffer while keeping decimal numbers intact."""
    sentences: list[str] = []
    remaining = buffer
    while True:
        match = SENTENCE_SPLIT_RE.match(remaining.lstrip())
        if not match:
            break
        sentence = match.group(1).strip()
        remaining = match.group(2)
        if sentence:
            sentences.append(sentence)
    return sentences, remaining


async def _stream_completion_pass(
    client: httpx.AsyncClient,
    messages: list[dict],
    tools: Optional[list[dict]] = None,
) -> AsyncGenerator[dict, None]:
    """Run one Groq streaming completion pass, yielding text tokens or final tool calls."""
    payload: dict = {
        "model": GROQ_LLM_MODEL,
        "messages": messages,
        "stream": True,
        "max_tokens": 250,
        "temperature": 0.6,
    }
    if "qwen" in GROQ_LLM_MODEL.lower():
        payload["reasoning_effort"] = "none"
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    tool_calls_acc: dict[int, dict] = {}
    usage_tokens: int | None = None

    async with client.stream(
        "POST",
        "https://api.groq.com/openai/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
        },
        json=payload,
    ) as resp:
        resp.raise_for_status()

        async for line in resp.aiter_lines():
            if not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                break

            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue

            usage = chunk.get("usage") or chunk.get("x_groq", {}).get("usage")
            if isinstance(usage, dict) and usage.get("completion_tokens"):
                usage_tokens = int(usage["completion_tokens"])

            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta", {})

            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0))
                entry = tool_calls_acc.setdefault(
                    idx, {"id": tc.get("id", f"call_{idx}"), "type": "function", "function": {"name": "", "arguments": ""}}
                )
                if tc.get("id"):
                    entry["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    entry["function"]["arguments"] += fn["arguments"]

            token = delta.get("content")
            if token:
                yield {"type": "token", "text": token, "usage_tokens": usage_tokens}

    if tool_calls_acc:
        ordered = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
        yield {"type": "tool_calls", "calls": ordered, "usage_tokens": usage_tokens}
    else:
        yield {"type": "pass_end", "usage_tokens": usage_tokens}


async def stream_response(
    user_text: str,
    conversation_history: list[dict],
    ivr_context: str = "",
    store: Optional[TelcoStore] = None,
) -> AsyncGenerator[dict, None]:
    """Stream LLM response, executing telco tools if needed and yielding sentences.

    Yields dicts:
      {"type": "tool_call", "name": str, "args": dict, "result": dict}
      {"type": "sentence", "text": str, "tokens": int, "first": bool}
      {"type": "done", "total_tokens": int, "latency_ms": float}
    """
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if ivr_context:
        messages.append({"role": "system", "content": f"Current IVR context: {ivr_context}"})
    messages.extend(conversation_history[-10:])
    messages.append({"role": "user", "content": user_text})

    start = time.time()
    paused_sec = 0.0
    total_tokens = 0
    sentence_buffer = ""
    first_sentence = True
    in_think_block = False

    tools = TELCO_TOOLS if store is not None else None

    async with httpx.AsyncClient(timeout=30.0) as client:
        for pass_idx in range(2):
            pass_tools = tools if pass_idx == 0 else None
            pending_tool_calls: list[dict] = []

            async for event in _stream_completion_pass(client, messages, tools=pass_tools):
                if event.get("usage_tokens"):
                    total_tokens = event["usage_tokens"]

                if event["type"] == "tool_calls":
                    pending_tool_calls = event["calls"]
                    break

                if event["type"] != "token":
                    continue

                token = event["text"]
                total_tokens += 1

                if "<think>" in token:
                    in_think_block = True
                    token = token.split("<think>", 1)[0]
                elif in_think_block:
                    if "</think>" in token:
                        in_think_block = False
                        token = token.split("</think>", 1)[1]
                    else:
                        continue

                if not token:
                    continue

                sentence_buffer += token
                ready, sentence_buffer = pop_complete_sentences(sentence_buffer)
                for sentence in ready:
                    y_start = time.time()
                    yield {
                        "type": "sentence",
                        "text": sentence,
                        "tokens": total_tokens,
                        "first": first_sentence,
                    }
                    paused_sec += time.time() - y_start
                    first_sentence = False

            if not pending_tool_calls or store is None:
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": pending_tool_calls,
                }
            )
            for tc in pending_tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"]["arguments"] or "{}"
                try:
                    parsed_args = json.loads(raw_args)
                except json.JSONDecodeError:
                    parsed_args = {}

                result = execute_telco_tool(store, fn_name, parsed_args)
                y_start = time.time()
                yield {
                    "type": "tool_call",
                    "name": fn_name,
                    "args": parsed_args,
                    "result": result,
                }
                paused_sec += time.time() - y_start

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": fn_name,
                        "content": json.dumps(result),
                    }
                )

    if sentence_buffer.strip():
        y_start = time.time()
        yield {
            "type": "sentence",
            "text": sentence_buffer.strip(),
            "tokens": total_tokens,
            "first": first_sentence,
        }
        paused_sec += time.time() - y_start

    elapsed_ms = max(0.0, (time.time() - start - paused_sec) * 1000)
    yield {"type": "done", "total_tokens": total_tokens, "latency_ms": elapsed_ms}
