import struct
import subprocess
from unittest.mock import MagicMock

import numpy as np
import pytest

from core.config import MODELS_DIR
from core.voice.session import (
    InvalidVoiceTransitionError,
    VoiceSessionController,
    VoiceState,
)
from core.voice.vad import VADConfig, VADEvent, VoiceActivityDetector, compute_rms_int16
from core.voice.wake_word import (
    DisabledWakeWordEngine,
    PorcupineWakeWordEngine,
    VoskWakeWordEngine,
)
from agents.listener_agent import ListenerAgent
from agents.tts_agent import TTSAgent
from hardware_io.stt import STTEngine


def _pcm_frame(amplitude: int, samples: int = 320) -> bytes:
    return struct.pack(f"<{samples}h", *([amplitude] * samples))


# --- VAD Tests ---

def test_compute_rms_handles_empty_and_odd_bytes():
    assert compute_rms_int16(b"") == 0.0
    assert compute_rms_int16(b"\x01") == 0.0
    assert compute_rms_int16(_pcm_frame(1000)) == pytest.approx(1000.0)


def test_vad_speech_start_continue_end_and_max_duration():
    vad = VoiceActivityDetector(
        VADConfig(
            sample_rate=16000,
            energy_threshold=500.0,
            silence_duration_s=0.04,
            min_speech_frames=2,
            max_duration_s=0.15,
        )
    )
    silence = _pcm_frame(50)
    speech = _pcm_frame(2000)

    # Initial silence
    assert vad.process_frame(silence, frame_duration_s=0.02) == VADEvent.SILENCE

    # Two consecutive loud frames trigger SPEECH_START
    assert vad.process_frame(speech, frame_duration_s=0.02) == VADEvent.SILENCE
    assert vad.process_frame(speech, frame_duration_s=0.02) == VADEvent.SPEECH_START
    assert vad.process_frame(speech, frame_duration_s=0.02) == VADEvent.SPEECH_CONTINUE

    # Brief pause stays in speech; longer pause ends speech
    assert vad.process_frame(silence, frame_duration_s=0.02) == VADEvent.SPEECH_CONTINUE
    assert vad.process_frame(silence, frame_duration_s=0.02) == VADEvent.SPEECH_END

    # Max duration cap (0.04 start + 0.12 = 0.16 >= 0.15)
    assert vad.process_frame(speech, frame_duration_s=0.02) == VADEvent.SILENCE
    assert vad.process_frame(speech, frame_duration_s=0.02) == VADEvent.SPEECH_START
    assert vad.process_frame(speech, frame_duration_s=0.12) == VADEvent.MAX_DURATION


# --- Wake-Word Engine Tests ---

def test_disabled_wake_word_engine():
    engine = DisabledWakeWordEngine()
    status = engine.status()
    assert status.available is False
    assert status.local_only is True
    assert engine.process_frame(_pcm_frame(5000)) is False


def test_porcupine_reports_unavailable_without_key_or_model(monkeypatch):
    monkeypatch.delenv("PICOVOICE_ACCESS_KEY", raising=False)
    monkeypatch.delenv("MAX_WAKE_WORD_PPN_PATH", raising=False)
    engine = PorcupineWakeWordEngine()
    status = engine.status()
    assert status.available is False
    assert status.local_only is True
    assert engine.process_frame(_pcm_frame(3000)) is False


def test_vosk_wake_word_local_model_and_phrase_matching():
    engine = VoskWakeWordEngine(phrase="hey max")
    status = engine.status()
    assert status.local_only is True
    if not status.available:
        pytest.skip(f"Vosk unavailable in environment: {status.reason}")

    try:
        # Silence must never trigger wake word
        assert engine.process_frame(_pcm_frame(0, samples=1600)) is False
        # Exact phrase matching vs similar/unrelated phrases
        assert engine._matches_phrase("hey max") is True
        assert engine._matches_phrase("hey max open safari") is True
        assert engine._matches_phrase("hey alex") is False
        assert engine._matches_phrase("maximum volume") is False
    finally:
        engine.close()


