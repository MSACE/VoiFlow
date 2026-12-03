"""VoiFlow — Real-Time Voice AI & IVR Engine

WebSocket protocol:
  Frontend → Backend:
    binary frames     → raw PCM Int16 audio (16kHz, mono)
    {"type": "start"}  → call started
    {"type": "end"}    → call ended
    {"type": "dtmf", "key": "1"} → dialpad press
    {"type": "mute", "muted": true} → mute toggle

  Backend → Frontend:
    {"type": "state", "state": "listening|thinking|speaking"}
    {"type": "transcript", "role": "user|ai", "text": "...", "final": bool}
    {"type": "audio", "data": "<base64 mp3>"}
    {"type": "stats", "latency": "...", "stt": "...", "tokens": N}
    {"type": "ivr", "level": N, "label": "..."}
    {"type": "error", "message": "..."}
"""

import json
import logging
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from config import GROQ_LLM_MODEL, GROQ_STT_MODEL, TTS_VOICE
from services.vad import VADStream
from services.stt import transcribe
from services.llm import stream_response
from services.tts import synthesize
from ivr.state_machine import IVRStateMachine

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
log = logging.getLogger("voiflow")

app = FastAPI(title="VoiFlow", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "stt_model": GROQ_STT_MODEL,
        "llm_model": GROQ_LLM_MODEL,
        "tts_voice": TTS_VOICE,
    }


async def send_tts(ws: WebSocket, text: str):
    """Synthesize text via edge-tts, or fall back to browser Web Speech API."""
    try:
        audio_b64 = await synthesize(text)
        if audio_b64:
            await send_json(ws, {"type": "audio", "data": audio_b64})
            return
    except Exception as e:
        log.error(f"TTS error: {e}")

    await send_json(ws, {"type": "tts_fallback", "text": text})


async def send_json(ws: WebSocket, msg: dict):
    """Send a JSON message, swallowing errors on closed sockets."""
    try:
        await ws.send_json(msg)
    except Exception:
        pass


@app.websocket("/ws/call")
async def call_handler(ws: WebSocket):
    await ws.accept()
    log.info("call connected")

    vad = VADStream()
    ivr = IVRStateMachine()
    conversation: list[dict] = []  # {"role": "user"|"assistant", "content": "..."}
    is_muted = False
    call_active = False

    try:
        while True:
            raw = await ws.receive()

            # ── binary frame: PCM audio ──
            if "bytes" in raw and raw["bytes"] is not None:
                if is_muted or not call_active:
                    continue

                pcm_bytes = raw["bytes"]
                speech_ended, audio = vad.feed(pcm_bytes)

                if not speech_ended:
                    continue

                # ── speech ended: run pipeline ──
                log.info("speech ended, processing...")

                # 1. STT
                await send_json(ws, {"type": "state", "state": "thinking"})

                try:
                    user_text, stt_ms = await transcribe(audio)
                except Exception as e:
                    log.error(f"STT error: {e}")
                    await send_json(ws, {"type": "error", "message": f"STT failed: {e}"})
                    await send_json(ws, {"type": "state", "state": "listening"})
                    continue

                if not user_text or not any(c.isalnum() for c in user_text):
                    await send_json(ws, {"type": "state", "state": "listening"})
                    continue

                log.info(f"user said: {user_text} ({stt_ms:.0f}ms)")
                await send_json(ws, {
                    "type": "transcript", "role": "user",
                    "text": user_text, "final": True,
                })
                await send_json(ws, {"type": "stats", "stt": f"{stt_ms:.0f}ms"})

                # 2. LLM → stream sentences → TTS each sentence
                await send_json(ws, {"type": "state", "state": "speaking"})
                full_response = ""
                total_tokens = 0
                history_snapshot = list(conversation)
                conversation.append({"role": "user", "content": user_text})

                try:
                    async for chunk in stream_response(user_text, history_snapshot, ivr.context):
                        if chunk["type"] == "sentence":
                            sentence = chunk["text"]
                            full_response += (" " if full_response else "") + sentence
                            total_tokens = chunk["tokens"]

                            # send partial transcript
                            await send_json(ws, {
                                "type": "transcript", "role": "ai",
                                "text": full_response, "final": False,
                            })

                            # TTS this sentence and send audio
                            await send_tts(ws, sentence)

                        elif chunk["type"] == "done":
                            total_tokens = chunk["total_tokens"]
                            latency_ms = chunk["latency_ms"]
                            await send_json(ws, {
                                "type": "stats",
                                "latency": f"{latency_ms:.0f}ms",
                                "tokens": total_tokens,
                            })

                    # send final transcript
                    if full_response:
                        await send_json(ws, {
                            "type": "transcript", "role": "ai",
                            "text": full_response, "final": True,
                        })
                        conversation.append({"role": "assistant", "content": full_response})
                except Exception as e:
                    log.error(f"LLM streaming error: {e}")
                    await send_json(ws, {"type": "error", "message": f"LLM error: {e}"})

                await send_json(ws, {"type": "state", "state": "listening"})

            # ── text frame: JSON control messages ──
            elif "text" in raw and raw["text"] is not None:
                try:
                    msg = json.loads(raw["text"])
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type")

                if msg_type == "start":
                    call_active = True
                    vad.reset()
                    ivr.reset()
                    conversation.clear()
                    log.info("call started")

                    # send IVR greeting
                    greeting = ivr.context.split(". ", 1)[-1] if ". " in ivr.context else ivr.context
                    await send_json(ws, {"type": "ivr", "level": ivr.level, "label": ivr.label})
                    await send_json(ws, {"type": "state", "state": "speaking"})
                    await send_json(ws, {
                        "type": "transcript", "role": "ai",
                        "text": greeting, "final": True,
                    })

                    # TTS the greeting
                    await send_tts(ws, greeting)

                    conversation.append({"role": "assistant", "content": greeting})
                    await send_json(ws, {"type": "state", "state": "listening"})

                elif msg_type == "end":
                    call_active = False
                    vad.reset()
                    log.info("call ended by client")
                    break

                elif msg_type == "dtmf":
                    key = msg.get("key", "")
                    log.info(f"DTMF: {key}")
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
                    is_muted = msg.get("muted", False)
                    if is_muted:
                        vad.reset()
                    log.info(f"mute: {is_muted}")

    except WebSocketDisconnect:
        log.info("call disconnected")
    except Exception as e:
        log.error(f"call error: {e}")
    finally:
        log.info("call session cleaned up")
