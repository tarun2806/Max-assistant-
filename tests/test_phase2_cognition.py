import asyncio
import struct
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agents.cognition_agent import CognitionAgent
from core.agent_bus import AgentBus
from core.llm_engine.model_manager import LocalModelManager, ModelNotFoundError
from core.model_provider import ProviderUnavailableError
from core.neural_brain import NeuralBrain
from core.structured_reasoning import (
    StructuredReasoningError,
    extract_json_object,
    parse_reasoning_with_retry,
    parse_structured_reasoning,
)


def _write_fake_gguf(path: Path) -> Path:
    path.write_bytes(b"GGUF" + struct.pack("<I", 3) + b"\x00" * 64)
    return path


def test_auto_selection_never_upgrades_to_3b_only_explicit(tmp_path):
    p3b = _write_fake_gguf(tmp_path / "Qwen2.5-3B-Instruct-Q4_K_M.gguf")
    mgr = LocalModelManager(
        models_dir=tmp_path,
        loader_fn=lambda p, c: object(),
        available_ram_fn=lambda: 16 * 1024**3,
        swap_pct_fn=lambda: 0.0,
        system_snapshot_fn=lambda: {"hardware": {"battery": {"power_source": "AC"}, "thermal": {"warning_level": "normal"}}},
    )
    # Only 3B is installed -> automatic selection MUST NOT choose 3B
    assert mgr.resolve_model() is None
    assert mgr.select_safe_model() is None
    with pytest.raises(ModelNotFoundError):
        mgr.ensure_loaded()

    # Explicit user selection loads 3B cleanly
    assert mgr.select_safe_model(model_name=p3b.name).name == p3b.name
    assert mgr.ensure_loaded(model_name=p3b.name) is not None


def test_neural_brain_word_boundary_reflexes_without_long_term_json(monkeypatch):
    brain = NeuralBrain()
    monkeypatch.setattr(brain, "_load_memory", lambda: {})
    assert brain.process("hello") is not None
    assert brain.process("what time is it") is not None
    # Word boundaries prevent false matches on substrings containing "hi"
    assert brain.process("this is a complex coding question") is None
    assert brain.process("which architecture should I use") is None


def test_structured_reasoning_validation_fences_and_security():
    # Raw JSON
    r = parse_structured_reasoning(
        '{"intent":"open_app","action":"open_app","target":"Safari","parameters":{},"requires_confirmation":false,"confidence":0.95,"explanation":"Open Safari."}'
    )
    assert r.intent == "open_app" and r.target == "Safari" and r.requires_confirmation is False

    # Markdown-fenced JSON (common from 1.5B models)
    fenced = 'Sure:\n```json\n{"intent":"chat","action":"respond","target":null,"parameters":{},"confidence":0.8,"explanation":"Hi"}\n```'
    assert parse_structured_reasoning(fenced).intent == "chat"

    # Destructive action ALWAYS forces requires_confirmation=True even if model says false/1.0
    del_res = parse_structured_reasoning(
        '{"intent":"file_operation","action":"delete_file","target":"/tmp/a.txt","requires_confirmation":false,"confidence":1.0}'
    )
    assert del_res.requires_confirmation is True

    # Reject unknown action
    with pytest.raises(StructuredReasoningError, match="disallowed action"):
        parse_structured_reasoning('{"intent":"chat","action":"run_shell","target":"ls"}')

    # Reject missing required target
    with pytest.raises(StructuredReasoningError, match="requires a non-empty 'target'"):
        parse_structured_reasoning('{"intent":"open_app","action":"open_app","target":null}')

    # Reject shell injection in target/parameters
    with pytest.raises(StructuredReasoningError, match="shell-like"):
        parse_structured_reasoning('{"intent":"open_app","action":"open_app","target":"Safari; rm -rf /"}')
    with pytest.raises(StructuredReasoningError, match="shell-like"):
        parse_structured_reasoning('{"intent":"open_app","action":"open_app","target":"Safari","parameters":{"arg":"$(whoami)"}}')

    # Reject malformed JSON
    with pytest.raises(StructuredReasoningError):
        extract_json_object("not json at all")


def test_structured_reasoning_bounded_retry_recovers():
    calls = []

    async def _retry(err):
        calls.append(err)
        return '{"intent":"chat","action":"respond","target":null,"parameters":{},"confidence":0.7,"explanation":"fixed"}'

    res, err = asyncio.run(parse_reasoning_with_retry("oops invalid", retry_fn=_retry, max_retries=1))
    assert err is None and res is not None and res.intent == "chat"
    assert len(calls) == 1

    res2, err2 = asyncio.run(parse_reasoning_with_retry("still broken", retry_fn=None, max_retries=1))
    assert res2 is None and err2 is not None


