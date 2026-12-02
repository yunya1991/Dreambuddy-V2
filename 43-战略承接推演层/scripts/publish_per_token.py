# -*- coding: utf-8 -*-
"""43 逐币宏观因子发布 CLI（供云端日更流水线调用）。

生成 runtime/strategic_extension_signals.jsonl（及 skipped JSONL），
供 42 适配器按币消费；不修改任何阈值/权重。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from strategic_extension.per_token_pipeline import (  # noqa: E402
    publish_per_token_with_evidence,
)


def main() -> int:
    result = publish_per_token_with_evidence()
    published = int(
        result.get("published")
        or result.get("published_count")
        or len(result.get("signals") or [])
        or 0
    )
    # publish_per_token 的 summary 里 skipped 是数量（int），兼容旧版列表返回
    skipped_raw = result.get("skipped")
    skipped_count = skipped_raw if isinstance(skipped_raw, int) else len(skipped_raw or [])
    print(
        json.dumps(
            {
                "published": published,
                "skipped": skipped_count,
                "by_reason": result.get("by_reason") or {},
                "output": result.get("output_path"),
            },
            ensure_ascii=False,
        )
    )
    return 0 if published > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
