import sys
import time
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def test_phase10_ui_type_verified_guards_focus_staleness_and_approval(tmp_path):
    from core.permissions import PermissionManager, RiskLevel
    from core.tasks.engine import AutonomousTaskEngine
    from core.tasks.registry import build_default_tool_registry
    from core.tasks.store import TaskStore

    reg = build_default_tool_registry()
    spec = reg.get("ui.type_verified")
    assert spec is not None
    assert spec.risk_level == RiskLevel.HIGH
    assert spec.requires_approval is True

    # 1. AutonomousTaskEngine pauses ui.type_verified for explicit approval
    engine = AutonomousTaskEngine(registry=reg, store=TaskStore(db_path=tmp_path / "t.db"), perm_mgr=PermissionManager())
    rec = engine.plan_request(
        "type hello into search",
        session_id="sess-p10",
        explicit_steps=[{"step_id": "s1", "tool_id": "ui.type_verified", "params": {"label": "Search", "text": "hello", "app_name": "Finder", "identifier": "search_main"}}],
    )
    rec = engine.run_task(rec.task_id, session_id="sess-p10")
    assert rec.status.value == "awaiting_approval"

    # 2. Missing or empty AX identifier fails closed BEFORE focus or native mutation
    handler = spec.handler
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified") as mock_focus:
        r_miss = handler({"label": "Search", "text": "hello", "app_name": "Finder"})
        r_empty = handler({"label": "Search", "text": "hello", "app_name": "Finder", "identifier": "   "})
        assert r_miss["ok"] is False and r_miss["error"] == "target_identity_insufficient"
        assert r_empty["ok"] is False and r_empty["error"] == "target_identity_insufficient"
        mock_focus.assert_not_called()

    # 3. Stale target is rejected before attempting focus or typing
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified") as mock_focus:
        res_stale = handler({"label": "Search", "text": "hello", "app_name": "Finder", "identifier": "search_main", "discovered_at": time.monotonic() - 30.0})
        assert res_stale["ok"] is False and res_stale["error"] == "stale_target"
        mock_focus.assert_not_called()

    # 4. Unverified focus blocks typing cleanly
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified", return_value={"verified": False}):
        res_unfocused = handler({"label": "Search", "text": "secret-payload-never-logged", "app_name": "Finder", "identifier": "search_main"})
        assert res_unfocused["ok"] is False
        assert res_unfocused["error"] == "target_not_focused"
        assert "secret-payload" not in str(res_unfocused)

    # 5. Verified focus invokes native AX adapter and propagates honest status
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified", return_value={"verified": True}), \
         patch("core.platform.macos_ax.NativeAXAdapter.set_focused_text_field_value_verified", return_value={"ok": False, "verified": False, "error": "accessibility_permission_denied"}):
        res_denied = handler({"label": "Search", "text": "hello", "app_name": "Finder", "identifier": "search_main"})
        assert res_denied["ok"] is False
        assert res_denied["error"] == "accessibility_permission_denied"

    # 6. Full e2e AutonomousTaskEngine -> PermissionManager token -> focus -> native AX type -> verified
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified", return_value={"verified": True}), \
         patch("core.platform.macos_ax.NativeAXAdapter.set_focused_text_field_value_verified", return_value={"ok": True, "verified": True}):
        tok = rec.steps[0].approval_token
        assert tok
        # Wrong session rejected (task invisible to other session)
        import pytest
        with pytest.raises(KeyError):
            engine.approve_step(rec.task_id, confirmation_token=tok, session_id="other-sess")
        # Right session succeeds with verified read-back
        done_rec = engine.approve_step(rec.task_id, confirmation_token=tok, session_id="sess-p10")
        assert done_rec.status.value == "completed"
        assert done_rec.steps[0].result["data"]["verified"] is True
        assert done_rec.steps[0].result["data"]["typed_length"] == 5

    # 7. Verification mismatch fails closed
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified", return_value={"verified": True}), \
         patch("core.platform.macos_ax.NativeAXAdapter.set_focused_text_field_value_verified", return_value={"ok": False, "verified": False, "error": "verification_mismatch"}):
        res_mm = handler({"label": "Search", "text": "hello", "app_name": "Finder", "identifier": "search_main"})
        assert res_mm["ok"] is False and res_mm["error"] == "verification_mismatch"


def test_phase10_ui_press_key_and_scroll_validation():
    from core.permissions import RiskLevel
    from core.tasks.registry import build_default_tool_registry

    reg = build_default_tool_registry()
    key_spec = reg.get("ui.press_key_verified")
    scroll_spec = reg.get("ui.scroll_verified")
    assert key_spec is not None and key_spec.risk_level == RiskLevel.HIGH and key_spec.requires_approval is True
    assert scroll_spec is not None and scroll_spec.risk_level == RiskLevel.MEDIUM

    kh = key_spec.handler
    assert kh({"key": "f99"})["error"] == "disallowed_key"
    assert kh({"key": "tab", "modifiers": ["hyper"]})["error"] == "invalid_modifier"
    assert kh({"key": "backspace", "modifiers": ["command"]})["error"] == "blocked_shortcut"
    assert kh({"key": "q", "modifiers": ["command"]})["error"] == "disallowed_key"
    assert kh({"key": "return", "modifiers": []})["error"] == "key_dispatch_not_enabled"

    sh = scroll_spec.handler
    assert sh({"direction": "sideways", "amount": 2})["error"] == "invalid_direction"
    assert sh({"direction": "down", "amount": 50})["error"] == "invalid_amount"
    assert sh({"direction": "down", "amount": 2, "discovered_at": time.monotonic() - 30.0})["error"] == "stale_target"
    assert sh({"direction": "down", "amount": 3})["error"] == "scroll_adapter_unavailable"