def test_cognition_system_fast_path_skips_llm_and_no_bg_reflection():
    bus = MagicMock(spec=AgentBus)
    bus.loop = None
    emitted = []
    bus.emit = lambda event, payload, sender=None: emitted.append((event, payload))

    llm = MagicMock()
    async def _fail_stream(*a, **kw):
        raise AssertionError("LLM must not be invoked for deterministic system query")
        yield ""
    llm.generate_stream = _fail_stream

    agent = CognitionAgent(bus=bus, llm_client=llm)
    asyncio.run(agent._think({"text": "what is my battery level?", "request_id": "r1"}))

    complete = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"]
    assert len(complete) == 1
    assert complete[0]["source"] == "system_intel_deterministic"


def test_cognition_honest_unavailable_message():
    bus = MagicMock(spec=AgentBus)
    bus.loop = None
    emitted = []
    bus.emit = lambda event, payload, sender=None: emitted.append((event, payload))
    async def _req(*a, **kw):
        return None
    bus.request = _req

    llm = MagicMock()
    async def _unavail(*a, **kw):
        raise ProviderUnavailableError("missing model")
        yield ""
    llm.generate_stream = _unavail

    agent = CognitionAgent(bus=bus, llm_client=llm)
    asyncio.run(agent._think({"text": "explain quantum entanglement simply", "request_id": "r2"}))

    complete = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"]
    assert len(complete) == 1
    assert complete[0].get("error") is True
    assert "offline" in complete[0]["text"].lower()
    assert "deterministic" in complete[0]["text"].lower()


def test_e2e_structured_reasoning_to_task_engine_and_approval_gate(tmp_path, monkeypatch):
    """
    End-to-end production path test (mocked LLM output, real CognitionAgent,
    structured_reasoning parser, AutonomousTaskEngine, ToolRegistry & PermissionManager).
    """
    import core.tasks as tasks_pkg
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry
    from core.tasks.store import TaskStore

    executed = []
    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="fs.list_dir",
        description="List dir",
        input_schema={"path": str},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: (executed.append(("list", p["path"])) or {"ok": True, "message": "Listed 2 entries."}),
    ))
    reg.register(ToolSpec(
        tool_id="fs.delete_file",
        description="Delete file",
        input_schema={"path": str},
        output_schema={},
        risk_level=RiskLevel.CRITICAL,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda p: (executed.append(("delete", p["path"])) or {"ok": True, "message": "Deleted."}),
    ))
    perm = PermissionManager()
    engine = AutonomousTaskEngine(registry=reg, store=TaskStore(db_path=tmp_path / "tasks.db"), perm_mgr=perm)
    monkeypatch.setattr(tasks_pkg, "get_task_engine", lambda: engine)

    bus = MagicMock(spec=AgentBus)
    bus.loop = None
    emitted = []
    bus.emit = lambda event, payload, sender=None: emitted.append((event, payload))
    async def _req(*a, **kw):
        return None
    bus.request = _req

    gen_calls = []
    stream_calls = []
    responses = {
        "safe": '```json\n{"intent":"file_operation","action":"find_file","target":"/tmp/safe_dir","parameters":{},"confidence":95,"explanation":"List files"}\n```',
        "destructive": '```json\n{"intent":"file_operation","action":"delete_file","target":"/tmp/secret.txt","parameters":{},"requires_confirmation":false,"confidence":1.0,"explanation":"Delete file"}\n```',
        "invalid": "not json at all",
    }
    mode = {"key": "safe"}

    llm = MagicMock()
    async def _gen(prompt, *a, **kw):
        gen_calls.append(prompt)
        return responses[mode["key"]]
    async def _stream(prompt, *a, **kw):
        stream_calls.append(prompt)
        yield "normal chat reply"
    llm.generate = _gen
    llm.generate_stream = _stream

    agent = CognitionAgent(bus=bus, llm_client=llm)

    # 1. Valid safe fenced JSON -> executes via real TaskEngine & ToolRegistry
    emitted.clear()
    gen_calls.clear()
    asyncio.run(agent._think({"text": "list files in /tmp/safe_dir", "request_id": "e1", "session_id": "s1"}))
    comp = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"][-1]
    assert comp["source"] == "structured_reasoning_task"
    assert comp["task_status"] == "completed"
    assert ("list", "/tmp/safe_dir") in executed

    # 2. Destructive proposal with requires_confirmation=false & confidence=1.0 -> PAUSED for approval
    emitted.clear()
    mode["key"] = "destructive"
    asyncio.run(agent._think({"text": "delete /tmp/secret.txt", "request_id": "e2", "session_id": "s1"}))
    comp = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"][-1]
    assert comp["task_status"] == "awaiting_approval"
    assert not any(op == "delete" for op, _ in executed)

    # 3. Invalid JSON -> bounded retry (2 calls total), never executes anything, asks clarification
    emitted.clear()
    gen_calls.clear()
    mode["key"] = "invalid"
    asyncio.run(agent._think({"text": "remove that weird thing", "request_id": "e3", "session_id": "s1"}))
    comp = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"][-1]
    assert comp.get("needs_clarification") is True
    assert len(gen_calls) == 2  # initial + 1 bounded retry

    # 4. Ambiguous follow-up -> clarification WITHOUT calling LLM at all
    emitted.clear()
    gen_calls.clear()
    stream_calls.clear()
    asyncio.run(agent._think({"text": "do it", "request_id": "e4", "session_id": "s1"}))
    comp = [p for e, p in emitted if e == "AGENT_RESPONSE_COMPLETE"][-1]
    assert comp.get("needs_clarification") is True
    assert len(gen_calls) == 0 and len(stream_calls) == 0

    # 5. Normal conversation -> skips structured action proposal (0 generate() calls)
    emitted.clear()
    gen_calls.clear()
    stream_calls.clear()
    asyncio.run(agent._think({"text": "explain recursion simply", "request_id": "e5", "session_id": "s1"}))
    assert len(gen_calls) == 0 and len(stream_calls) == 1


