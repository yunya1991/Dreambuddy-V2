# -*- coding: utf-8 -*-
"""前瞻情景估值的可审计输入错误。"""


class ForwardValidationError(ValueError):
    """输入缺失、口径冲突或公式无法复算；消息包含字段路径。"""
