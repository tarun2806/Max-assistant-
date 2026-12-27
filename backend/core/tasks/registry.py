import threading
from typing import Any, Dict, List, Optional, Tuple

from core.permissions import RiskLevel
from core.tasks.models import ToolSpec


class ToolRegistry:
    """
    Centralized, schema-validated registry of approved MAX tools.
    No arbitrary Python or unrestricted shell tools may be registered for LLM execution.
    """

    def __init__(self, browser_manager=None):
        self._lock = threading.Lock()
        self._tools: Dict[str, ToolSpec] = {}
        self.browser_manager = browser_manager

    def register(self, spec: ToolSpec) -> None:
        if not spec.tool_id or not callable(spec.handler):
            raise ValueError("ToolSpec requires a valid tool_id and callable handler.")
        with self._lock:
            self._tools[spec.tool_id] = spec

    def get(self, tool_id: str) -> Optional[ToolSpec]:
        with self._lock:
            return self._tools.get(tool_id)

    def list_tools(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {
                    "tool_id": s.tool_id,
                    "description": s.description,
                    "required_fields": sorted(s.input_schema.keys()),
                    "optional_fields": sorted(s.optional_fields.keys()),
                    "risk_level": s.risk_level.value,
                    "requires_approval": s.requires_approval,
                    "reversible": s.reversible,
                    "idempotent": s.idempotent,
                    "timeout_s": s.timeout_s,
                }
                for s in self._tools.values()
            ]

    def validate_params(self, tool_id: str, params: Dict[str, Any]) -> Tuple[bool, str]:
        spec = self.get(tool_id)
        if spec is None:
            return False, f"Unknown tool '{tool_id}'."
        if not isinstance(params, dict):
            return False, "Tool parameters must be an object."

        allowed_keys = set(spec.input_schema.keys()) | set(spec.optional_fields.keys())
        extra = set(params.keys()) - allowed_keys
        if extra:
            return False, f"Unexpected parameter(s) for '{tool_id}': {', '.join(sorted(extra))}."

        for key, expected_type in spec.input_schema.items():
            if key not in params or params[key] is None:
                return False, f"Missing required parameter '{key}' for '{tool_id}'."
            if not isinstance(params[key], expected_type):
                return False, f"Parameter '{key}' must be {expected_type.__name__}."

        for key, expected_type in spec.optional_fields.items():
            if key in params and params[key] is not None and not isinstance(params[key], expected_type):
                return False, f"Optional parameter '{key}' must be {expected_type.__name__}."

        return True, ""


