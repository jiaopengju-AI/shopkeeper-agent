import json
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

with patch.dict(os.environ, LLM_API_KEY="offline"):
    from app.agent.graph import graph
    from app.agent.nodes import answerability as gate


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    async def decide(self, mode, output):
        self.events = []
        runtime = SimpleNamespace(stream_writer=self.events.append)
        state = dict(query="问题", metric_infos=[], table_infos=[], date_info={})
        with patch.dict(os.environ, SHOPKEEPER_ANSWERABILITY=mode), patch.object(
            gate, "llm", RunnableLambda(lambda _: output if isinstance(output, str) else json.dumps(output))
        ):
            result = await gate.assess_answerability(state, runtime)
        return result["decision"]["action"]

    async def test_modes(self):
        refund = dict(action="query", metrics=["退款率"], message="")
        self.assertEqual(await self.decide("off", None), "query")
        self.assertEqual(await self.decide("classify", refund), "query")
        self.assertEqual(await self.decide("checked", refund), "unanswerable")
        self.assertIn("退款", self.events[0]["message"])
        self.assertEqual(await self.decide("checked", dict(refund, metrics=["订单数"])), "query")
        self.assertFalse(self.events)

    async def test_clarification(self):
        answer = dict(action="clarify", metrics=[], message="按什么指标？")
        self.assertEqual(await self.decide("checked", answer), "clarify")
        self.assertEqual(self.events, [dict(type="clarify", message=answer["message"])])
        with self.assertRaises(ValidationError):
            await self.decide("checked", {"action": "unexpected"})

    async def test_decision_fences(self):
        block = '```json\n{"action":"query","metrics":[],"message":""}\n```'
        self.assertEqual(await self.decide("classify", block), "query")
        for invalid in ("prefix " + block, block + "\n" + block):
            with self.assertRaises(ValidationError):
                await self.decide("classify", invalid)

    def test_graph(self):
        edges = graph.get_graph().edges
        self.assertEqual({e.target for e in edges if e.source == "assess_answerability"},
                         {"generate_sql", "__end__"})

    def test_catalog(self):
        ddl = (Path(__file__).resolve().parents[1] / "docker/mysql/dw.sql").read_text(encoding="utf8")
        tables = re.findall(r"CREATE TABLE (\w+)\s*\((.*?)\n\);", ddl, re.S)
        actual = {t: " ".join(line.split()[0] for line in body.splitlines() if line.strip())
                  for t, body in tables}
        self.assertEqual(actual, gate.SCHEMA)
