"""VoiFlow — Real-Time Voice AI & IVR Engine (Phase 2)

WebSocket protocol:
  Frontend → Backend:
    binary frames     → raw PCM Int16 audio (16kHz, mono)
    {"type": "start"} → call started
    {"type": "end"}   → call ended
    {"type": "dtmf", "key": "1"} → dialpad press (cancels active speech)
    {"type": "mute", "muted": true} → mute toggle
    {"type": "interrupt"} → barge-in cancel active LLM/TTS turn
    {"type": "config", "barge_in": true} → toggle mid-speech barge-in

  Backend → Frontend:
    {"type": "state", "state": "listening|thinking|speaking"}
    {"type": "transcript", "role": "user|ai", "text": "...", "final": bool}
    {"type": "tool_call", "name": "...", "args": {...}, "result": {...}}
    {"type": "audio", "data": "<base64 mp3>"}
    {"type": "tts_fallback", "text": "..."}
    {"type": "interrupted"}
    {"type": "stats", "latency": "...", "stt": "...", "tokens": N}
    {"type": "ivr", "level": N, "label": "..."}
    {"type": "error", "message": "..."}
"""

import asyncio
import json
import logging

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from config import DEFAULT_CALLER_PHONE, GROQ_LLM_MODEL, GROQ_STT_MODEL, TTS_VOICE
from ivr.state_machine import IVRStateMachine
from services.llm import stream_response
from services.stt import transcribe
from services.telco_store import TelcoStore
from services.tts import synthesize
from services.vad import VADStream

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
log = logging.getLogger("voiflow")

app = FastAPI(title="VoiFlow", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

store = TelcoStore()


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "version": "0.2.0",
        "stt_model": GROQ_STT_MODEL,
        "llm_model": GROQ_LLM_MODEL,
        "tts_voice": TTS_VOICE,
        "adaptive_vad": True,
        "barge_in": True,
    }


@app.get("/api/account/{phone}")
async def get_account(phone: str):
    return {"account": store.get_account(phone)}


@app.get("/api/tickets")
async def get_tickets(phone: str | None = None):
    return {"tickets": store.list_tickets(phone=phone)}


async def send_json(ws: WebSocket, msg: dict):
    """Send a JSON message, swallowing errors on closed sockets."""
    try:
        await ws.send_json(msg)
    except Exception:
        pass


async def send_tts(ws: WebSocket, text: str):
    """Synthesize text via edge-tts, or fall back to browser Web Speech API."""
    try:
        audio_b64 = await synthesize(text)
        if audio_b64:
            await send_json(ws, {"type": "audio", "data": audio_b64})
            return
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.error(f"TTS error: {e}")

    await send_json(ws, {"type": "tts_fallback", "text": text})


async def run_voice_turn(
    ws: WebSocket,
    audio: np.ndarray,
    conversation: list[dict],
    ivr: IVRStateMachine,
):
    """Run STT -> streaming LLM (+ tool calls) -> TTS for one caller turn."""
    await send_json(ws, {"type": "state", "state": "thinking"})

    try:
        user_text, stt_ms = await transcribe(audio)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.error(f"STT error: {e}")
        await send_json(ws, {"type": "error", "message": f"STT failed: {e}"})
        await send_json(ws, {"type": "state", "state": "listening"})
        return

    if not user_text or not any(c.isalnum() for c in user_text):
        await send_json(ws, {"type": "state", "state": "listening"})
        return

    log.info(f"user said: {user_text} ({stt_ms:.0f}ms)")
    await send_json(ws, {
        "type": "transcript", "role": "user",
        "text": user_text, "final": True,
    })
    await send_json(ws, {"type": "stats", "stt": f"{stt_ms:.0f}ms"})

    await send_json(ws, {"type": "state", "state": "speaking"})
    full_response = ""
    history_snapshot = list(conversation)
    conversation.append({"role": "user", "content": user_text})

    try:
        async for chunk in stream_response(
            user_text, history_snapshot, ivr.context, store=store
        ):
            if chunk["type"] == "tool_call":
                await send_json(ws, {
                    "type": "tool_call",
                    "name": chunk["name"],
                    "args": chunk["args"],
                    "result": chunk["result"],
                })
            elif chunk["type"] == "sentence":
                sentence = chunk["text"]
                full_response += (" " if full_response else "") + sentence

                await send_json(ws, {
                    "type": "transcript", "role": "ai",
                    "text": full_response, "final": False,
                })
                await send_tts(ws, sentence)

            elif chunk["type"] == "done":
                await send_json(ws, {
                    "type": "stats",
                    "latency": f"{chunk['latency_ms']:.0f}ms",
                    "tokens": chunk["total_tokens"],
                })

        if full_response:
            await send_json(ws, {
                "type": "transcript", "role": "ai",
                "text": full_response, "final": True,
            })
            conversation.append({"role": "assistant", "content": full_response})
    except asyncio.CancelledError:
        log.info("voice turn interrupted (barge-in)")
        if full_response:
            conversation.append({"role": "assistant", "content": f"{full_response} [interrupted]"})
        raise
    except Exception as e:
        log.error(f"LLM streaming error: {e}")
        await send_json(ws, {"type": "error", "message": f"LLM error: {e}"})

    await send_json(ws, {"type": "state", "state": "listening"})