# --- Voice Session Controller State Machine & Phase 3 Integration Tests ---

def test_voice_session_valid_flow_and_phase3_integration():
    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus, session_id="voice_sess_1")

    assert ctrl.state == VoiceState.IDLE
    assert ctrl.start_wake_listening() == VoiceState.WAKE_LISTENING
    assert ctrl.on_wake_detected() == VoiceState.ACTIVATED
    assert ctrl.start_recording() == VoiceState.RECORDING
    assert ctrl.transition(VoiceState.TRANSCRIBING) == VoiceState.TRANSCRIBING

    # Submits into the authoritative Phase 3 TEXT_INPUT pipeline with preserved session_id
    assert ctrl.submit_transcript("What is the capital of France?", request_id="vr_1") is True
    assert ctrl.state == VoiceState.THINKING

    text_inputs = [c[0][1] for c in mock_bus.emit.call_args_list if c[0][0] == "TEXT_INPUT"]
    assert len(text_inputs) == 1
    assert text_inputs[0]["session_id"] == "voice_sess_1"
    assert text_inputs[0]["source"] == "voice"

    # Barge-in interruption while speaking
    assert ctrl.transition(VoiceState.SPEAKING) == VoiceState.SPEAKING
    assert ctrl.interrupt(reason="user_spoke") == VoiceState.INTERRUPTED
    emitted_names = [c[0][0] for c in mock_bus.emit.call_args_list]
    assert "STOP_OUTPUT" in emitted_names
    assert "STOP_LISTENER" in emitted_names

    # Clean stop back to IDLE
    assert ctrl.stop() == VoiceState.IDLE


def test_voice_session_rejects_invalid_transitions_and_respects_mute():
    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus)

    with pytest.raises(InvalidVoiceTransitionError):
        ctrl.transition(VoiceState.SPEAKING)

    # Empty transcript returns to IDLE without calling TEXT_INPUT
    ctrl.start_recording()
    ctrl.transition(VoiceState.TRANSCRIBING)
    assert ctrl.submit_transcript("   ") is False
    assert ctrl.state == VoiceState.IDLE

    # Mute blocks wake listening and recording
    ctrl.set_muted(True)
    assert ctrl.start_wake_listening() == VoiceState.IDLE
    assert ctrl.start_recording() == VoiceState.IDLE


def test_voice_session_error_recovery():
    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus)
    ctrl.start_recording()
    assert ctrl.recover_from_error("mic disconnected") == VoiceState.IDLE
    assert ctrl.last_error == "mic disconnected"


def test_voice_sessions_isolated_ephemeral_ids():
    mock_bus = MagicMock()
    c1 = VoiceSessionController(mock_bus)
    c2 = VoiceSessionController(mock_bus)
    assert c1.session_id != c2.session_id
    assert c1.session_id != "default"


# --- STT, TTS & ListenerAgent Tests ---

def test_stt_engine_handles_empty_missing_and_empty_buffer(tmp_path):
    stt = STTEngine(model_size="base", language="en")
    assert list(stt.transcribe_stream(str(tmp_path / "missing.wav"))) == []

    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    assert list(stt.transcribe_stream(str(empty))) == []
    assert stt.process_chunks(np.array([], dtype=np.float32)) == ""
    # Optional local Whisper model directory may not be installed in CI environments.
    if (MODELS_DIR / "whisper").exists():
        assert (MODELS_DIR / "whisper").is_dir()


def test_tts_agent_passes_voice_rate_and_arg_separator(monkeypatch):
    cmds = []

    class FakeProc:
        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda cmd: (cmds.append(cmd), FakeProc())[1])
    mock_bus = MagicMock()
    mock_bus.executor.submit = lambda fn, *a: None

    agent = TTSAgent(mock_bus, voice="Alex", rate=190)
    agent.handle_speak({"text": "-dangerous-flag", "request_id": "tts_v1"})
    assert cmds == [["say", "-v", "Alex", "-r", "190", "--", "-dangerous-flag"]]


