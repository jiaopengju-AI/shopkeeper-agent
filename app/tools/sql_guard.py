"""
SQL 只读守卫

模型生成的 SQL 在执行前必须先过这一层：
1. 只允许单条语句，且必须是 SELECT / UNION / CTE（WITH ... SELECT）；
2. 只允许访问元数据登记过的表；
3. 自动补 LIMIT，避免全表扫描把结果集拉爆；
4. 拒绝 SLEEP / BENCHMARK / LOAD_FILE 这类危险函数和 INTO OUTFILE。

为什么不靠提示词：提示词只是"请求",不是"约束"。`EXPLAIN DELETE ...` 在 MySQL 里是合法的，
所以"用 EXPLAIN 校验"并不能阻止写操作——必须有独立的语法树层面的判定。

为什么用语法树而不是正则：`WITH x AS (...) DELETE`、行内注释、多语句拼接都能绕过
`^select` 这类正则；语法树能看到语句类型和真实表名。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

# 这些函数会拖慢/拖挂数据库，或读取服务器文件
FORBIDDEN_FUNCS = {"sleep", "benchmark", "load_file", "get_lock", "release_lock"}
# 允许的语句类型：查询
ALLOWED_STATEMENTS = (exp.Select, exp.Union)
ALLOWED_DIALECTS = {"mysql", "sqlite", "postgres"}


@dataclass
class GuardResult:
    """守卫结果：ok=False 时 reason 会作为错误信息回流给修复节点"""

    ok: bool
    sql: str = ""
    reason: str = ""
    tables: list[str] = field(default_factory=list)
    limit_applied: int | None = None


def guard_sql(
    sql: str,
    allowed_tables: set[str] | None = None,
    max_rows: int = 1000,
    dialect: str = "mysql",
) -> GuardResult:
    """校验并规范化一条待执行 SQL"""

    if not sql or not sql.strip():
        return GuardResult(ok=False, reason="SQL_GUARD: 空 SQL")

    read_dialect = dialect if dialect in ALLOWED_DIALECTS else "mysql"

    try:
        statements = [s for s in sqlglot.parse(sql, read=read_dialect) if s is not None]
    except Exception as exc:  # 语法错误交给 EXPLAIN 报得更准，这里只兜住解析崩溃
        return GuardResult(ok=False, reason=f"SQL_GUARD: 解析失败: {exc}")

    if len(statements) != 1:
        return GuardResult(ok=False, reason=f"SQL_GUARD: 只允许单条 SQL，收到 {len(statements)} 条")

    statement = statements[0]
    if not isinstance(statement, ALLOWED_STATEMENTS):
        return GuardResult(ok=False, reason=f"SQL_GUARD: 只允许查询语句，收到 {type(statement).__name__}")

    # INTO OUTFILE / INTO DUMPFILE：把数据写到服务器磁盘
    if statement.args.get("into") is not None:
        return GuardResult(ok=False, reason="SQL_GUARD: 禁止 SELECT ... INTO")

    # CTE 别名（WITH t AS ...）不是真实表，不能拿去做白名单校验
    cte_names = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
    tables = sorted(
        {
            table.name
            for table in statement.find_all(exp.Table)
            if table.name and table.name.lower() not in cte_names
        }
    )
    if allowed_tables is not None:
        allowed_lower = {name.lower() for name in allowed_tables}
        unknown = [name for name in tables if name.lower() not in allowed_lower]
        if unknown:
            return GuardResult(ok=False, reason=f"SQL_GUARD: 未登记的表 {unknown}")

    for func in statement.find_all(exp.Func):
        # 普通函数用 sql_name()；SLEEP()/LOAD_FILE() 这类会被解析成 Anonymous，
        # 其 sql_name() 返回 "ANONYMOUS"，真实函数名在 .name 上，所以两个都看
        names = {
            (func.sql_name() or "").lower(),
            (getattr(func, "name", "") or "").lower(),
        }
        hit = names & FORBIDDEN_FUNCS
        if hit:
            return GuardResult(ok=False, reason=f"SQL_GUARD: 禁止调用函数 {sorted(hit)[0]}")

    limit_applied = None
    if statement.args.get("limit") is None:
        statement = statement.limit(max_rows)
        limit_applied = max_rows

    return GuardResult(
        ok=True,
        sql=statement.sql(dialect=read_dialect),
        tables=tables,
        limit_applied=limit_applied,
    )
