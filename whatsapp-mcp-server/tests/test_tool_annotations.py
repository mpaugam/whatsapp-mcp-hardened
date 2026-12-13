"""Tool annotations must agree with what the tools actually do.

Clients use ``readOnlyHint`` to decide which tools may run without asking. A tool that goes through
``guards`` (someone else can see its effect) must never be advertised as read-only, and a tool
advertised as read-only must never reach a guard.
"""

import inspect

import main

WRITE_TOOLS = {
    "send_message",
    "send_reaction",
    "send_file",
    "send_audio_message",
    "mark_messages_read",
    "edit_message",
    "revoke_message",
}
DESTRUCTIVE_TOOLS = {"edit_message", "revoke_message"}


def _tools():
    return {tool.name: tool for tool in main.mcp._tool_manager.list_tools()}


def test_every_tool_is_annotated():
    for name, tool in _tools().items():
        assert tool.annotations is not None, name
        assert tool.annotations.readOnlyHint is not None, name


def test_write_tools_are_exactly_the_guarded_ones():
    for name, tool in _tools().items():
        guarded = "guards.guarded_" in inspect.getsource(tool.fn)
        assert guarded == (name in WRITE_TOOLS), f"{name}: guarded={guarded}"
        assert tool.annotations.readOnlyHint is (name not in WRITE_TOOLS), name


def test_destructive_hint_on_edit_and_revoke_only():
    for name, tool in _tools().items():
        if name in WRITE_TOOLS:
            assert tool.annotations.destructiveHint is (name in DESTRUCTIVE_TOOLS), name
