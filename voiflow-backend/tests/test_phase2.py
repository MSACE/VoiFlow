"""Phase 2 automated test suite for VoiFlow (runs offline with mocked Groq/TTS)."""

import asyncio
import json
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ivr.state_machine import IVRStateMachine
from services.llm import pop_complete_sentences
from services.telco_store import TelcoStore, execute_telco_tool
from services.vad import VADStream


def test_adaptive_vad_calibration_and_preroll():
    vad = VADStream(base_threshold=500, silence_duration_ms=50, adaptive=True)
    ambient = (np.ones(4096, dtype=np.int16) * 400).tobytes()
    for _ in range(5):
        ended, audio = vad.feed(ambient)
        assert not ended
        assert audio is None

    # Noise floor should adapt upwards from ambient frames
    assert vad.noise_floor is not None
    assert vad.current_threshold >= 500

    # Loud frame triggers speech and captures pre-roll
    speech = (np.ones(4096, dtype=np.int16) * 5000).tobytes()
    ended, _ = vad.feed(speech)
    assert not ended
    assert vad.has_speech
    assert vad.is_speech_frame(speech)

    # Silence longer than silence_duration_ms flushes accumulated audio including pre-roll
    quiet = np.zeros(4096, dtype=np.int16).tobytes()
    vad.feed(quiet)
    time.sleep(0.07)
    ended, audio = vad.feed(quiet)
    assert ended
    assert audio is not None
    assert len(audio) >= 4096 * 3


def test_telco_store_persistence_and_tools(tmp_path):
    db_file = tmp_path / "test_voiflow.db"
    store = TelcoStore(db_path=str(db_file))

    acc = store.get_account("9876543210")
    assert acc["holder_name"] == "Mayur Saini"
    assert acc["balance_inr"] == 245.50

    recharge = execute_telco_tool(store, "apply_recharge", {"plan_code": "199"})
    assert recharge["ok"] is True
    assert recharge["new_balance_inr"] == 444.50

    bad_recharge = execute_telco_tool(store, "apply_recharge", {"plan_code": "999"})
    assert bad_recharge["ok"] is False

    ticket = execute_telco_tool(
        store, "create_support_ticket", {"category": "network", "summary": "Low 5G speed"}
    )
    assert ticket["ok"] is True
    assert ticket["ticket_id"].startswith("VF-")
    assert len(store.list_tickets()) == 1


def test_ivr_dynamic_prompts_and_navigation(tmp_path):
    store = TelcoStore(db_path=str(tmp_path / "ivr.db"))
    store.apply_recharge("499")
    ivr = IVRStateMachine(store=store)

    r1 = ivr.handle_dtmf("1")
    assert r1["changed"] and r1["level"] == 1

    r4 = ivr.handle_dtmf("1")
    assert r4["changed"] and r4["level"] == 4
    assert "744.50 rupees" in r4["prompt"]
    assert "2.0 GB" in r4["prompt"]

    r_back = ivr.handle_dtmf("*")
    assert r_back["changed"] and r_back["level"] == 1

    r_home = ivr.handle_dtmf("0")
    assert r_home["changed"] and r_home["level"] == 0


def test_decimal_safe_sentence_splitter():
    buf = "Your balance is Rs. 245.50 with 2.1 GB left. Would you like a recharge? Yes"
    sentences, rem = pop_complete_sentences(buf)
    assert sentences == [
        "Your balance is Rs. 245.50 with 2.1 GB left.",
        "Would you like a recharge?",
    ]
    assert rem == "Yes"


def test_rest_and_websocket_barge_in(tmp_path, monkeypatch):
    import main

    test_store = TelcoStore(db_path=str(tmp_path / "ws.db"))
    monkeypatch.setattr(main, "store", test_store)

    async def slow_stream(*args, **kwargs):
        yield {"type": "sentence", "text": "Checking your request.", "tokens": 5, "first": True}
        await asyncio.sleep(0.5)
        yield {"type": "sentence", "text": "Done.", "tokens": 6, "first": False}
        yield {"type": "done", "total_tokens": 6, "latency_ms": 500.0}

    with (
        patch.object(main, "synthesize", new=AsyncMock(return_value="QUJD")),
        patch.object(main, "transcribe", new=AsyncMock(return_value=("Check my balance", 120.0))),
        patch.object(main, "stream_response", side_effect=slow_stream),
    ):
        client = TestClient(main.app)
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["version"] == "0.2.0"

        acc_resp = client.get("/api/account/9876543210")
        assert acc_resp.status_code == 200
        assert acc_resp.json()["account"]["balance_inr"] == 245.50

        with client.websocket_connect("/ws/call") as ws:
            ws.send_text(json.dumps({"type": "start"}))
            seen_types = []
            while True:
                msg = json.loads(ws.receive_text())
                seen_types.append(msg["type"])
                if msg["type"] == "state" and msg["state"] == "listening":
                    break
            assert "ivr" in seen_types and "audio" in seen_types

            ws.send_text(json.dumps({"type": "dtmf", "key": "1"}))
            while True:
                msg = json.loads(ws.receive_text())
                if msg["type"] == "state" and msg["state"] == "listening":
                    break

            # Enable barge-in and send interrupt cleanly
            ws.send_text(json.dumps({"type": "config", "barge_in": True}))
            ws.send_text(json.dumps({"type": "interrupt"}))
            ws.send_text(json.dumps({"type": "end"}))
