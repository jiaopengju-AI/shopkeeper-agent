import unittest

from app.tools.sql_guard import guard_sql
from app.tools.sql_output import unwrap_sql


class SQLTests(unittest.TestCase):
    def test_only_one_complete_block(self):
        block = "```SQL\r\nSELECT 1\r\n```"
        self.assertEqual(unwrap_sql(block), "SELECT 1")
        for raw in ("SELECT 1", "intro " + block, block + "\n" + block, block + " extra"):
            self.assertEqual(unwrap_sql(raw), raw)

    def test_guard_still_applies(self):
        for body in ("DELETE FROM fact_order", "SELECT 1; SELECT 2"):
            self.assertFalse(guard_sql(unwrap_sql(f"```sql\n{body}\n```")).ok)