def test_listener_agent_does_not_unload_while_processing():
    mock_bus = MagicMock()
    agent = ListenerAgent(mock_bus)
    agent.stt = MagicMock()
    agent.last_audio_time = 0.0
    agent.is_processing = True

    agent.heartbeat()
    agent.stt.unload_model.assert_not_called()

    agent.is_processing = False
    agent.heartbeat()
    agent.stt.unload_model.assert_called_once()


def test_tts_interrupt_terminates_real_owned_child_process(monkeypatch):
    """Uses a harmless sleeping python child process to prove real PID-only interruption."""
    import sys

    real_popen = subprocess.Popen
    spawned = []

    def safe_popen(cmd):
        # Replace macOS `say` with a harmless sleeping child process
        proc = real_popen([sys.executable, "-c", "import time; time.sleep(10)"])
        spawned.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", safe_popen)

    events = []
    mock_bus = MagicMock()
    mock_bus.emit.side_effect = lambda name, payload=None: events.append((name, payload))
    mock_bus.executor.submit = lambda fn, *a: None

    agent = TTSAgent(mock_bus, terminate_timeout_s=1.0)
    agent.handle_speak({"text": "first utterance", "request_id": "int_1"})
    assert len(spawned) == 1
    first_proc = spawned[0]
    assert first_proc.poll() is None

    # Interrupt stops ONLY the owned child process
    agent.handle_interrupt({})
    assert first_proc.poll() is not None
    assert agent.current_process is None

    # Subsequent utterance can start cleanly
    agent.handle_speak({"text": "second utterance", "request_id": "int_2"})
    assert len(spawned) == 2
    second_proc = spawned[1]
    assert second_proc.poll() is None
    agent.handle_interrupt({})
    assert second_proc.poll() is not None


def test_vosk_invalid_model_path_reports_unavailable(tmp_path):
    engine = VoskWakeWordEngine(phrase="hey max", model_path=str(tmp_path / "does_not_exist"))
    status = engine.status()
    assert status.available is False
    assert status.local_only is True
    assert engine.process_frame(_pcm_frame(0, samples=1600)) is False


def test_voice_status_endpoint_authenticated(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    token = "voice_status_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    client = TestClient(http_server.app)

    assert client.get("/voice/status").status_code in (401, 403)
    res = client.get("/voice/status", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert "state" in res.json()


# --- AudioPipelineWorker End-to-End Tests (MOCKED hardware streams) ---

def test_audio_pipeline_mocked_wake_to_vad_to_stt_to_text_input():
    """MOCKED hardware test: proves full handoff with session_id preservation."""
    from core.voice.pipeline import AudioPipelineWorker
    from core.voice.wake_word import WakeWordStatus

    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus, session_id="pipe_sess_1")

    wake = MagicMock()
    wake.status.return_value = WakeWordStatus("mock_vosk", "hey max", True, "mock")
    wake_calls = [False, True, False, False, False, False]
    wake.process_frame.side_effect = lambda f: wake_calls.pop(0) if wake_calls else False

    stt = MagicMock()
    stt.process_chunks.return_value = "What is the weather today"

    vad = VoiceActivityDetector(
        VADConfig(sample_rate=16000, energy_threshold=500.0, silence_duration_s=0.04, min_speech_frames=2, max_duration_s=5.0)
    )
    worker = AudioPipelineWorker(ctrl, wake, stt, vad=vad)

    frames = [
        _pcm_frame(50),    # wake False
        _pcm_frame(50),    # wake True -> ACTIVATED -> RECORDING
        _pcm_frame(2000),  # speech 1
        _pcm_frame(2000),  # speech 2 -> SPEECH_START
        _pcm_frame(50),    # silence 1
        _pcm_frame(50),    # silence 2 -> SPEECH_END
    ]
    transcript = worker.process_single_utterance(frames)
    assert transcript == "What is the weather today"
    assert ctrl.state == VoiceState.THINKING

    text_inputs = [c[0][1] for c in mock_bus.emit.call_args_list if c[0][0] == "TEXT_INPUT"]
    assert len(text_inputs) == 1
    assert text_inputs[0]["session_id"] == "pipe_sess_1"
    assert text_inputs[0]["text"] == "What is the weather today"
    assert text_inputs[0]["source"] == "voice"


def test_audio_pipeline_unavailable_mic_and_mute_cleanup():
    """MOCKED hardware test: unavailable mic recovers cleanly and stop cleans up."""
    from core.voice.pipeline import AudioPipelineWorker
    from core.voice.wake_word import WakeWordStatus

    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus)
    wake = MagicMock()
    wake.status.return_value = WakeWordStatus("mock_vosk", "hey max", True, "mock")
    stt = MagicMock()

    def failing_stream():
        raise RuntimeError("No microphone available")

    worker = AudioPipelineWorker(ctrl, wake, stt, stream_factory=failing_stream)
    assert worker.start() is True
    # Wait for thread to hit error and recover to IDLE
    if worker._thread is not None:
        worker._thread.join(timeout=2.0)
    assert ctrl.state == VoiceState.IDLE
    assert "No microphone" in (worker.last_error or "")

    assert worker.stop(timeout=2.0) is True
    wake.close.assert_called_once()

    # Muted controller prevents pipeline start
    ctrl.set_muted(True)
    assert worker.start() is False


