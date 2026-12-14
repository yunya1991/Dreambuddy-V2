# -*- coding: utf-8 -*-
"""force_vector.valuation — BDSM 估值体系 v2 的纯计算与注册表模块。

约束：
  * 不新增 `sys.path.insert`；以包形态导入。
  * 本包只做计算与读注册表，不访问 18/19 生产表。
"""

from __future__ import annotations

__all__ = ["peer_groups"]