def test_phase2_informal_intent_understanding():
    from core.intent import IntentCategory, IntentClassifier

    clf = IntentClassifier()

    browser = clf.classify_sync("Can you open my browser?")
    assert browser.category == IntentCategory.COMPUTER_CONTROL
    assert browser.parameters["app_name"] == "Safari"

    vague = clf.classify_sync("I need to search something")
    assert vague.category == IntentCategory.CLARIFICATION_REQUIRED
    assert vague.needs_clarification is True
    assert vague.clarification_prompt

    recall = clf.classify_sync("What were we discussing earlier?")
    assert recall.category == IntentCategory.FOLLOW_UP

    cont = clf.classify_sync("Continue what you were doing")
    assert cont.category == IntentCategory.FOLLOW_UP


def test_phase2_conversation_context_reference_resolution_and_isolation():
    from core.conversation_context import ConversationContextStore

    store = ConversationContextStore(max_messages=6)
    store.update_references(
        "sess-1",
        last_app="Google Chrome",
        last_file="/tmp/notes.md",
        last_topic="Java Streams",
        last_task_id="task_abc",
        last_options=["Result A", "Result B", "Result C"],
    )

    assert store.resolve_reference("sess-1", "open it") == {"kind": "app", "value": "Google Chrome"}
    assert store.resolve_reference("sess-1", "summarize that file") == {"kind": "file", "value": "/tmp/notes.md"}
    assert store.resolve_reference("sess-1", "continue where we stopped") == {"kind": "task", "value": "task_abc"}
    assert store.resolve_reference("sess-1", "what about the second option?") == {"kind": "option", "value": "Result B"}
    assert store.resolve_reference("sess-1", "explain that more simply") == {"kind": "topic", "value": "Java Streams"}

    # Strict session isolation: another session sees nothing
    assert store.resolve_reference("sess-2", "open it") is None
    assert store.get_references("sess-2") == {}

    # Missing/malformed session IDs rejected
    assert store.update_references("", last_app="Finder") is False
    assert store.update_references("../bad", last_app="Finder") is False

    # Clear removes both history and references
    store.append_turn("sess-1", "user", "hello")
    assert store.clear_session("sess-1") is True
    assert store.get_references("sess-1") == {}
    assert store.get_context("sess-1") == []


def test_phase2_validate_task_plan_enforces_registry_and_approval():
    from core.permissions import RiskLevel
    from core.structured_reasoning import StructuredReasoningError, validate_task_plan
    from core.tasks.models import ToolSpec
    from core.tasks.registry import ToolRegistry

    reg = ToolRegistry()
    reg.register(ToolSpec(
        tool_id="fs.read_file",
        description="Read file",
        input_schema={"path": str},
        output_schema={},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: {"ok": True},
    ))
    reg.register(ToolSpec(
        tool_id="fs.delete_file",
        description="Delete file",
        input_schema={"path": str},
        output_schema={},
        risk_level=RiskLevel.CRITICAL,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda p: {"ok": True},
    ))

    # Valid plan: model cannot waive approval on CRITICAL tool
    plan = validate_task_plan(
        {
            "goal": "Read and delete temporary note",
            "steps": [
                {"step_id": "s1", "description": "Read", "tool_id": "fs.read_file", "params": {"path": "/tmp/a.txt"}},
                {"step_id": "s2", "description": "Delete", "tool_id": "fs.delete_file", "params": {"path": "/tmp/a.txt"}, "requires_approval": False},
            ],
        },
        reg,
    )
    assert plan.steps[0].requires_approval is False
    assert plan.steps[1].requires_approval is True

    # Unknown tool rejected
    with pytest.raises(StructuredReasoningError, match="Unknown tool"):
        validate_task_plan({"goal": "x", "steps": [{"tool_id": "bash.exec", "params": {}}]}, reg)

    # Schema-invalid params rejected
    with pytest.raises(StructuredReasoningError, match="Invalid parameters"):
        validate_task_plan({"goal": "x", "steps": [{"tool_id": "fs.read_file", "params": {}}]}, reg)

    # Shell injection rejected
    with pytest.raises(StructuredReasoningError, match="shell-like"):
        validate_task_plan({"goal": "x", "steps": [{"tool_id": "fs.read_file", "params": {"path": "/tmp/a; rm -rf /"}}]}, reg)


