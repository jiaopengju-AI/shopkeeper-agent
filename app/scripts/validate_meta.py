"""
元数据配置校验

动机很直接：元数据错了，下游每一步都会"忠实"地照错口径执行，而且不会报错。
例如 AOV（客单价）的依赖字段被写成 `order_quantity`（数量），整条链路依然能生成合法 SQL、
`EXPLAIN` 也能通过，只是算出来的是"平均购买件数"。

所以把"能静态检查的部分"前移到构建期：
- 结构错误：重复 id、依赖字段不存在 —— 直接失败；
- 语义可疑：金额类指标依赖了非金额字段、别名与字段名冲突 —— 警告，`--strict` 下也失败。

用法：
    .venv/Scripts/python.exe -m app.scripts.validate_meta -c conf/meta_config.yaml
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

from omegaconf import OmegaConf

from app.conf.meta_config import MetaConfig

MONEY_WORDS = ("金额", "成交额", "收入", "客单价", "销售额", "GMV", "AOV")
AMOUNT_WORDS = ("金额", "amount", "收入", "价格", "价")


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def validate(config: MetaConfig) -> Report:
    report = Report()

    table_names: set[str] = set()
    column_ids: dict[str, dict] = {}
    column_names: dict[str, list[str]] = {}

    for table in config.tables or []:
        if table.name in table_names:
            report.add_error(f"表 id 重复：{table.name}")
        table_names.add(table.name)
        if not table.description:
            report.warn(f"表 {table.name} 缺少 description（模型无法理解它的业务含义）")

        seen_columns: set[str] = set()
        for column in table.columns:
            column_id = f"{table.name}.{column.name}"
            if column.name in seen_columns:
                report.add_error(f"字段重复：{column_id}")
            seen_columns.add(column.name)
            column_ids[column_id] = {"role": column.role, "description": column.description or ""}
            column_names.setdefault(column.name, []).append(column_id)

            if column.role not in {"primary_key", "foreign_key", "measure", "dimension"}:
                report.add_error(f"{column_id} 的 role 非法：{column.role}")
            if not column.description:
                report.warn(f"{column_id} 缺少 description")
            if column.sync and column.role in {"primary_key", "foreign_key"}:
                report.warn(f"{column_id} 是键字段却开启了 sync，取值通常没有检索价值")

    for metric in config.metrics or []:
        if not metric.relevant_columns:
            report.add_error(f"指标 {metric.name} 没有依赖字段")
            continue
        for column_id in metric.relevant_columns:
            if column_id not in column_ids:
                report.add_error(f"指标 {metric.name} 依赖了不存在的字段：{column_id}")
                continue
            if column_ids[column_id]["role"] != "measure":
                report.warn(
                    f"指标 {metric.name} 依赖了非度量字段 {column_id}"
                    f"（role={column_ids[column_id]['role']}）"
                )

        # 金额类指标必须依赖金额类字段——这条规则就是为了拦住"客单价算成数量"这类错配
        if any(word in metric.description for word in MONEY_WORDS):
            for column_id in metric.relevant_columns:
                description = column_ids.get(column_id, {}).get("description", "")
                if column_id in column_ids and not any(
                    word.lower() in description.lower() for word in AMOUNT_WORDS
                ):
                    report.warn(
                        f"指标 {metric.name} 看起来是金额类，但依赖字段 {column_id} 的描述是"
                        f"「{description}」，请确认口径"
                    )

        for alias in metric.alias or []:
            hits = column_names.get(alias, [])
            if hits:
                report.warn(f"指标 {metric.name} 的别名「{alias}」与字段名重复：{hits}")

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验元数据配置")
    parser.add_argument("-c", "--config", default="conf/meta_config.yaml")
    parser.add_argument("--strict", action="store_true", help="警告也视为失败")
    args = parser.parse_args(argv)

    from omegaconf import OmegaConf as oc

    config = oc.to_object(oc.merge(oc.structured(MetaConfig), oc.load(Path(args.config))))
    report = validate(config)

    for message in report.errors:
        print(f"[ERROR] {message}")
    for message in report.warnings:
        print(f"[WARN ] {message}")
    print(
        f"tables={len(config.tables or [])} metrics={len(config.metrics or [])} "
        f"errors={len(report.errors)} warnings={len(report.warnings)}"
    )

    if report.errors or (args.strict and report.warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
