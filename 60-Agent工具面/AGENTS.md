# 60-Agent工具面 · Agent 入口

**一句话**：面向 Agent（L2）的统一工具面 / 能力路由指针层。**只做注册与门禁编排，不持实现**。

## 什么时候来这里
- L2 要判断"这个问题该走 L1 还是 L2" → 调 `gate.route(query, l2_enabled, l1_probe)`。
- L2 要找"能快速调用的系统能力/工具/技能" → 读 `registry/agent_tools.yaml`。

## 边界（不要越界）
| 事项 | 归属 |
|---|---|
| JEV 决策裁决实现 | 34-前端应用训练系统（本域只引用） |
| LLM Wiki 本体与生成 | 2-KNOWLEDGE（本域只登记工具卡） |
| MCP 生命周期 | 47-MCP管理系统 |
| 插件加载 | 53-DSH插件模块 |
| 提示词正文 | 57-Agent提示词工程 |
| 组件/技能实现 | 59-通用组件管理 |

## 核心文件
- `domain.yaml`：域声明（layer=cross, chain=cross）
- `registry/agent_tools.yaml`：工具卡指针索引（JEV / LLM Wiki / skills）
- `gate.py`：能力决策门禁（L1 优先，FAIL-OPEN）
- `README.md`：定位与边界说明