def test_voice_control_endpoints_mute_interrupt_stop(monkeypatch):
    from fastapi.testclient import TestClient
    import api.http_server as http_server

    token = "voice_ctrl_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus, session_id="ctrl_sess")
    http_server.app.state.voice_session = ctrl
    http_server.app.state.audio_pipeline = None

    client = TestClient(http_server.app)

    assert client.post("/voice/mute", json={"muted": True}).status_code in (401, 403)

    m = client.post("/voice/mute", headers=headers, json={"muted": True})
    assert m.status_code == 200 and m.json()["muted"] is True

    intr = client.post("/voice/interrupt", headers=headers)
    assert intr.status_code == 200

    stp = client.post("/voice/stop", headers=headers)
    assert stp.status_code == 200 and stp.json()["state"] == "IDLE"


def test_voice_start_endpoint_auth_idempotency_mute_unavailable_and_restart(monkeypatch):
    """MOCKED audio worker tests for explicit POST /voice/start activation lifecycle."""
    from fastapi.testclient import TestClient
    import api.http_server as http_server
    import core.voice.wake_word as ww_mod
    import core.voice.pipeline as pl_mod

    token = "voice_start_test_token"
    monkeypatch.setenv("MAX_ACCESS_TOKEN", token)
    headers = {"Authorization": f"Bearer {token}"}

    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus, session_id="start_sess")
    http_server.app.state.voice_session = ctrl
    http_server.app.state.audio_pipeline = None

    client = TestClient(http_server.app)

    # 1. Unauthenticated rejected
    assert client.post("/voice/start").status_code in (401, 403)

    # 2. Muted blocks start honestly
    ctrl.set_muted(True)
    res_muted = client.post("/voice/start", headers=headers)
    assert res_muted.status_code == 200
    assert res_muted.json()["status"] == "muted"
    assert res_muted.json()["started"] is False
    ctrl.set_muted(False)

    # 3. Unavailable wake-word engine returns honest 503
    class UnavailableWake:
        def __init__(self, phrase="hey max"):
            pass

        def status(self):
            return ww_mod.WakeWordStatus("mock", "hey max", False, "model missing")

        def close(self):
            pass

    monkeypatch.setattr(ww_mod, "VoskWakeWordEngine", UnavailableWake)
    res_unavail = client.post("/voice/start", headers=headers)
    assert res_unavail.status_code == 503

    # 4. Successful start -> idempotent repeated start -> stop -> clean restart
    created = []

    class FakeWake:
        def __init__(self, phrase="hey max"):
            pass

        def status(self):
            return ww_mod.WakeWordStatus("mock_vosk", "hey max", True, "ready")

        def close(self):
            pass

    class FakePipeline:
        def __init__(self, controller, wake_engine, stt_engine):
            self.controller = controller
            self.wake_engine = wake_engine
            self.running = False
            self.last_error = None
            created.append(self)

        def start(self):
            self.running = True
            return True

        def stop(self):
            self.running = False
            return True

        def is_running(self):
            return self.running

    monkeypatch.setattr(ww_mod, "VoskWakeWordEngine", FakeWake)
    monkeypatch.setattr(pl_mod, "AudioPipelineWorker", FakePipeline)

    r1 = client.post("/voice/start", headers=headers)
    assert r1.status_code == 200 and r1.json()["status"] == "started"
    assert len(created) == 1

    # Duplicate start does NOT create another worker
    r2 = client.post("/voice/start", headers=headers)
    assert r2.status_code == 200 and r2.json()["status"] == "already_running"
    assert len(created) == 1

    # Stop while active clears worker; stop while idle is safe
    assert client.post("/voice/stop", headers=headers).status_code == 200
    assert created[0].running is False
    assert client.post("/voice/stop", headers=headers).status_code == 200

    # Restart after stop creates a fresh worker cleanly
    r3 = client.post("/voice/start", headers=headers)
    assert r3.status_code == 200 and r3.json()["status"] == "started"
    assert len(created) == 2

    # Final cleanup
    client.post("/voice/stop", headers=headers)


