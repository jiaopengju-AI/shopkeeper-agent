"""
请求级 trace

一次问数生成一个 run_id，把"哪个节点、什么时候开始、耗时多少、产出多少"逐条落成 JSONL。
目的很具体：线上被问"这次为什么慢/为什么错了"时，能按 run_id 回放，而不是翻散落的日志。

设计取舍：
- 只记结构化事实（时间、节点、状态、规模），不记完整 prompt——避免把用户数据和大段上下文写盘；
- 写文件失败不影响主流程（trace 是旁路）；
- 按天切文件，避免单文件无限增长。
"""

from __future__ import annotations

import json
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from app.conf.app_config import app_config

run_id_var: ContextVar[str] = ContextVar("run_id", default="-")


class Tracer:
    """极简 JSONL tracer：start_run / event / finish"""

    def __init__(self, directory: str, enable: bool = True):
        self.directory = Path(directory)
        self.enable = enable
        self._started: dict[str, float] = {}

    def start_run(self, query: str) -> str:
        if not self.enable:
            return "-"
        run_id = uuid.uuid4().hex[:12]
        run_id_var.set(run_id)
        self._started[run_id] = time.perf_counter()
        self._write({"event": "run_start", "run_id": run_id, "query": query})
        return run_id

    def event(self, run_id: str, name: str, **fields: Any) -> None:
        if not self.enable or run_id == "-":
            return
        payload = {"event": name, "run_id": run_id, **fields}
        self._write(payload)

    def finish(self, run_id: str, status: str, **fields: Any) -> None:
        if not self.enable or run_id == "-":
            return
        started = self._started.pop(run_id, None)
        elapsed = round((time.perf_counter() - started) * 1000, 1) if started else None
        self._write(
            {"event": "run_end", "run_id": run_id, "status": status, "elapsed_ms": elapsed, **fields}
        )

    def _write(self, payload: dict[str, Any]) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / f"trace-{time.strftime('%Y%m%d')}.jsonl"
            payload = {"ts": time.time(), **payload}
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
        except Exception:  # trace 是旁路，写失败不能影响问数主流程
            pass


tracer = Tracer(app_config.trace.path, enable=app_config.trace.enable)
