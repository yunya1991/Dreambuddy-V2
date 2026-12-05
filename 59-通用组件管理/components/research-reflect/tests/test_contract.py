"""research-reflect 输出契约：golden 样例需满足 data.v1 必填字段。"""

import json
import unittest
from pathlib import Path

GOLDEN = Path(__file__).parent / "golden" / "status.json"
REQUIRED = (
    "skill",
    "version",
    "generated_at",
    "data_date",
    "rows",
    "missing",
    "method_ids",
    "sources",
    "limits",
)


class StatusContractTest(unittest.TestCase):
    def test_golden_covers_data_v1(self):
        payload = json.loads(GOLDEN.read_text(encoding="utf-8"))
        missing = [key for key in REQUIRED if key not in payload]
        self.assertEqual(missing, [], msg="golden 缺少 data.v1 必填字段")
        self.assertEqual(payload["skill"], "research-reflect")
        self.assertIsInstance(payload["rows"], list)
        self.assertTrue(payload["limits"])


if __name__ == "__main__":
    unittest.main()