def build_default_tool_registry(controller=None, memory_store=None, browser_manager=None) -> ToolRegistry:
    """
    Populates the default registry using ONLY existing verified MAX subsystems
    (ComputerController, pinned scraper, PersonalMemoryStore).
    """
    from core.control import get_computer_controller

    ctrl = controller or get_computer_controller()
    reg = ToolRegistry(browser_manager=browser_manager)

    reg.register(ToolSpec(
        tool_id="fs.list_dir",
        description="List entries in an approved directory.",
        input_schema={"path": str},
        output_schema={"entries": "list[str]"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: _wrap_ctrl(ctrl.list_dir(p["path"])),
    ))
    reg.register(ToolSpec(
        tool_id="fs.read_file",
        description="Read a regular non-sensitive file inside approved roots.",
        input_schema={"path": str},
        output_schema={"content": "str", "truncated": "bool"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: _wrap_ctrl(ctrl.read_file(p["path"])),
    ))
    reg.register(ToolSpec(
        tool_id="fs.move_file",
        description="Move a file safely without overwriting existing destinations.",
        input_schema={"src": str, "dst": str},
        output_schema={"ok": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=True,
        idempotent=False,
        handler=lambda p: _wrap_ctrl(ctrl.move_file(p["src"], p["dst"], confirmation_token=p.get("_confirmation_token"))),
    ))
    reg.register(ToolSpec(
        tool_id="fs.delete_file",
        description="Delete a single approved regular file.",
        input_schema={"path": str},
        output_schema={"ok": "bool"},
        risk_level=RiskLevel.CRITICAL,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        handler=lambda p: _wrap_ctrl(ctrl.delete_file(p["path"], confirmation_token=p.get("_confirmation_token"))),
    ))
    reg.register(ToolSpec(
        tool_id="app.launch",
        description="Launch a desktop application.",
        input_schema={"app_name": str},
        output_schema={"ok": "bool"},
        risk_level=RiskLevel.MEDIUM,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: _wrap_ctrl(ctrl.launch_app(p["app_name"])),
    ))
    reg.register(ToolSpec(
        tool_id="app.close",
        description="Close a desktop application.",
        input_schema={"app_name": str},
        output_schema={"ok": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=True,
        idempotent=False,
        handler=lambda p: _wrap_ctrl(ctrl.close_app(p["app_name"], confirmation_token=p.get("_confirmation_token"))),
    ))
    reg.register(ToolSpec(
        tool_id="terminal.run_readonly",
        description="Execute an allowlisted read-only system command.",
        input_schema={"args": list},
        optional_fields={"cwd": str},
        output_schema={"stdout": "str", "returncode": "int"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: _wrap_ctrl(ctrl.run_command(p["args"], cwd=p.get("cwd"))),
    ))
    reg.register(ToolSpec(
        tool_id="browser.scrape_pinned",
        description="Fetch a public URL using connection-time IP pinning.",
        input_schema={"url": str},
        output_schema={"url": "str", "content": "str"},
        risk_level=RiskLevel.MEDIUM,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=12.0,
        handler=_handle_pinned_scrape,
    ))
    reg.register(ToolSpec(
        tool_id="browser.inspect_safe",
        description="Inspect a public URL safely via SSRF pinning, or a live managed Chrome tab via bounded CDP DOM inspection.",
        input_schema={"url": str},
        optional_fields={"tab_id": str, "max_nodes": int, "max_text_chars": int},
        output_schema={"url": "str", "content": "str", "challenge": "str|None", "untrusted": "bool", "mode": "str"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=12.0,
        handler=lambda p: _handle_browser_inspect_safe(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="browser.navigate_verified",
        description="Navigate a verified managed Chrome tab via CDP (when tab_id+session attached) or fetch a public URL preview via SSRF-pinned client.",
        input_schema={"url": str},
        optional_fields={"tab_id": str},
        output_schema={"url": "str", "origin": "str", "mode": "str", "document_generation": "int"},
        risk_level=RiskLevel.MEDIUM,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=12.0,
        handler=lambda p: _handle_browser_navigate_verified(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="browser.click_verified",
        description="Click a verified browser element requiring non-empty identifier and explicit approval.",
        input_schema={"identifier": str, "tab_id": str, "origin": str, "document_generation": int},
        optional_fields={"label": str, "role": str, "discovered_at": float, "max_age_s": float},
        output_schema={"verified": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        timeout_s=10.0,
        handler=lambda p: _handle_browser_click_verified(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="browser.type_verified",
        description="Enter approved non-sensitive text into a verified browser field (never logs text, blocks sensitive fields).",
        input_schema={"identifier": str, "tab_id": str, "origin": str, "document_generation": int, "text": str},
        optional_fields={"label": str, "input_type": str, "discovered_at": float, "max_age_s": float},
        output_schema={"verified": "bool"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        timeout_s=10.0,
        handler=lambda p: _handle_browser_type_verified(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="browser.list_tabs",
        description="Enumerate managed Chrome page tabs using stable CDP target IDs (no cookies/secrets).",
        input_schema={},
        output_schema={"tabs": "list[dict]"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=6.0,
        handler=lambda p: _handle_browser_list_tabs(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="browser.switch_tab_verified",
        description="Switch active tab in managed Chrome using a verified stable CDP target ID.",
        input_schema={"tab_id": str},
        output_schema={"verified": "bool", "tab": "dict"},
        risk_level=RiskLevel.MEDIUM,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=6.0,
        handler=lambda p: _handle_browser_switch_tab_verified(p, browser_manager=browser_manager),
    ))
    reg.register(ToolSpec(
        tool_id="memory.search",
        description="Search personal memory read-only when memory is enabled.",
        input_schema={"query": str},
        output_schema={"memories": "list"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=lambda p: _handle_memory_search(p["query"], memory_store),
    ))
    reg.register(ToolSpec(
        tool_id="system.overview",
        description="Read current host macOS hardware, battery, storage, and system status.",
        input_schema={},
        output_schema={"hardware": "dict", "applications": "dict"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=_handle_system_overview,
    ))
    reg.register(ToolSpec(
        tool_id="system.active_app",
        description="Read the currently frontmost macOS application (name and bundle ID).",
        input_schema={},
        output_schema={"frontmost": "dict"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=_handle_system_active_app,
    ))
    reg.register(ToolSpec(
        tool_id="app.verify_running",
        description="Verify via macOS System Events that an application process is running.",
        input_schema={"app_name": str},
        output_schema={"running": "bool", "app": "str"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=_handle_app_verify_running,
    ))
    reg.register(ToolSpec(
        tool_id="ui.inspect_elements",
        description="List accessible UI button labels for the frontmost or named macOS app.",
        input_schema={},
        optional_fields={"app_name": str, "max_items": int},
        output_schema={"elements": "list[str]", "app": "str"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        handler=_handle_ui_inspect_elements,
    ))
    reg.register(ToolSpec(
        tool_id="ui.click_verified",
        description="Click a unique Accessibility UI button with stale-target check and post-action verification.",
        input_schema={"label": str},
        optional_fields={"app_name": str, "discovered_at": float, "max_age_s": float},
        output_schema={"verified": "bool", "clicked": "str"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        timeout_s=10.0,
        handler=_handle_ui_click_verified,
    ))
    reg.register(ToolSpec(
        tool_id="ui.focus_verified",
        description="Focus a unique enabled Accessibility AXTextField with read-back verification (no typing).",
        input_schema={"label": str},
        optional_fields={"app_name": str, "role": str, "discovered_at": float, "max_age_s": float},
        output_schema={"verified": "bool", "focused": "str"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=True,
        idempotent=False,
        timeout_s=10.0,
        handler=_handle_ui_focus_verified,
    ))
    reg.register(ToolSpec(
        tool_id="ui.type_verified",
        description="Type approved text into a freshly verified focused Accessibility AXTextField (never logs text).",
        input_schema={"label": str, "text": str},
        optional_fields={"app_name": str, "identifier": str, "discovered_at": float, "max_age_s": float, "discovery_id": str},
        output_schema={"verified": "bool", "typed_length": "int"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        timeout_s=10.0,
        handler=_handle_ui_type_verified,
    ))
    reg.register(ToolSpec(
        tool_id="ui.press_key_verified",
        description="Validate and dispatch an allowlisted keyboard shortcut against a named macOS app.",
        input_schema={"key": str},
        optional_fields={"modifiers": list, "app_name": str},
        output_schema={"verified": "bool", "key": "str"},
        risk_level=RiskLevel.HIGH,
        requires_approval=True,
        reversible=False,
        idempotent=False,
        timeout_s=8.0,
        handler=_handle_ui_press_key_verified,
    ))
    reg.register(ToolSpec(
        tool_id="ui.scroll_verified",
        description="Scroll a verified container within strict direction and distance bounds.",
        input_schema={"direction": str, "amount": int},
        optional_fields={"app_name": str, "discovered_at": float, "max_age_s": float},
        output_schema={"verified": "bool", "direction": "str", "amount": "int"},
        risk_level=RiskLevel.MEDIUM,
        requires_approval=False,
        reversible=True,
        idempotent=False,
        timeout_s=8.0,
        handler=_handle_ui_scroll_verified,
    ))
    reg.register(ToolSpec(
        tool_id="dev.git_status",
        description="Read-only Git branch, HEAD, and short status inside a repository directory.",
        input_schema={"repo_dir": str},
        output_schema={"branch": "str", "head": "str", "changes": "list[str]"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=10.0,
        handler=_handle_dev_git_status,
    ))
    reg.register(ToolSpec(
        tool_id="dev.git_diff",
        description="Read-only bounded Git diff inside a repository directory.",
        input_schema={"repo_dir": str},
        optional_fields={"stat_only": bool, "max_bytes": int},
        output_schema={"diff": "str", "truncated": "bool"},
        risk_level=RiskLevel.READ_ONLY,
        requires_approval=False,
        reversible=True,
        idempotent=True,
        timeout_s=10.0,
        handler=_handle_dev_git_diff,
    ))
    return reg


def _wrap_ctrl(res) -> Dict[str, Any]:
    return {
        "ok": res.ok,
        "message": res.message,
        "data": res.data,
        "error": res.error,
        "audit_id": res.audit_id,
        "confirmation_token": res.confirmation_token,
    }


def _handle_dev_git_status(params: Dict[str, Any]) -> Dict[str, Any]:
    from core.control.dev_tools import git_status_safe
    return git_status_safe(params["repo_dir"])


def _handle_dev_git_diff(params: Dict[str, Any]) -> Dict[str, Any]:
    from core.control.dev_tools import git_diff_safe
    return git_diff_safe(
        params["repo_dir"],
        stat_only=bool(params.get("stat_only", True)),
        max_bytes=int(params.get("max_bytes", 16_000)),
    )


def _handle_pinned_scrape(params: Dict[str, Any]) -> Dict[str, Any]:
    from skills.scraper_skill import UnsafeURLError, scrape_public_url_pinned

    try:
        final_url, body = scrape_public_url_pinned(params["url"], timeout=10.0)
        return {"ok": True, "message": "Fetched via pinned client.", "data": {"url": final_url, "content": body[:4000]}}
    except UnsafeURLError as exc:
        return {"ok": False, "message": str(exc), "error": "ssrf_blocked"}
    except Exception as exc:
        return {"ok": False, "message": f"Fetch failed: {type(exc).__name__}", "error": "fetch_error"}


def _handle_browser_inspect_safe(params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    tab_id = str(params.get("tab_id") or "").strip() if params.get("tab_id") is not None else ""
    if tab_id:
        if browser_manager is None:
            return {
                "ok": False,
                "error": "browser_not_running",
                "mode": "cdp_dom_inspection",
                "message": "No active managed Chrome browser session is currently attached.",
                "untrusted": True,
            }
        return browser_manager.inspect_tab_safe(
            tab_id,
            max_nodes=int(params.get("max_nodes", 120)),
            max_text_chars=int(params.get("max_text_chars", 4000)),
            timeout_s=5.0,
        )

    from core.control.browser_safety import inspect_public_page_safe
    res = inspect_public_page_safe(params["url"], timeout_s=10.0)
    res.setdefault("mode", "remote_fetch_preview")
    return res


def _handle_browser_navigate_verified(params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    tab_id = str(params.get("tab_id") or "").strip() if params.get("tab_id") is not None else ""
    if tab_id:
        if browser_manager is None:
            return {
                "ok": False,
                "error": "browser_not_running",
                "mode": "cdp_navigation",
                "message": "No active managed Chrome browser session is currently attached for tab navigation.",
            }
        nav = browser_manager.navigate_verified(tab_id, params["url"], timeout_s=10.0)
        if not nav.get("ok"):
            return nav
        return {
            "ok": True,
            "mode": "cdp_navigation",
            "message": "Navigated managed Chrome tab." if nav.get("verified") else "Navigation completed without document transition.",
            "data": nav,
        }

    from urllib.parse import urlparse
    from core.control.browser_safety import extract_safe_page_outline, inspect_public_page_safe

    res = inspect_public_page_safe(params["url"], timeout_s=10.0)
    if not res.get("ok"):
        res.setdefault("mode", "remote_fetch_preview")
        return res
    data = res.get("data") or {}
    final_url = str(data.get("url") or params["url"])
    parsed = urlparse(final_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    outline = extract_safe_page_outline(str(data.get("content") or ""))
    return {
        "ok": True,
        "mode": "remote_fetch_preview",
        "message": res.get("message") or "Fetched verified public page preview (not live Chrome navigation).",
        "data": {
            **data,
            "mode": "remote_fetch_preview",
            "origin": origin,
            "outline": outline,
            "document_generation": 1,
        },
    }


def _handle_browser_click_verified(params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    from core.vision.engine import is_target_stale

    ident = str(params.get("identifier") or "").strip()
    if not ident:
        return {"ok": False, "error": "target_identity_insufficient", "message": "Non-empty element identifier is required.", "data": {"verified": False}}
    discovered_at = params.get("discovered_at")
    max_age_s = float(params.get("max_age_s", 10.0))
    if discovered_at is not None and is_target_stale(float(discovered_at), max_age_s=max_age_s):
        return {"ok": False, "error": "stale_target", "message": "Browser target is stale; re-inspect page first.", "data": {"verified": False}}
    if browser_manager is None:
        return {
            "ok": False,
            "error": "browser_dom_adapter_unavailable",
            "message": "Target verified, but no managed Chrome browser session is attached.",
            "data": {"verified": False, "identifier": ident},
        }
    res = browser_manager.click_tab_verified(
        str(params["tab_id"]),
        session_id=str(params.get("_session_id") or "default"),
        expected_origin=str(params["origin"]),
        expected_generation=int(params["document_generation"]),
        identifier=ident,
        role=str(params.get("role") or "button"),
        label=str(params.get("label") or ""),
        discovered_at=float(discovered_at) if discovered_at is not None else None,
        max_age_s=max_age_s,
    )
    return {
        "ok": bool(res.get("ok")),
        "error": res.get("error"),
        "mode": res.get("mode"),
        "message": "Browser click verified." if res.get("verified") else (res.get("error") or "Click failed."),
        "data": {
            "verified": bool(res.get("verified")),
            "identifier": ident,
            "navigated": bool(res.get("navigated", False)),
            "document_generation": res.get("document_generation"),
        },
    }


def _handle_browser_type_verified(params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    from core.control.browser_safety import is_sensitive_form_field
    from core.vision.engine import is_target_stale

    ident = str(params.get("identifier") or "").strip()
    if not ident:
        return {"ok": False, "error": "target_identity_insufficient", "message": "Non-empty field identifier is required.", "data": {"verified": False}}
    label = str(params.get("label") or "")
    inp_type = str(params.get("input_type") or "")
    if is_sensitive_form_field(f"{label} {ident}", inp_type):
        return {"ok": False, "error": "sensitive_field_blocked", "message": "Refusing to enter text into a sensitive or credential field.", "data": {"verified": False}}
    discovered_at = params.get("discovered_at")
    max_age_s = float(params.get("max_age_s", 10.0))
    if discovered_at is not None and is_target_stale(float(discovered_at), max_age_s=max_age_s):
        return {"ok": False, "error": "stale_target", "message": "Browser field is stale; re-inspect page first.", "data": {"verified": False}}
    if browser_manager is None:
        return {
            "ok": False,
            "error": "browser_dom_adapter_unavailable",
            "message": "Field verified, but no managed Chrome browser session is attached.",
            "data": {"verified": False, "identifier": ident},
        }
    res = browser_manager.type_tab_verified(
        str(params["tab_id"]),
        session_id=str(params.get("_session_id") or "default"),
        expected_origin=str(params["origin"]),
        expected_generation=int(params["document_generation"]),
        identifier=ident,
        text=str(params["text"]),
        label=label,
        input_type=inp_type,
        discovered_at=float(discovered_at) if discovered_at is not None else None,
        max_age_s=max_age_s,
    )
    return {
        "ok": bool(res.get("ok")),
        "error": res.get("error"),
        "mode": res.get("mode"),
        "message": "Browser text entry verified." if res.get("verified") else (res.get("error") or "Type failed."),
        "data": {
            "verified": bool(res.get("verified")),
            "identifier": ident,
            "typed_length": int(res.get("typed_length", 0)),
            "document_generation": res.get("document_generation"),
        },
    }


def _handle_browser_list_tabs(_params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    if browser_manager is not None:
        res = browser_manager.list_tabs()
        return {
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "message": f"Found {len(res.get('tabs') or [])} tab(s)." if res.get("ok") else (res.get("error") or "CDP list failed."),
            "data": {"tabs": list(res.get("tabs") or [])},
        }
    return {
        "ok": False,
        "error": "browser_not_running",
        "message": "No active managed Chrome browser session is currently attached.",
        "data": {"tabs": []},
    }


def _handle_browser_switch_tab_verified(params: Dict[str, Any], browser_manager=None) -> Dict[str, Any]:
    tab_id = str(params.get("tab_id") or "").strip()
    if not tab_id:
        return {"ok": False, "error": "target_identity_insufficient", "message": "Non-empty tab_id is required.", "data": {"verified": False}}
    if browser_manager is not None:
        res = browser_manager.switch_tab_verified(tab_id)
        return {
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "message": "Tab switched." if res.get("verified") else (res.get("error") or "Tab switch failed."),
            "data": {"verified": bool(res.get("verified")), "tab": res.get("tab")},
        }
    return {
        "ok": False,
        "error": "browser_not_running",
        "message": "No active managed Chrome browser session is currently attached.",
        "data": {"verified": False},
    }


def _handle_memory_search(query: str, memory_store=None) -> Dict[str, Any]:
    try:
        store = memory_store
        if store is None:
            from core.memory import get_personal_memory_store
            store = get_personal_memory_store()
        if not store.is_enabled():
            return {"ok": False, "message": "Personal memory is disabled.", "error": "memory_disabled"}
        matches = store.search(query, limit=3)
        return {"ok": True, "message": f"Found {len(matches)} memories.", "data": {"memories": [m.to_dict() for m in matches]}}
    except Exception as exc:
        return {"ok": False, "message": f"Memory unavailable: {type(exc).__name__}", "error": "memory_unavailable"}


def _handle_system_overview(_params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        from core.system_intel import get_system_intelligence
        overview = get_system_intelligence().get_overview(force=False)
        return {"ok": True, "message": "System overview retrieved.", "data": overview}
    except Exception as exc:
        return {"ok": False, "message": f"System intelligence unavailable: {type(exc).__name__}", "error": "system_unavailable"}


def _handle_system_active_app(_params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        from core.system_intel import get_system_intelligence
        svc = get_system_intelligence()
        prefs = svc.get_preferences()
        if not prefs.get("app_awareness_enabled", True):
            return {"ok": False, "message": "Application awareness is disabled.", "error": "app_awareness_disabled"}
        snap = svc.apps.snapshot(window_titles_enabled=bool(prefs.get("window_titles_enabled", False)))
        return {"ok": snap.available, "message": "Active application retrieved." if snap.available else (snap.error or "Unavailable"), "data": {"frontmost": snap.frontmost.to_dict() if snap.frontmost else None, "timestamp": snap.timestamp}}
    except Exception as exc:
        return {"ok": False, "message": f"Active app unavailable: {type(exc).__name__}", "error": "system_unavailable"}


def _handle_app_verify_running(params: Dict[str, Any]) -> Dict[str, Any]:
    from core.platform.macos import MacOSAdapter

    res = MacOSAdapter().verify_app_running(params["app_name"])
    return {
        "ok": bool(res.get("ok")),
        "message": f"{res.get('app')} is running." if res.get("running") else f"{res.get('app')} not verified running.",
        "data": {"app": res.get("app"), "running": bool(res.get("running"))},
        "error": res.get("error"),
    }


def _handle_ui_inspect_elements(params: Dict[str, Any]) -> Dict[str, Any]:
    import time
    from core.platform.macos import MacOSAdapter

    res = MacOSAdapter().list_ui_elements(app_name=params.get("app_name"), max_items=int(params.get("max_items", 25)))
    return {
        "ok": bool(res.get("ok")),
        "message": res.get("message") or f"Found {len(res.get('elements') or [])} element(s).",
        "data": {
            "app": res.get("app"),
            "elements": list(res.get("elements") or []),
            "discovered_at": time.monotonic(),
        },
        "error": res.get("error"),
    }


def _handle_ui_click_verified(params: Dict[str, Any]) -> Dict[str, Any]:
    import time
    from core.platform.macos import MacOSAdapter
    from core.platform.macos_ax import VerifiedTarget
    from core.vision.engine import is_target_stale

    discovered_at = params.get("discovered_at")
    if discovered_at is not None:
        max_age_s = float(params.get("max_age_s", 5.0))
        app_name = str(params.get("app_name") or "")
        if is_target_stale(float(discovered_at), max_age_s=max_age_s):
            return {
                "ok": False,
                "message": "Target is stale; re-inspect the UI before clicking.",
                "error": "stale_target",
                "data": {"verified": False},
            }
        # Pre-action VerifiedTarget contract check when discovery metadata is supplied
        if app_name and params.get("_session_id"):
            vt = VerifiedTarget(
                app_name=app_name,
                role="AXButton",
                label=str(params["label"]),
                identifier=None,
                discovery_id=str(params.get("discovery_id") or "inline"),
                discovered_at=float(discovered_at),
                session_id=str(params["_session_id"]),
            )
            ok_vt, vt_err = vt.is_valid_for(
                expected_app=app_name,
                expected_session=str(params.get("_session_id") or ""),
                now_monotonic=time.monotonic(),
                max_age_s=max_age_s,
            )
            if not ok_vt:
                return {
                    "ok": False,
                    "message": f"Target validation failed ({vt_err}); re-inspect the UI before clicking.",
                    "error": vt_err,
                    "data": {"verified": False},
                }

    res = MacOSAdapter().click_ui_element_verified(
        params["label"],
        app_name=params.get("app_name"),
        verify_change=True,
        deadline_s=1.5,
    )
    return {
        "ok": bool(res.get("ok")),
        "message": res.get("message") or ("Click verified." if res.get("verified") else "Click failed or unverified."),
        "error": res.get("error"),
        "status": res.get("status"),
        "data": {
            "verified": bool(res.get("verified")),
            "clicked": res.get("clicked"),
            "app": res.get("app"),
            "state_changed": res.get("state_changed"),
            "candidates": res.get("candidates"),
        },
    }


def _handle_ui_focus_verified(params: Dict[str, Any]) -> Dict[str, Any]:
    import time
    from core.platform.macos import MacOSAdapter
    from core.platform.macos_ax import VerifiedTarget
    from core.vision.engine import is_target_stale

    role = str(params.get("role", "AXTextField"))
    if role != "AXTextField":
        return {
            "ok": False,
            "message": f"Role '{role}' is not supported for text-field focus.",
            "error": "unsupported_role",
            "data": {"verified": False},
        }

    discovered_at = params.get("discovered_at")
    if discovered_at is not None:
        max_age_s = float(params.get("max_age_s", 5.0))
        app_name = str(params.get("app_name") or "")
        if is_target_stale(float(discovered_at), max_age_s=max_age_s):
            return {
                "ok": False,
                "message": "Target is stale; re-inspect the UI before focusing.",
                "error": "stale_target",
                "data": {"verified": False},
            }
        if app_name and params.get("_session_id"):
            vt = VerifiedTarget(
                app_name=app_name,
                role=role,
                label=str(params["label"]),
                identifier=None,
                discovery_id=str(params.get("discovery_id") or "inline"),
                discovered_at=float(discovered_at),
                session_id=str(params["_session_id"]),
            )
            ok_vt, vt_err = vt.is_valid_for(
                expected_app=app_name,
                expected_session=str(params.get("_session_id") or ""),
                now_monotonic=time.monotonic(),
                max_age_s=max_age_s,
            )
            if not ok_vt:
                return {
                    "ok": False,
                    "message": f"Target validation failed ({vt_err}); re-inspect the UI before focusing.",
                    "error": vt_err,
                    "data": {"verified": False},
                }

    res = MacOSAdapter().focus_ui_text_field_verified(
        params["label"],
        app_name=params.get("app_name"),
        role=role,
        dry_run=False,
    )
    return {
        "ok": bool(res.get("ok")),
        "message": "Focus verified." if res.get("verified") else (res.get("message") or res.get("error") or "Focus failed."),
        "error": res.get("error"),
        "status": res.get("status"),
        "data": {
            "verified": bool(res.get("verified")),
            "focused": res.get("focused"),
            "role": res.get("role"),
            "app": res.get("app"),
            "path": res.get("path"),
        },
    }


_ALLOWED_KEYS = frozenset({
    "return", "escape", "tab", "space", "up", "down", "left", "right", "backspace",
})
_ALLOWED_MODIFIERS = frozenset({"command", "shift", "option", "control"})
_BLOCKED_SHORTCUTS = frozenset({
    ("command", "q"),
    ("command", "backspace"),
    ("command", "control", "q"),
    ("command", "option", "escape"),
})


def _handle_ui_type_verified(params: Dict[str, Any]) -> Dict[str, Any]:
    """Focus-verified, non-logging text entry (never falls back to blind keystrokes)."""
    import time
    from core.platform.macos import MacOSAdapter
    from core.platform.macos_ax import VerifiedTarget
    from core.vision.engine import is_target_stale

    text = str(params.get("text") or "")
    if not text or len(text) > 1000:
        return {"ok": False, "error": "invalid_text_length", "message": "Text must be between 1 and 1000 characters.", "data": {"verified": False}}

    identifier = str(params.get("identifier") or "").strip() if params.get("identifier") is not None else ""
    if not identifier:
        return {
            "ok": False,
            "error": "target_identity_insufficient",
            "message": "A stable non-empty AX identifier is required for verified text entry.",
            "data": {"verified": False},
        }

    discovered_at = params.get("discovered_at")
    app_name = str(params.get("app_name") or "").strip()
    if discovered_at is not None:
        max_age_s = float(params.get("max_age_s", 5.0))
        if is_target_stale(float(discovered_at), max_age_s=max_age_s):
            return {"ok": False, "error": "stale_target", "message": "Target is stale; re-inspect the UI before typing.", "data": {"verified": False}}
        if app_name and params.get("_session_id"):
            vt = VerifiedTarget(
                app_name=app_name,
                role="AXTextField",
                label=str(params["label"]),
                identifier=None,
                discovery_id=str(params.get("discovery_id") or "inline"),
                discovered_at=float(discovered_at),
                session_id=str(params["_session_id"]),
            )
            ok_vt, vt_err = vt.is_valid_for(
                expected_app=app_name,
                expected_session=str(params.get("_session_id") or ""),
                now_monotonic=time.monotonic(),
                max_age_s=max_age_s,
            )
            if not ok_vt:
                return {"ok": False, "error": vt_err, "message": f"Target validation failed ({vt_err}).", "data": {"verified": False}}

    adapter = MacOSAdapter()
    focus_res = adapter.focus_ui_text_field_verified(
        params["label"],
        app_name=app_name or None,
        role="AXTextField",
        dry_run=False,
    )
    if not focus_res.get("verified"):
        return {
            "ok": False,
            "error": "target_not_focused",
            "message": "Refusing to type because the target text field could not be verified focused.",
            "data": {"verified": False},
        }

    type_fn = getattr(adapter, "type_text_into_focused_verified", None)
    if callable(type_fn):
        type_res = type_fn(text, app_name=app_name or None)
    else:
        if not app_name:
            return {
                "ok": False,
                "error": "app_name_required",
                "message": "Explicit app_name is required for native Accessibility text entry.",
                "data": {"verified": False},
            }
        from core.platform.macos_ax import NativeAXAdapter
        type_res = NativeAXAdapter().set_focused_text_field_value_verified(
            app_name,
            text,
            expected_label=str(params["label"]),
            expected_identifier=identifier,
        )

    ok_type = bool(type_res.get("ok") and type_res.get("verified"))
    return {
        "ok": ok_type,
        "message": "Text entry verified." if ok_type else "Text entry failed or unverified.",
        "error": type_res.get("error"),
        "data": {"verified": ok_type, "typed_length": len(text) if ok_type else 0},
    }


def _handle_ui_press_key_verified(params: Dict[str, Any]) -> Dict[str, Any]:
    """Allowlisted keyboard shortcut validator (never performs arbitrary key injection)."""
    key = str(params.get("key") or "").strip().lower()
    if key not in _ALLOWED_KEYS:
        return {"ok": False, "error": "disallowed_key", "message": f"Key '{key}' is not in the safe allowlist.", "data": {"verified": False}}

    raw_mods = params.get("modifiers") or []
    if not isinstance(raw_mods, list):
        return {"ok": False, "error": "invalid_modifiers", "message": "Modifiers must be a list.", "data": {"verified": False}}
    mods = tuple(sorted({str(m).strip().lower() for m in raw_mods if str(m).strip()}))
    if any(m not in _ALLOWED_MODIFIERS for m in mods):
        return {"ok": False, "error": "invalid_modifier", "message": "One or more modifiers are not allowed.", "data": {"verified": False}}
    if (*mods, key) in _BLOCKED_SHORTCUTS:
        return {"ok": False, "error": "blocked_shortcut", "message": "Destructive or system-lock shortcut is blocked.", "data": {"verified": False}}

    return {
        "ok": False,
        "error": "key_dispatch_not_enabled",
        "message": f"Shortcut validated ({'+'.join((*mods, key))}), but live native key dispatch is disabled pending verified AX target binding.",
        "data": {"verified": False, "key": key, "modifiers": list(mods)},
    }


def _handle_ui_scroll_verified(params: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded scroll validator (requires fresh target when supplied)."""
    from core.vision.engine import is_target_stale

    direction = str(params.get("direction") or "").strip().lower()
    if direction not in ("up", "down"):
        return {"ok": False, "error": "invalid_direction", "message": "Scroll direction must be 'up' or 'down'.", "data": {"verified": False}}
    amount = int(params.get("amount", 0))
    if amount < 1 or amount > 10:
        return {"ok": False, "error": "invalid_amount", "message": "Scroll amount must be between 1 and 10.", "data": {"verified": False}}

    discovered_at = params.get("discovered_at")
    if discovered_at is not None and is_target_stale(float(discovered_at), max_age_s=float(params.get("max_age_s", 5.0))):
        return {"ok": False, "error": "stale_target", "message": "Scroll container is stale; re-inspect UI first.", "data": {"verified": False}}

    return {
        "ok": False,
        "error": "scroll_adapter_unavailable",
        "message": "Scroll request validated, but live native container scroll adapter is not yet enabled.",
        "data": {"verified": False, "direction": direction, "amount": amount},
    }
