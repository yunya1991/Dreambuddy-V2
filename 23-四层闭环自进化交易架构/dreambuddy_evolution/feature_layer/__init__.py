"""八维特征层：FeatureDefinition / MaterializedFeature / VisualProjection 三层分离。

首期（SPEC §7）：raw / 结构·动态·统计锚 / 偏离的只读物化与投影；不接训练。
子模块按需导入，保持 torch-free。
"""

__version__ = "0.1.0"
