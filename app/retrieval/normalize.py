"""
查询词归一化

评测里最扎眼的一条：取值召回只有 1/3。原因不是索引差，而是**问法和存储值不是同一个词**：
- 用户说"华北地区"，库里存"华北"
- 用户说"第一季度"，库里存"Q1"
- 用户说"广东省"，库里存"广东省"（这条反而要保留原词）

所以取值检索前先做一层确定性的归一化/扩展：去掉区域后缀、补季度编号、补常见同义写法。
这层不依赖大模型，可单测、可解释，比"让模型猜库里有什么值"稳。

注意边界：这里只做**词形**归一化，不做语义扩展（"销售额"→"GMV" 属于语义，交给指标层）。
"""

from __future__ import annotations

import re

REGION_SUFFIXES = ("地区", "区域", "大区", "一带")
QUARTER_CN = {"一": "1", "二": "2", "三": "3", "四": "4"}
QUARTER_PATTERN = re.compile(r"第?([一二三四1-4])季度")


def normalize_terms(term: str) -> list[str]:
    """把一条检索词扩展成若干"库里可能长这样"的写法（含原词）"""

    term = term.strip()
    if not term:
        return []

    variants: list[str] = [term]

    # 区域后缀：华北地区 → 华北
    for suffix in REGION_SUFFIXES:
        if term.endswith(suffix) and len(term) > len(suffix):
            variants.append(term[: -len(suffix)])

    # 季度：第一季度 → Q1；Q1 → 第一季度
    match = QUARTER_PATTERN.search(term)
    if match:
        index = QUARTER_CN.get(match.group(1), match.group(1))
        variants.append(f"Q{index}")
    quarter = re.fullmatch(r"Q([1-4])", term.upper())
    if quarter:
        reverse = {value: key for key, value in QUARTER_CN.items()}
        variants.append(f"第{reverse[quarter.group(1)]}季度")

    # 去重但保持顺序，方便调试时看出"原词在前、扩展词在后"
    return list(dict.fromkeys(variants))


def expand_keywords(terms: list[str], limit: int = 24) -> list[str]:
    """批量归一化，用于取值召回"""

    expanded: list[str] = []
    for term in terms:
        for variant in normalize_terms(term):
            if variant not in expanded:
                expanded.append(variant)
    return expanded[:limit]