def test_phase10c_exact_target_identity_focus_race_and_secure_field():
    from unittest.mock import MagicMock
    from core.platform.macos_ax import NativeAXAdapter

    adapter = object.__new__(NativeAXAdapter)
    adapter._ax = MagicMock()
    adapter._cf = MagicMock()
    adapter._init_error = None
    adapter._ax.AXIsProcessTrusted.return_value = True
    adapter._ax.AXUIElementCreateApplication.return_value = object()
    adapter._find_pid_by_name = lambda name: 1234
    adapter._copy_attr = lambda el, attr: object() if attr == "AXFocusedUIElement" else None
    adapter._read_bool_attr = lambda el, attr, default=False: True
    adapter._cf_str = lambda s: object()

    # 0. Missing or blank expected_identifier fails closed before AX mutation
    res_no_id = adapter.set_focused_text_field_value_verified("Finder", "hello", expected_label="Search")
    res_blank_id = adapter.set_focused_text_field_value_verified("Finder", "hello", expected_label="Search", expected_identifier="  ")
    assert res_no_id["ok"] is False and res_no_id["error"] == "target_identity_insufficient"
    assert res_blank_id["ok"] is False and res_blank_id["error"] == "target_identity_insufficient"
    adapter._ax.AXUIElementSetAttributeValue.assert_not_called()

    # 1. Focus raced to a different AXTextField ("Notes" instead of approved "Search")
    attrs = {"AXRole": "AXTextField", "AXTitle": "Notes", "AXDescription": "", "AXPlaceholderValue": "", "AXIdentifier": "notes_id"}
    adapter._read_str_attr = lambda el, attr: attrs.get(attr, "")
    res_race = adapter.set_focused_text_field_value_verified("Finder", "hello", expected_label="Search", expected_identifier="search_main")
    assert res_race["ok"] is False and res_race["error"] == "target_identity_mismatch"
    adapter._ax.AXUIElementSetAttributeValue.assert_not_called()

    # 2. Password / AXSecureTextField is strictly refused
    attrs_pw = {"AXRole": "AXSecureTextField", "AXTitle": "Password", "AXIdentifier": "pw_id"}
    adapter._read_str_attr = lambda el, attr: attrs_pw.get(attr, "")
    res_pw = adapter.set_focused_text_field_value_verified("Finder", "secret", expected_label="Password", expected_identifier="pw_id")
    assert res_pw["ok"] is False and res_pw["error"] == "unsupported_role:AXSecureTextField"
    adapter._ax.AXUIElementSetAttributeValue.assert_not_called()

    # 3. Matching identity writes once and verifies AXValue read-back
    attrs_ok = {"AXRole": "AXTextField", "AXTitle": "Search", "AXIdentifier": "search_main", "AXValue": "hello"}
    adapter._read_str_attr = lambda el, attr: attrs_ok.get(attr, "")
    adapter._ax.AXUIElementSetAttributeValue.return_value = 0
    res_ok = adapter.set_focused_text_field_value_verified("Finder", "hello", expected_label="Search", expected_identifier="search_main")
    assert res_ok["ok"] is True and res_ok["verified"] is True
    adapter._ax.AXUIElementSetAttributeValue.assert_called_once()


def test_phase10d_identifier_propagation_disambiguates_duplicate_labels():
    from unittest.mock import MagicMock, patch
    from core.platform.macos_ax import NativeAXAdapter
    from core.tasks.registry import build_default_tool_registry

    reg = build_default_tool_registry()
    handler = reg.get("ui.type_verified").handler

    # 1. Registry handler propagates BOTH expected_label and expected_identifier
    with patch("core.platform.macos.MacOSAdapter.focus_ui_text_field_verified", return_value={"verified": True}), \
         patch("core.platform.macos_ax.NativeAXAdapter.set_focused_text_field_value_verified", return_value={"ok": True, "verified": True}) as mock_set:
        res = handler({
            "label": "Search",
            "text": "hello",
            "app_name": "Finder",
            "identifier": "search_main",
        })
        assert res["ok"] is True and res["data"]["verified"] is True
        mock_set.assert_called_once_with(
            "Finder",
            "hello",
            expected_label="Search",
            expected_identifier="search_main",
        )

    # 2. Same label "Search", different AXIdentifier: wrong identifier rejected before AX write
    adapter = object.__new__(NativeAXAdapter)
    adapter._ax = MagicMock()
    adapter._cf = MagicMock()
    adapter._init_error = None
    adapter._ax.AXIsProcessTrusted.return_value = True
    adapter._ax.AXUIElementCreateApplication.return_value = object()
    adapter._find_pid_by_name = lambda name: 1234
    adapter._copy_attr = lambda el, attr: object() if attr == "AXFocusedUIElement" else None
    adapter._read_bool_attr = lambda el, attr, default=False: True
    adapter._cf_str = lambda s: object()
    attrs = {"AXRole": "AXTextField", "AXTitle": "Search", "AXIdentifier": "search_sidebar", "AXValue": "hello"}
    adapter._read_str_attr = lambda el, attr: attrs.get(attr, "")

    mismatch = adapter.set_focused_text_field_value_verified(
        "Finder", "hello", expected_label="Search", expected_identifier="search_main"
    )
    assert mismatch["ok"] is False and mismatch["error"] == "target_identity_mismatch"
    adapter._ax.AXUIElementSetAttributeValue.assert_not_called()

    adapter._ax.AXUIElementSetAttributeValue.return_value = 0
    matched = adapter.set_focused_text_field_value_verified(
        "Finder", "hello", expected_label="Search", expected_identifier="search_sidebar"
    )
    assert matched["ok"] is True and matched["verified"] is True
    adapter._ax.AXUIElementSetAttributeValue.assert_called_once()
