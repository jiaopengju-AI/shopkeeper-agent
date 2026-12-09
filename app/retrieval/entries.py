"""
检索入口构造

一个字段/指标会被拆成"名字 / 描述 / 别名"多个检索入口，这是本项目召回率的主要来源。
把"拆哪些入口"这段纯逻辑单独抽出来，好处是：
1. 构建脚本（写 Qdrant）和评测脚本（算召回）用同一份规则，不会各写一套；
2. 入口构造是纯函数，可以脱离 Qdrant / Embedding 单测。

入口 id 采用确定性 UUID（uuid5），同一条入口重复构建时 id 不变，配合 upsert 就是幂等的；
早期实现用的是 uuid4，重建一次索引就会多出一份重复向量。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.conf.meta_config import MetaConfig

# 用于生成确定性 id 的命名空间；换命名空间等价于"换一代索引"
NAMESPACE = uuid.UUID("6f1d3f4a-5c2b-4f8e-9a77-2b6f1c9d0e11")


@dataclass(frozen=True)
class IndexEntry:
    """一条待向量化的检索入口"""

    owner_id: str  # 字段 id（表名.字段名）或指标名
    entry_type: str  # name / description / alias
    text: str

    @property
    def point_id(self) -> str:
        """确定性 id：同 owner + 同类型 + 同文本 → 同一个 point"""
        return str(uuid.uuid5(NAMESPACE, f"{self.owner_id}|{self.entry_type}|{self.text}"))


def index_entries(owner_id: str, name: str, description: str, aliases: list[str]) -> list[IndexEntry]:
    result = [
        IndexEntry(owner_id=owner_id, entry_type="name", text=name),
        IndexEntry(owner_id=owner_id, entry_type="description", text=description),
    ]
    for alias in aliases:
        if alias:
            result.append(IndexEntry(owner_id=owner_id, entry_type="alias", text=alias))
    return [entry for entry in result if entry.text]


def build_column_entries(config: MetaConfig) -> list[IndexEntry]:
    """字段入口：24 个字段 → 98 条（2 + 50 个别名）"""
    entries: list[IndexEntry] = []
    for table in config.tables or []:
        for column in table.columns:
            entries.extend(
                index_entries(
                    owner_id=f"{table.name}.{column.name}",
                    name=column.name,
                    description=column.description,
                    aliases=list(column.alias),
                )
            )
    return entries


def build_metric_entries(config: MetaConfig) -> list[IndexEntry]:
    """指标入口：2 个指标 → 8 条"""
    entries: list[IndexEntry] = []
    for metric in config.metrics or []:
        entries.extend(
            index_entries(
                owner_id=metric.name,
                name=metric.name,
                description=metric.description,
                aliases=list(metric.alias),
            )
        )
    return entries


def summarize(entries: list[IndexEntry]) -> dict[str, int]:
    """按入口类型统计，构建日志里用"""
    summary: dict[str, int] = {}
    for entry in entries:
        summary[entry.entry_type] = summary.get(entry.entry_type, 0) + 1
    return summary
