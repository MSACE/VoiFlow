"""LLM streaming service — streams token responses from Groq API
and yields complete sentences as soon as a sentence boundary is detected."""

import json
import re
import time
import httpx
from typing import AsyncGenerator
from config import GROQ_API_KEY, GROQ_LLM_MODEL, SYSTEM_PROMPT

SENTENCE_SPLIT_RE = re.compile(
    r'^(.+?(?<!\bRs)(?<!\bMr)(?<!\bDr)[.?!।])\s+(.+)$',
    re.DOTALL,
)


async def stream_response(
    user_text: str,
    conversation_history: list[dict],
    ivr_context: str = "",
) -> AsyncGenerator[dict, None]:
    """Stream LLM response, yielding sentence chunks as they form.

    Yields dicts:
      {"type": "sentence", "text": "...", "tokens": N}
      {"type": "done", "total_tokens": N, "latency_ms": float}
    """
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    if ivr_context:
        messages.append({"role": "system", "content": f"Current IVR context: {ivr_context}"})

    # add conversation history (last 10 turns)
    messages.extend(conversation_history[-10:])
    messages.append({"role": "user", "content": user_text})

    payload = {
        "model": GROQ_LLM_MODEL,
        "messages": messages,
        "stream": True,
        "max_tokens": 250,
        "temperature": 0.6,
    }
    if "qwen" in GROQ_LLM_MODEL.lower():
        payload["reasoning_effort"] = "none"

    start = time.time()
    paused_sec = 0.0
    total_tokens = 0
    sentence_buffer = ""
    first_sentence = True
    in_think_block = False

    async with httpx.AsyncClient(timeout=30.0) as client:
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
                    total_tokens = usage["completion_tokens"]

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta", {})
                token = delta.get("content", "")
                if not token:
                    continue

                total_tokens += 1

                # Handle <think> ... </think> blocks emitted by reasoning models like Qwen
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

                # Split only when punctuation is followed by whitespace so decimals (e.g. 2.1 GB) stay intact
                while True:
                    match = SENTENCE_SPLIT_RE.match(sentence_buffer.lstrip())
                    if not match:
                        break
                    sentence = match.group(1).strip()
                    sentence_buffer = match.group(2)
                    if sentence:
                        y_start = time.time()
                        yield {
                            "type": "sentence",
                            "text": sentence,
                            "tokens": total_tokens,
                            "first": first_sentence,
                        }
                        paused_sec += time.time() - y_start
                        first_sentence = False

    # flush remaining buffer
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
