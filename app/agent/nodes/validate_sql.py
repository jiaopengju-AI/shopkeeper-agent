"""
SQL 校验节点

负责在真正执行查询前，用数据库解析一次生成的 SQ
校验结果不在这里决定流程走向，而是通过 state["error"] 交给 graph.py 的条件边判断
"""

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.state import DataAgentState
from app.conf.app_config import app_config
from app.core.log import logger
from app.tools.sql_guard import guard_sql
from app.repositories.mysql.dw.dw_mysql_repository import DWMySQLRepository


async def validate_sql(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    """校验 SQL，并返回 error 字段控制后续条件分支"""

    writer = runtime.stream_writer
    step = "校验SQL"
    writer({"type": "progress", "step": step, "status": "running"})

    try:
        # 读取 generate_sql 或 correct_sql 写入状态的候选 SQL
        sql = state["sql"]

        # SQL 可用性必须交给真实数仓判断，这里从运行时上下文取 DW Repository
        dw_mysql_repository: DWMySQLRepository = runtime.context["dw_mysql_repository"]

        # ① 语法树守卫：只读、单条、强制 LIMIT、拒危险函数
        #    放在 EXPLAIN 之前，是因为 EXPLAIN 对 DELETE/UPDATE 同样合法，挡不住写操作
        #
        # 这里刻意不传"本次召回到的表"做白名单：召回漏一张表时，硬拒绝会把问题
        # 变成"修成另一条查询"（静默答错）。表是否合法交给数据库判定（未知表 EXPLAIN 直接报错），
        # 候选表范围作为软约束写在提示词里。
        db_info = state.get("db_info") or {}
        guard = guard_sql(
            sql,
            allowed_tables=None,
            max_rows=app_config.sql.max_rows,
            dialect=db_info.get("dialect", "mysql"),
        )
        if not guard.ok:
            logger.info(f"SQL 守卫拦截：{guard.reason}")
            writer({"type": "progress", "step": step, "status": "success"})
            return {"error": guard.reason, "sql": sql}

        try:
            # validate 内部使用 explain <sql>，只关心数据库能否成功解析这条 SQL
            await dw_mysql_repository.validate(guard.sql)
            writer({"type": "progress", "step": step, "status": "success"})
            logger.info(f"SQL语法正确（补 LIMIT: {guard.limit_applied}）")
            return {"error": None, "sql": guard.sql}
        except Exception as e:
            # 不抛出异常中断图执行，而是把错误写入状态，供条件分支进入 correct_sql
            logger.info(f"SQL语法错误：{str(e)}")
            writer({"type": "progress", "step": step, "status": "success"})
            return {"error": str(e), "sql": guard.sql}

    except Exception as e:
        logger.error(f"{step} failed: {e}")
        writer({"type": "progress", "step": step, "status": "error"})
        raise
