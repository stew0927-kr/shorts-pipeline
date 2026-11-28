"""쇼츠 파이프라인 경량 API 서버 패키지.

import 만으로 FastAPI 가 필요하지 않도록 ``create_app`` 은 지연 import 한다.
MCP 브릿지(``src.mcp_bridge``)는 FastAPI 없이 ``store``/``jobs`` 만 써서 로컬 저장소에 붙는다.
"""

from __future__ import annotations

from typing import Any

__version__ = "0.1.0"

__all__ = ["__version__", "create_app", "ProjectStore", "RenderRunner"]


def create_app(*args: Any, **kwargs: Any):
    """FastAPI 앱을 만든다(``fastapi`` 설치 필요)."""
    from .app import create_app as _create_app

    return _create_app(*args, **kwargs)


def __getattr__(name: str) -> Any:  # pragma: no cover - import 편의용
    if name == "ProjectStore":
        from .store import ProjectStore

        return ProjectStore
    if name == "RenderRunner":
        from .jobs import RenderRunner

        return RenderRunner
    raise AttributeError(name)