def test_audio_pipeline_llm_stt_coordination_and_thermal_pause():
    from core.voice.pipeline import AudioPipelineWorker
    from core.voice.session import VoiceSessionController
    from core.voice.wake_word import WakeWordStatus

    order = []

    class _Wake:
        def status(self):
            return WakeWordStatus("mock_vosk", "hey max", True, "ready")

        def process_frame(self, frame):
            return True

        def reset(self):
            pass

        def close(self):
            pass

    class _STT:
        def process_chunks(self, samples, sample_rate=16000):
            order.append("stt_run")
            return "hello max"

        def unload(self):
            order.append("stt_unloaded")

    mock_bus = MagicMock()
    ctrl = VoiceSessionController(mock_bus, session_id="voice_phase3")

    # 1. Serious thermal pressure blocks pipeline start & transcription cleanly
    worker_hot = AudioPipelineWorker(
        controller=ctrl,
        wake_engine=_Wake(),
        stt_engine=_STT(),
        unload_llm_fn=lambda: order.append("llm_unloaded"),
        resource_policy_fn=lambda: {"allow_inference": False, "reason": "Thermal pressure is serious."},
    )
    assert worker_hot.start() is False
    assert "thermal" in (worker_hot.last_error or "").lower()
    assert worker_hot._transcribe_and_submit(b"\x00\x00" * 160) is None
    assert "stt_run" not in order

    # 2. Normal policy: unloads LLM before STT, runs STT, unloads STT immediately after
    worker = AudioPipelineWorker(
        controller=ctrl,
        wake_engine=_Wake(),
        stt_engine=_STT(),
        unload_llm_fn=lambda: order.append("llm_unloaded"),
        resource_policy_fn=lambda: {"allow_inference": True, "reason": None},
    )
    ctrl.start_wake_listening()
    ctrl.on_wake_detected()
    ctrl.start_recording()
    text = worker._transcribe_and_submit(b"\x00\x00" * 160)
    assert text == "hello max"
    assert order == ["llm_unloaded", "stt_run", "stt_unloaded"]
    mock_bus.emit.assert_called()

    # 3. Failed transcription still unloads STT and recovers cleanly (no leaked model)
    order.clear()

    class _FailingSTT:
        def process_chunks(self, samples, sample_rate=16000):
            order.append("stt_fail_run")
            raise RuntimeError("simulated decode error")

        def unload(self):
            order.append("stt_fail_unloaded")

    worker_fail = AudioPipelineWorker(
        controller=ctrl,
        wake_engine=_Wake(),
        stt_engine=_FailingSTT(),
        unload_llm_fn=lambda: order.append("llm_unloaded"),
        resource_policy_fn=lambda: {"allow_inference": True, "reason": None},
    )
    ctrl.stop()
    ctrl.start_wake_listening()
    ctrl.on_wake_detected()
    ctrl.start_recording()
    assert worker_fail._transcribe_and_submit(b"\x00\x00" * 160) is None
    assert order == ["llm_unloaded", "stt_fail_run", "stt_fail_unloaded"]
    assert worker_fail.stop() is True


