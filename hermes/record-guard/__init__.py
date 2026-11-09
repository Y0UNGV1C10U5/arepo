"""Hermes plugin: the record guard, run inside Hermes before each tool call.

The rules live in record_guard.py beside this file (copied from the repo's hermes/record_guard.py
when the plugin is installed), and the case's settings in record_guard.json. See hermes/README.md.
"""
import importlib.util
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("arepo_record_guard", _HERE / "record_guard.py")
_core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_core)


def _bypassed():
    """Will Hermes answer this call's approval by itself? True or False, or None if it can't tell.
    Approvals off, --yolo, a chat's /yolo and a one-shot (-z) run all answer for themselves."""
    try:
        from tools import approval_context
        from tools.approval import _yolo_active
    except Exception:
        return None
    try:
        return bool(_yolo_active() or approval_context._get_approval_mode() == "off")
    except Exception:
        return None


def _guard(tool_name=None, args=None, task_id="", **kwargs):
    payload = {"hook_event_name": "pre_tool_call", "tool_name": tool_name,
               "tool_input": args if isinstance(args, dict) else {},
               "session_id": kwargs.get("session_id") or task_id or "", "cwd": os.getcwd(),
               "approvals_bypassed": _bypassed()}
    return _core.respond(payload, _HERE / "record_guard.json")


def register(ctx):
    ctx.register_hook("pre_tool_call", _guard)
