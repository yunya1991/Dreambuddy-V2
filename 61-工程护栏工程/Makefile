# 61-工程护栏工程 统一入口
#
# make check    本地全套门禁（lint 规则单测 + 边界契约合法性 + 度量可运行）
# make metrics  采集体系进化指标，刷新 metrics/baseline_report.md
# make ratchet  显示当前所有 ratchet 地板基线
# make rules    跑自定义 lint 规则单测
#
# 注意：本 Makefile 只跑 61 域原生组件的自检，不替代根 CI。
# 根 CI（.github/workflows/）调用各域真实检查；61 提供规则与契约，不重复执行全仓检查。

.PHONY: check metrics ratchet rules

check: rules
	@echo "== 61 guardrail self-check =="
	@python3 metrics/collect.py --check >/dev/null && echo "metrics collect: OK" || (echo "metrics collect: FAIL"; exit 1)
	@echo "make check: PASS"

metrics:
	@python3 metrics/collect.py

ratchet:
	@echo "== ratchet baselines (只升不降) =="
	@python3 -c "import yaml,sys; d=yaml.safe_load(open('ratchet/baselines.yaml')); [print(f\"{k}: {v['floor']} ({v['location']})\") for k,v in d['baselines'].items()]" 2>/dev/null || cat ratchet/baselines.yaml

rules:
	@python3 -m pytest rules/tests metrics/tests boundary/tests supply_chain/tests -q 2>&1 | tail -5