def test_wake_word_supports_hey_max_and_hi_max():
    from core.voice.wake_word import VoskWakeWordEngine

    eng = VoskWakeWordEngine.__new__(VoskWakeWordEngine)
    eng.phrase = "hey max"
    eng.phrases = ("hey max", "hi max")
    assert eng._matches_phrase("hey max") is True
    assert eng._matches_phrase("hi max") is True
    assert eng._matches_phrase("please hi max open chrome") is True
    assert eng._matches_phrase("hello world") is False


def test_voice_confirmation_strict_binding_and_expiration():
    from core.permissions import PermissionAction, PermissionManager, RiskLevel
    from core.voice.session import parse_voice_confirmation, resolve_voice_confirmation

    # Bare "yes"/"ok"/"sure" must NEVER approve sensitive actions
    assert parse_voice_confirmation("yes") is None
    assert parse_voice_confirmation("ok") is None
    assert parse_voice_confirmation("sure") is None
    assert parse_voice_confirmation("Yes, confirm.") == "confirm"
    assert parse_voice_confirmation("No, cancel!") == "cancel"

    pm = PermissionManager()
    action = PermissionAction(
        tool_id="fs",
        action="delete_file",
        risk_level=RiskLevel.CRITICAL,
        target="/tmp/demo.txt",
        requires_confirmation=True,
        session_id="s1",
    )
    res = pm.check(action)
    token = res.confirmation_token
    assert token

    # Ambiguous phrase rejected
    dec, _ = resolve_voice_confirmation("yes", token, permission_mgr=pm, session_id="s1")
    assert dec == "ambiguous"

    # Explicit confirmation matches exact pending token
    dec, _ = resolve_voice_confirmation("Yes, confirm.", token, permission_mgr=pm, session_id="s1")
    assert dec == "confirmed"

    # Explicit cancel revokes token; subsequent attempt reports expired
    dec, _ = resolve_voice_confirmation("No, cancel.", token, permission_mgr=pm, session_id="s1")
    assert dec == "cancelled"
    dec, _ = resolve_voice_confirmation("Yes, confirm.", token, permission_mgr=pm, session_id="s1")
    assert dec == "expired"


