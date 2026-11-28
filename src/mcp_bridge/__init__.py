"""쇼츠 파이프라인 MCP 브릿지.

관제실(Hermes) 에이전트가 쇼츠 프로젝트를 만들고, 씬을 고치고, 렌더를 걸 수 있게 한다.
도구 명세는 ``src.mcp_bridge.tools``, stdio 서버는 ``src.mcp_bridge.server``.
"""

from __future__ import annotations

from .tools import (
    TOOLS,
    TOOL_NAMES,
    BridgeError,
    HttpBackend,
    LocalBackend,
    call_tool,
    get_backend,
    invoke,
    list_tools,
    set_backend,
)

__version__ = "0.1.0"

__all__ = [
    "TOOLS",
    "TOOL_NAMES",
    "BridgeError",
    "HttpBackend",
    "LocalBackend",
    "call_tool",
    "get_backend",
    "invoke",
    "list_tools",
    "set_backend",
    "__version__",
]