@app.websocket("/ws/call")
async def call_handler(ws: WebSocket):
    await ws.accept()
    log.info(f"call connected (caller={DEFAULT_CALLER_PHONE})")

    vad = VADStream()
    ivr = IVRStateMachine(store=store)
    conversation: list[dict] = []
    is_muted = False
    call_active = False
    barge_in_enabled = False
    current_turn_task: asyncio.Task | None = None

    async def cancel_active_turn(notify: bool = True):
        nonlocal current_turn_task
        if current_turn_task and not current_turn_task.done():
            current_turn_task.cancel()
            try:
                await current_turn_task
            except asyncio.CancelledError:
                pass
            current_turn_task = None
            if notify:
                await send_json(ws, {"type": "interrupted"})
                await send_json(ws, {"type": "state", "state": "listening"})

    try:
        while True:
            raw = await ws.receive()

            # ── binary frame: PCM audio ──
            if "bytes" in raw and raw["bytes"] is not None:
                if is_muted or not call_active:
                    continue

                pcm_bytes = raw["bytes"]

                # Concurrent barge-in: cancel active AI speech if caller speaks in barge-in mode
                if current_turn_task and not current_turn_task.done():
                    if barge_in_enabled and vad.is_speech_frame(pcm_bytes):
                        await cancel_active_turn(notify=True)
                    else:
                        continue

                speech_ended, audio = vad.feed(pcm_bytes)
                if not speech_ended or audio is None:
                    continue

                log.info("speech ended, launching turn task...")
                current_turn_task = asyncio.create_task(
                    run_voice_turn(ws, audio, conversation, ivr)
                )

            # ── text frame: JSON control messages ──
            elif "text" in raw and raw["text"] is not None:
                try:
                    msg = json.loads(raw["text"])
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type")

                if msg_type == "start":
                    await cancel_active_turn(notify=False)
                    call_active = True
                    vad.reset()
                    ivr.reset()
                    conversation.clear()
                    log.info("call started")

                    greeting = ivr.context.split(". ", 1)[-1] if ". " in ivr.context else ivr.context
                    await send_json(ws, {"type": "ivr", "level": ivr.level, "label": ivr.label})
                    await send_json(ws, {"type": "state", "state": "speaking"})
                    await send_json(ws, {
                        "type": "transcript", "role": "ai",
                        "text": greeting, "final": True,
                    })
                    await send_tts(ws, greeting)
                    conversation.append({"role": "assistant", "content": greeting})
                    await send_json(ws, {"type": "state", "state": "listening"})

                elif msg_type == "interrupt":
                    await cancel_active_turn(notify=True)
                    vad.reset()

                elif msg_type == "config":
                    if "barge_in" in msg:
                        barge_in_enabled = bool(msg["barge_in"])
                        log.info(f"barge_in_enabled: {barge_in_enabled}")

                elif msg_type == "end":
                    call_active = False
                    await cancel_active_turn(notify=False)
                    vad.reset()
                    log.info("call ended by client")
                    break

                elif msg_type == "dtmf":
                    key = msg.get("key", "")
                    log.info(f"DTMF: {key}")
                    await cancel_active_turn(notify=False)
                    result = ivr.handle_dtmf(key)

                    await send_json(ws, {
                        "type": "ivr", "level": result["level"],
                        "label": result["label"],
                    })

                    if result.get("changed"):
                        vad.reset()
                        prompt = result["prompt"]
                        await send_json(ws, {"type": "state", "state": "speaking"})
                        await send_json(ws, {
                            "type": "transcript", "role": "ai",
                            "text": prompt, "final": True,
                        })
                        await send_tts(ws, prompt)
                        conversation.append({"role": "assistant", "content": prompt})
                        await send_json(ws, {"type": "state", "state": "listening"})

                elif msg_type == "mute":
                    is_muted = bool(msg.get("muted", False))
                    if is_muted:
                        vad.reset()
                    log.info(f"mute: {is_muted}")

    except WebSocketDisconnect:
        log.info("call disconnected")
    except Exception as e:
        log.error(f"call error: {e}")
    finally:
        await cancel_active_turn(notify=False)
        log.info("call session cleaned up")
