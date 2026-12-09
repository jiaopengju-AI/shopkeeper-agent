"""
修正失败兜底节点

当"校验 → 修正"循环达到上限仍未通过时，不要再执行任何 SQL：
把最后一次的守卫/数据库错误作为 error 事件推给前端，然后结束。

为什么需要这个节点：如果修正后仍然失败还继续执行，错误 SQL 会真的打到数据库上，
轻则报错刷屏，重则是一条合法但语义错误的查询（例如把"客单价"算成数量）。
"""

from langgraph.runtime import Runtime

from app.agent.context import DataAgentContext
from app.agent.state import DataAgentState
from app.core.log import logger


async def fail_gracefully(state: DataAgentState, runtime: Runtime[DataAgentContext]):
    """修正达到上限：输出错误并结束，不执行 SQL"""

    step = "放弃执行"
    writer = runtime.stream_writer
    writer({"type": "progress", "step": step, "status": "error"})

    reason = state.get("error") or "未知原因"
    attempts = state.get("repair_count", 0)
    message = f"SQL 连续 {attempts} 次修正仍未通过校验：{reason}"
    logger.info(message)

    writer({"type": "error", "message": message})
    return {}