def test_macos_accessibility_chrome_tabs_and_screenshot_validation(monkeypatch, tmp_path):
    import subprocess
    from agents.command_agent import CommandAgent
    from core.platform.macos import MacOSAdapter

    adapter = MacOSAdapter()

    # 1. Accessibility permission denial reported honestly
    def _deny(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 1, "", "osascript is not allowed assistive access. (-1719)")

    monkeypatch.setattr(subprocess, "run", _deny)
    res = adapter.list_ui_elements(app_name="Finder")
    assert res["ok"] is False and res["error"] == "accessibility_permission_denied"
    click_deny = adapter.click_ui_element("OK", app_name="Finder")
    assert click_deny["ok"] is False and click_deny["error"] == "accessibility_permission_denied"

    # 2. Successful UI listing & click
    def _ok_ui(cmd, **kwargs):
        if "emitBtn" in cmd[-1]:
            return subprocess.CompletedProcess(cmd, 0, "Back||Forward||Reload", "")
        if "checkBtn" in cmd[-1]:
            return subprocess.CompletedProcess(cmd, 0, "CLICKED\twindow\tAXButton\ttrue", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", _ok_ui)
    listed = adapter.list_ui_elements(app_name="Google Chrome")
    assert listed["ok"] is True and listed["elements"] == ["Back", "Forward", "Reload"]
    clicked = adapter.click_ui_element("Reload", app_name="Google Chrome")
    assert clicked["ok"] is True and clicked["clicked"] == "Reload"

    # 3. Chrome tab action reports success via safe osascript (shell=False)
    calls = []
    def _ok_chrome(cmd, **kwargs):
        calls.append((cmd, kwargs.get("shell")))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", _ok_chrome)
    msg = CommandAgent._chrome_tab_action("new")
    assert "new tab" in msg.lower()
    assert calls[0][1] is False

    # 4. Screenshot verification rejects missing/empty output file
    shot = tmp_path / "shot.png"
    with pytest.raises(RuntimeError, match="not created or is empty"):
        adapter.capture_screenshot(str(shot))
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    assert adapter.capture_screenshot(str(shot)) == str(shot)





def test_tts_stream_chunk_recovers_after_interrupt():
    """Interrupting TTS_SPEAK_CHUNK must reset draining state so future chunks still play."""
    import threading
    import time
    from unittest.mock import MagicMock, patch
    from agents.tts_agent import TTSAgent

    started = []
    block_first = threading.Event()

    class _FakeProc:
        def __init__(self, idx):
            self.idx = idx
            self.terminated = False
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self.terminated = True
            self._rc = -15
            block_first.set()

        def kill(self):
            self._rc = -9
            block_first.set()

        def wait(self, timeout=None):
            if self.idx == 0:
                block_first.wait(timeout=2.0)
            self._rc = 0 if self._rc is None else self._rc
            return self._rc

    bus = MagicMock()
    bus.executor = MagicMock()
    threads = []

    def _submit(fn, *args):
        t = threading.Thread(target=fn, args=args, daemon=True)
        threads.append(t)
        t.start()

    bus.executor.submit.side_effect = _submit
    agent = TTSAgent(bus)

    def _fake_popen(cmd, **kw):
        proc = _FakeProc(len(started))
        started.append((cmd, proc))
        return proc

    with patch("agents.tts_agent.subprocess.Popen", side_effect=_fake_popen):
        agent.handle_speak_chunk({"text": "First sentence.", "request_id": "tts-r1"})
        deadline = time.time() + 2.0
        while len(started) < 1 and time.time() < deadline:
            time.sleep(0.01)
        assert len(started) == 1

        # Barge-in interrupt while first chunk is active
        agent.handle_interrupt({})
        assert started[0][1].terminated is True
        threads[0].join(timeout=2.0)

        # Next chunk MUST start and speak (not stall behind stuck _draining=True)
        agent.handle_speak_chunk({"text": "Second sentence.", "request_id": "tts-r2"})
        deadline = time.time() + 2.0
        while len(started) < 2 and time.time() < deadline:
            time.sleep(0.01)
        assert len(started) == 2
        threads[1].join(timeout=2.0)


def test_phase3_wake_cooldown_and_barge_in_from_speaking():
    from unittest.mock import MagicMock
    from core.voice.pipeline import AudioPipelineWorker
    from core.voice.session import VoiceSessionController, VoiceState

    bus = MagicMock()
    ctrl = VoiceSessionController(bus, session_id="voice-phase3")
    ctrl.transition(VoiceState.WAKE_LISTENING)
    ctrl.transition(VoiceState.ACTIVATED)
    ctrl.transition(VoiceState.RECORDING)
    ctrl.transition(VoiceState.TRANSCRIBING)
    ctrl.transition(VoiceState.THINKING)
    ctrl.transition(VoiceState.SPEAKING)

    # Wake word while SPEAKING triggers barge-in -> INTERRUPTED -> RECORDING
    assert ctrl.on_wake_detected() == VoiceState.INTERRUPTED
    emitted_events = [c[0][0] for c in bus.emit.call_args_list]
    assert "STOP_OUTPUT" in emitted_events
    assert "STOP_LISTENER" in emitted_events
    assert ctrl.start_recording() == VoiceState.RECORDING

    # Cooldown and pre-roll parameters are configurable on AudioPipelineWorker
    wake = MagicMock()
    wake.status.return_value = MagicMock(available=True, reason="ok")
    stt = MagicMock()
    worker = AudioPipelineWorker(
        controller=ctrl,
        wake_engine=wake,
        stt_engine=stt,
        input_device_index=2,
        wake_cooldown_s=2.0,
        pre_roll_frames=4,
    )
    assert worker.input_device_index == 2
    assert worker.wake_cooldown_s == 2.0
    assert worker.pre_roll_frames == 4
