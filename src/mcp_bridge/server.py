"""표준입출력 MCP 서버 (JSON-RPC 2.0, 한 줄에 메시지 하나).

관제실/Hermes 에 MCP 서버로 등록해서 쓴다.

    {
      "mcpServers": {
        "shorts": {
          "command": "python",
          "args": ["-m", "src.mcp_bridge"],
          "env": {"SHORTS_PROJECTS_DIR": "/path/to/shorts-pipeline/projects"}
        }
      }
    }

지원 메서드: ``initialize``, ``notifications/initialized``, ``ping``, ``tools/list``, ``tools/call``.
프로토콜 메시지는 stdout 으로만 나가고, 로그는 stderr 로 보낸다.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, TextIO

from . import __version__
from .tools import TOOL_NAMES, call_tool, list_tools

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "shorts-pipeline-bridge"


def handle(request: Any) -> dict[str, Any] | None:
    """요청 하나를 처리해 응답을 돌려준다(알림이면 None)."""
    if not isinstance(request, dict):
        return _error(None, -32600, "요청은 JSON 객체여야 합니다.")

    method = request.get("method")
    request_id = request.get("id")
    params = request.get("params") or {}
    is_notification = "id" not in request

    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
        }
        return None if is_notification else _result(request_id, result)

    if method in ("notifications/initialized", "initialized"):
        return None

    if method == "ping":
        return None if is_notification else _result(request_id, {})

    if method == "tools/list":
        return None if is_notification else _result(request_id, {"tools": list_tools()})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not name:
            return _error(request_id, -32602, "params.name 이 필요합니다.")
        return None if is_notification else _result(request_id, call_tool(name, arguments))

    return _error(request_id, -32601, f"지원하지 않는 메서드입니다: {method}")


def serve(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """메인 루프. 줄 단위로 요청을 읽고 응답을 쓴다."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            _write(stdout, _error(None, -32700, f"JSON 파싱 오류: {exc}"))
            continue
        try:
            response = handle(request)
        except Exception as exc:  # noqa: BLE001 - 서버가 죽지 않게
            _write(stdout, _error(request.get("id") if isinstance(request, dict) else None, -32603, str(exc)))
            continue
        if response is not None:
            _write(stdout, response)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.mcp_bridge", description="쇼츠 파이프라인 MCP 브릿지(stdio)")
    parser.add_argument("--list", action="store_true", help="도구 이름만 출력하고 종료")
    parser.add_argument("--version", action="version", version=f"shorts-pipeline-bridge {__version__}")
    args = parser.parse_args(argv)
    if args.list:
        for name in TOOL_NAMES:
            print(name)
        return 0
    return serve()


def _result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _write(stdout: TextIO, payload: dict[str, Any]) -> None:
    stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stdout.flush()