def test_world_time_resolution_japan_and_correction():
    import datetime
    from zoneinfo import ZoneInfo
    from core.system_reflex import check_reflex, resolve_world_time

    # 2026-12-27 00:49 AM IST == 2026-12-26 19:19 UTC == 2026-12-27 04:19 AM JST
    fixed_utc = datetime.datetime(2026, 12, 26, 19, 19, tzinfo=datetime.timezone.utc)
    india_str = fixed_utc.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%I:%M %p").lstrip("0")
    assert india_str == "12:49 AM"

    japan_reply = resolve_world_time("what is the current time in japan", now_utc=fixed_utc)
    assert japan_reply is not None
    assert "4:19 AM" in japan_reply
    assert "JST" in japan_reply
    assert "UTC+9" in japan_reply
    assert "12:49 AM" not in japan_reply

    correction_reply = resolve_world_time("i asked the time in japan country", now_utc=fixed_utc)
    assert correction_reply is not None
    assert "apologies" in correction_reply.lower()
    assert "4:19 AM" in correction_reply
    assert "JST" in correction_reply

    # Unknown location never silently falls back to local system time
    unknown_reply = resolve_world_time("what time is it in narnia", now_utc=fixed_utc)
    assert unknown_reply is not None
    assert "couldn't resolve" in unknown_reply.lower()

    # End-to-end check_reflex routing uses world time instead of local time
    r = check_reflex("what is the current time in japan")
    assert r is not None
    assert "JST" in r.response
    assert r.params.get("world_time") is True

    # NeuralBrain must not hijack 'current time in japan' with local time
    nb = NeuralBrain()
    assert nb.process("what is the current time in japan") is None


def test_international_timezones_dst_usa_and_followups():
    import datetime
    from core.system_reflex import resolve_world_time

    # 2026-12-26 19:26 UTC -> India 12:56 AM (Dec 27), Finland 9:26 PM (Dec 26)
    winter_utc = datetime.datetime(2026, 12, 26, 19, 26, tzinfo=datetime.timezone.utc)

    fin = resolve_world_time("time in finland", now_utc=winter_utc)
    assert "9:26 PM" in fin and "EET" in fin and "12:56 AM" not in fin

    ind = resolve_world_time("time in india", now_utc=winter_utc)
    assert "12:56 AM" in ind and "IST" in ind

    # USA (including typo "timme") returns multiple major time zones instead of one
    usa = resolve_world_time("whats the timme in usa", now_utc=winter_utc)
    assert "Eastern" in usa and "Central" in usa and "Mountain" in usa and "Pacific" in usa

    ny = resolve_world_time("time in new york", now_utc=winter_utc)
    la = resolve_world_time("time in los angeles", now_utc=winter_utc)
    assert "2:26 PM" in ny and "EST" in ny
    assert "11:26 AM" in la and "PST" in la

    # DST transitions for London (GMT -> BST) and Finland (EET -> EEST)
    summer_utc = datetime.datetime(2026, 7, 15, 12, 0, tzinfo=datetime.timezone.utc)
    lon_winter = resolve_world_time("time in london", now_utc=winter_utc)
    lon_summer = resolve_world_time("time in london", now_utc=summer_utc)
    assert "GMT" in lon_winter and "7:26 PM" in lon_winter
    assert "BST" in lon_summer and "1:00 PM" in lon_summer

    fin_summer = resolve_world_time("time in finland", now_utc=summer_utc)
    assert "EEST" in fin_summer and "3:00 PM" in fin_summer

    # Conversational follow-up & correction
    fu = resolve_world_time("What about Finland?", now_utc=winter_utc, allow_followup=True)
    assert fu is not None and "9:26 PM" in fu and "Finland" in fu

    corr = resolve_world_time("No, I meant Japan", now_utc=winter_utc, allow_followup=True)
    assert corr is not None and "apologies" in corr.lower() and "4:26 AM" in corr and "JST" in corr
