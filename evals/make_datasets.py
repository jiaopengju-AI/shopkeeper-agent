"""生成并校验评测数据集（linking / sql），产物落到 evals/datasets/"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.local_stack import build_sqlite, build_meta, load_meta_config, load_seed_tables

ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "evals" / "datasets"

# gold_columns 只标"语义上必须命中的业务列"，join 键单独统计（它们靠程序补齐，不靠召回）
LINKING = [
    {"id": "L01", "query": "统计华北地区的销售总额", "level": "easy",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["fact_order.order_amount", "dim_region.region_name"],
     "gold_values": [["dim_region.region_name", "华北"]], "gold_metrics": ["GMV"]},
    {"id": "L02", "query": "华东地区的客单价是多少", "level": "medium",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["fact_order.order_amount", "dim_region.region_name"],
     "gold_values": [["dim_region.region_name", "华东"]], "gold_metrics": ["AOV"]},
    {"id": "L03", "query": "最近三个月广东省的订单数量", "level": "medium",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["fact_order.order_quantity", "dim_region.province", "fact_order.date_id"],
     "gold_values": [["dim_region.province", "广东省"]], "gold_metrics": []},
    {"id": "L04", "query": "黄金会员购买了哪些商品", "level": "medium",
     "gold_tables": ["fact_order", "dim_customer", "dim_product"],
     "gold_columns": ["dim_customer.member_level", "dim_product.product_name"],
     "gold_values": [["dim_customer.member_level", "黄金"]], "gold_metrics": []},
    {"id": "L05", "query": "各品牌的 GMV 排名前三", "level": "medium",
     "gold_tables": ["fact_order", "dim_product"],
     "gold_columns": ["dim_product.brand", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": ["GMV"]},
    {"id": "L06", "query": "各省份的销售额", "level": "easy",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["dim_region.province", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L07", "query": "男女客户的平均订单金额", "level": "medium",
     "gold_tables": ["fact_order", "dim_customer"],
     "gold_columns": ["dim_customer.gender", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": ["AOV"]},
    {"id": "L08", "query": "2025年第一季度各品类的销量", "level": "medium",
     "gold_tables": ["fact_order", "dim_product", "dim_date"],
     "gold_columns": ["dim_date.quarter", "dim_product.category", "fact_order.order_quantity"],
     "gold_values": [["dim_date.quarter", "Q1"]], "gold_metrics": []},
    {"id": "L09", "query": "华南地区的客户数", "level": "easy",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["dim_region.region_name", "fact_order.customer_id"],
     "gold_values": [["dim_region.region_name", "华南"]], "gold_metrics": []},
    {"id": "L10", "query": "订单数量最多的商品", "level": "medium",
     "gold_tables": ["fact_order", "dim_product"],
     "gold_columns": ["fact_order.order_quantity", "dim_product.product_name"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L11", "query": "客单价最高的品牌", "level": "hard",
     "gold_tables": ["fact_order", "dim_product"],
     "gold_columns": ["dim_product.brand", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": ["AOV"]},
    {"id": "L12", "query": "各地区订单量占比", "level": "medium",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["dim_region.region_name", "fact_order.order_id"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L13", "query": "哪个省的人均消费最高", "level": "hard",
     "gold_tables": ["fact_order", "dim_region", "dim_customer"],
     "gold_columns": ["dim_region.province", "fact_order.order_amount", "fact_order.customer_id"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L14", "query": "北京地区的 GMV", "level": "medium",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["dim_region.province", "fact_order.order_amount"],
     "gold_values": [["dim_region.province", "北京市"]], "gold_metrics": ["GMV"]},
    {"id": "L15", "query": "黄金会员在华东的消费金额", "level": "hard",
     "gold_tables": ["fact_order", "dim_customer", "dim_region"],
     "gold_columns": ["dim_customer.member_level", "dim_region.region_name", "fact_order.order_amount"],
     "gold_values": [["dim_customer.member_level", "黄金"], ["dim_region.region_name", "华东"]],
     "gold_metrics": []},
    {"id": "L16", "query": "各会员等级的平均订单金额", "level": "medium",
     "gold_tables": ["fact_order", "dim_customer"],
     "gold_columns": ["dim_customer.member_level", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": ["AOV"]},
    {"id": "L17", "query": "每个月的订单数", "level": "easy",
     "gold_tables": ["fact_order", "dim_date"],
     "gold_columns": ["dim_date.month", "fact_order.order_id"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L18", "query": "手机数码品类卖了多少件", "level": "medium",
     "gold_tables": ["fact_order", "dim_product"],
     "gold_columns": ["dim_product.category", "fact_order.order_quantity"],
     "gold_values": [["dim_product.category", "手机数码"]], "gold_metrics": []},
    {"id": "L19", "query": "订单金额大于 1000 元的订单有多少", "level": "easy",
     "gold_tables": ["fact_order"],
     "gold_columns": ["fact_order.order_amount", "fact_order.order_id"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L20", "query": "哪些客户从来没有下过单", "level": "hard",
     "gold_tables": ["dim_customer", "fact_order"],
     "gold_columns": ["dim_customer.customer_id", "fact_order.customer_id"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L21", "query": "华为品牌的销售额", "level": "medium",
     "gold_tables": ["fact_order", "dim_product"],
     "gold_columns": ["dim_product.brand", "fact_order.order_amount"],
     "gold_values": [["dim_product.brand", "华为"]], "gold_metrics": []},
    {"id": "L22", "query": "各省份的客单价", "level": "medium",
     "gold_tables": ["fact_order", "dim_region"],
     "gold_columns": ["dim_region.province", "fact_order.order_amount"],
     "gold_values": [], "gold_metrics": ["AOV"]},
    {"id": "L23", "query": "华东地区各品类的销量", "level": "medium",
     "gold_tables": ["fact_order", "dim_region", "dim_product"],
     "gold_columns": ["dim_region.region_name", "dim_product.category", "fact_order.order_quantity"],
     "gold_values": [["dim_region.region_name", "华东"]], "gold_metrics": []},
    {"id": "L24", "query": "今年的 GMV 是多少", "level": "hard",
     "gold_tables": ["fact_order", "dim_date"],
     "gold_columns": ["fact_order.order_amount", "dim_date.year"],
     "gold_values": [], "gold_metrics": ["GMV"]},
    {"id": "L25", "query": "销售数量是多少", "level": "hard",
     "gold_tables": ["fact_order"],
     "gold_columns": ["fact_order.order_quantity"],
     "gold_values": [], "gold_metrics": []},
    {"id": "L26", "query": "每个地区的会员等级分布", "level": "medium",
     "gold_tables": ["fact_order", "dim_region", "dim_customer"],
     "gold_columns": ["dim_region.region_name", "dim_customer.member_level"],
     "gold_values": [], "gold_metrics": []},
]

# gold SQL 全部在 SQLite 上验证过可执行、非空
SQL_CASES = [
    {"id": "S01", "query": "统计华北地区的销售总额",
     "gold_sql": "SELECT r.region_name AS 地区, SUM(CAST(o.order_amount AS REAL)) AS 销售额 "
                 "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
                 "WHERE r.region_name = '华北' GROUP BY r.region_name"},
    {"id": "S02", "query": "华东地区的客单价是多少",
     "gold_sql": "SELECT ROUND(SUM(CAST(o.order_amount AS REAL)) / COUNT(DISTINCT o.order_id), 2) AS 客单价 "
                 "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
                 "WHERE r.region_name = '华东'"},
    {"id": "S03", "query": "各品类的销量",
     "gold_sql": "SELECT p.category AS 品类, SUM(CAST(o.order_quantity AS INTEGER)) AS 销量 "
                 "FROM fact_order o JOIN dim_product p ON o.product_id = p.product_id "
                 "GROUP BY p.category ORDER BY 销量 DESC"},
    {"id": "S04", "query": "黄金会员的消费总额",
     "gold_sql": "SELECT c.member_level AS 会员等级, SUM(CAST(o.order_amount AS REAL)) AS 消费总额 "
                 "FROM fact_order o JOIN dim_customer c ON o.customer_id = c.customer_id "
                 "WHERE c.member_level = '黄金' GROUP BY c.member_level"},
    {"id": "S05", "query": "每个月的订单数",
     "gold_sql": "SELECT d.month AS 月份, COUNT(DISTINCT o.order_id) AS 订单数 "
                 "FROM fact_order o JOIN dim_date d ON o.date_id = d.date_id "
                 "GROUP BY d.month ORDER BY d.month"},
    {"id": "S06", "query": "订单金额大于 1000 元的订单有多少",
     "gold_sql": "SELECT COUNT(*) AS 订单数 FROM fact_order WHERE CAST(order_amount AS REAL) > 1000"},
    {"id": "S07", "query": "销售额排名前三的品牌",
     "gold_sql": "SELECT p.brand AS 品牌, SUM(CAST(o.order_amount AS REAL)) AS 销售额 "
                 "FROM fact_order o JOIN dim_product p ON o.product_id = p.product_id "
                 "GROUP BY p.brand ORDER BY 销售额 DESC LIMIT 3"},
    {"id": "S08", "query": "各省份的客户数",
     "gold_sql": "SELECT r.province AS 省份, COUNT(DISTINCT o.customer_id) AS 客户数 "
                 "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
                 "GROUP BY r.province"},
    {"id": "S09", "query": "华南地区的订单量",
     "gold_sql": "SELECT SUM(CAST(o.order_quantity AS INTEGER)) AS 销量 "
                 "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
                 "WHERE r.region_name = '华南'"},
    {"id": "S10", "query": "男女客户的平均订单金额",
     "gold_sql": "SELECT c.gender AS 性别, ROUND(AVG(CAST(o.order_amount AS REAL)), 2) AS 平均订单金额 "
                 "FROM fact_order o JOIN dim_customer c ON o.customer_id = c.customer_id "
                 "GROUP BY c.gender"},
]


def main() -> None:
    seed = load_seed_tables()
    config = load_meta_config()
    columns, metrics, _, values = build_meta(config, seed)

    errors: list[str] = []
    value_pairs = {(v.column_id, v.value) for v in values}

    for case in LINKING:
        for column_id in case["gold_columns"]:
            if column_id not in columns:
                errors.append(f"{case['id']}: 未知字段 {column_id}")
        for table in case["gold_tables"]:
            if table not in seed:
                errors.append(f"{case['id']}: 未知表 {table}")
        for metric in case["gold_metrics"]:
            if metric not in metrics:
                errors.append(f"{case['id']}: 未知指标 {metric}")
        for column_id, value in case["gold_values"]:
            if (column_id, value) not in value_pairs:
                errors.append(f"{case['id']}: 取值不存在 {column_id}={value}")
        if not case["gold_columns"]:
            errors.append(f"{case['id']}: gold_columns 为空")

    conn = build_sqlite(seed)
    for case in SQL_CASES:
        try:
            rows = conn.execute(case["gold_sql"]).fetchall()
        except Exception as exc:
            errors.append(f"{case['id']}: gold SQL 执行失败 {exc}")
            continue
        if not rows:
            errors.append(f"{case['id']}: gold SQL 返回空结果")
        case["gold_rows"] = len(rows)

    if errors:
        print("\n".join(errors))
        raise SystemExit(f"数据集校验失败：{len(errors)} 处")

    DATASETS.mkdir(parents=True, exist_ok=True)
    for name, rows in (("linking", LINKING), ("sql", SQL_CASES)):
        path = DATASETS / f"{name}.jsonl"
        path.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {path} ({len(rows)} 条)")

    levels = {}
    for case in LINKING:
        levels[case["level"]] = levels.get(case["level"], 0) + 1
    print("linking 难度分布：", levels)


if __name__ == "__main__":
    main()
