"""cycle-assessment-provider 组件测试。

覆盖 SPEC v15-risk-observability-chain §7.2/§7.3：
- 合法 allow/block/gate-only 源的契约转换与字段保留；
- 缺失 / 过期 / 非法源的 unavailable envelope（原因码 + 细节码）；
- 原子写、0644 权限、父目录创建、CLI check-only 不写盘；
- 环境变量与 HOME 默认路径解析（不依赖真实部署用户目录）。

测试通过 importlib 按路径加载脚本，不向模块搜索路径插入目录（护栏 B-003）。
同时兼容 ``python3 -m pytest`` 与 59 域 Makefile 的 ``unittest discover``。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, mock
from unittest import main as unittest_main

COMPONENT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = COMPONENT_ROOT / "skill" / "scripts" / "cycle_assessment_publisher.py"
CONTRACTS_DIR = COMPONENT_ROOT / "contracts"
EXAMPLE_PATH = COMPONENT_ROOT / "examples" / "cycle_assessment_source.example.json"
INSTALL_SCRIPT = COMPONENT_ROOT / "deploy" / "install_cycle_provider_timer.sh"

HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS
# 固定时钟：2027-01-02T00:40:00Z（与 SPEC 日期一致）
NOW_MS = 1_798_850_400_000
GENERATED_MS = NOW_MS - 2 * HOUR_MS


def load_publisher():
    spec = importlib.util.spec_from_file_location(
        "dreambuddy_cycle_assessment_publisher_under_test", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


publisher = load_publisher()


def make_source_payload(**overrides) -> dict:
    payload = {
        "schema": "cycle_assessment_source.v1",
        "source": "6t_review_test",
        "generated_at_ms": GENERATED_MS,
        "asset_classes": ["crypto"],
        "martin_open_allowed": True,
        "gate_reason": "CYCLE_TEST_ALLOW",
        "directions": ["LONG"],
        "cycle_high": 100000,
        "cycle_high_ts": NOW_MS - 10 * DAY_MS,
        "cycle_low": 60000,
        "cycle_low_ts": NOW_MS - 40 * DAY_MS,
        "phase": "markup",
        "evidence": [{"type": "review_note", "detail": "example evidence"}],
        "ttl_hours": 72,
    }
    payload.update(overrides)
    return payload


class PublisherTestBase(TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._temp_dir.name)

    def tearDown(self):
        self._temp_dir.cleanup()

    def write_source(self, payload, name: str = "cycle_source.json") -> Path:
        path = self.tmp / name
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def evaluate(self, path: Path, **kwargs):
        kwargs.setdefault("now_ms", NOW_MS)
        kwargs.setdefault("asset_classes", ["crypto"])
        return publisher.evaluate_source_file(path, **kwargs)

    @staticmethod
    def run_cli(argv, **kwargs):
        # CLI 会把 envelope 打到 stdout；测试中吞掉，避免 unittest 输出噪声。
        with contextlib.redirect_stdout(io.StringIO()):
            return publisher.main(argv, **kwargs)


class ValidSourceTest(PublisherTestBase):
    def test_allow_source_maps_to_allowed_envelope(self):
        source_path = self.write_source(make_source_payload())

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["schema"], "cycle_assessment.v1")
        self.assertEqual(envelope["source"], "6t_review_test")
        self.assertEqual(envelope["gate_status"], "allowed")
        self.assertIs(envelope["martin_open_allowed"], True)
        self.assertEqual(envelope["reason_codes"], ["CYCLE_TEST_ALLOW"])
        self.assertEqual(envelope["gate_reason"], "CYCLE_TEST_ALLOW")

        # 评估时间保留源时间；valid_until 按源 ttl_hours=72 计算。
        self.assertEqual(envelope["generated_at_ms"], GENERATED_MS)
        self.assertEqual(envelope["assessment_as_of_ms"], GENERATED_MS)
        self.assertEqual(envelope["valid_until_ms"], GENERATED_MS + 72 * HOUR_MS)
        self.assertEqual(envelope["ttl_hours"], 72)

        self.assertEqual(envelope["covered_asset_classes"], ["crypto"])
        self.assertEqual(envelope["directions"], ["LONG"])
        self.assertEqual(envelope["cycle_high"], 100000)
        self.assertEqual(envelope["cycle_low"], 60000)
        self.assertIsInstance(envelope["cycle_high"], int)
        self.assertEqual(envelope["cycle_high_ts"], NOW_MS - 10 * DAY_MS)
        self.assertEqual(envelope["cycle_low_ts"], NOW_MS - 40 * DAY_MS)
        self.assertEqual(envelope["phase"], "markup")
        self.assertEqual(
            envelope["evidence"],
            [{"type": "review_note", "detail": "example evidence"}],
        )

    def test_block_source_maps_to_blocked_envelope(self):
        source_path = self.write_source(
            make_source_payload(
                martin_open_allowed=False,
                gate_reason="CYCLE_DISTRIBUTION_TOP",
                directions=["LONG"],
            )
        )

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "blocked")
        self.assertIs(envelope["martin_open_allowed"], False)
        self.assertEqual(envelope["reason_codes"], ["CYCLE_DISTRIBUTION_TOP"])
        self.assertEqual(envelope["gate_reason"], "CYCLE_DISTRIBUTION_TOP")

    def test_missing_gate_reason_uses_default_status_code(self):
        cases = [
            (True, "allowed", "CYCLE_GATE_ALLOWED"),
            (False, "blocked", "CYCLE_GATE_BLOCKED"),
        ]
        for allowed, status, code in cases:
            with self.subTest(allowed=allowed):
                source_path = self.write_source(
                    make_source_payload(
                        martin_open_allowed=allowed,
                        gate_reason=None,
                    ),
                    name=f"gate-{allowed}.json",
                )

                envelope = self.evaluate(source_path)

                self.assertEqual(envelope["gate_status"], status)
                self.assertEqual(envelope["reason_codes"], [code])
                self.assertIsNone(envelope["gate_reason"])

    def test_gate_only_source_without_high_low_is_valid(self):
        payload = make_source_payload(
            cycle_high=None,
            cycle_low=None,
            cycle_high_ts=None,
            cycle_low_ts=None,
            phase="gate_only",
        )
        source_path = self.write_source(payload)

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "allowed")
        for key in ("cycle_high", "cycle_low", "cycle_high_ts", "cycle_low_ts"):
            self.assertIsNone(envelope[key])
        self.assertEqual(envelope["phase"], "gate_only")

    def test_source_asset_classes_mapped_to_covered(self):
        source_path = self.write_source(make_source_payload(asset_classes=["Crypto", "US_Stock"]))

        envelope = self.evaluate(source_path, asset_classes=["crypto"])

        self.assertEqual(envelope["covered_asset_classes"], ["crypto", "us_stock"])

    def test_cli_asset_classes_used_when_source_omits_field(self):
        payload = make_source_payload()
        del payload["asset_classes"]
        source_path = self.write_source(payload)

        envelope = self.evaluate(source_path, asset_classes=["crypto", "defi"])

        self.assertEqual(envelope["covered_asset_classes"], ["crypto", "defi"])

    def test_generated_at_iso_string_is_supported(self):
        payload = make_source_payload()
        del payload["generated_at_ms"]
        payload["generated_at"] = "2027-01-01T00:40:00Z"
        source_path = self.write_source(payload)

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "allowed")
        expected_ms = 1_798_764_000_000
        self.assertEqual(envelope["generated_at_ms"], expected_ms)
        self.assertEqual(envelope["assessment_as_of_ms"], expected_ms)


class UnavailableSourceTest(PublisherTestBase):
    def test_missing_source_unavailable_envelope(self):
        missing = self.tmp / "does-not-exist.json"

        envelope = self.evaluate(missing)

        self.assertEqual(envelope["schema"], "cycle_assessment.v1")
        self.assertEqual(envelope["source"], publisher.PROVIDER_SOURCE)
        self.assertEqual(envelope["gate_status"], "unavailable")
        self.assertIsNone(envelope["martin_open_allowed"])
        self.assertEqual(envelope["reason_codes"][0], "CYCLE_SOURCE_MISSING")
        self.assertIn("CYCLE_SOURCE_FILE_NOT_FOUND", envelope["reason_codes"])

        # 时间口径：发布器当前时间 + 1h 短有效期；assessment 为空。
        self.assertEqual(envelope["generated_at_ms"], NOW_MS)
        self.assertIsNone(envelope["assessment_as_of_ms"])
        self.assertEqual(envelope["valid_until_ms"], NOW_MS + HOUR_MS)
        self.assertEqual(envelope["ttl_hours"], 1)
        self.assertEqual(envelope["covered_asset_classes"], ["crypto"])

        # 不得保留/伪造牛熊结论与点位。
        self.assertIsNone(envelope["gate_reason"])
        self.assertEqual(envelope["directions"], [])
        for key in ("cycle_high", "cycle_low", "cycle_high_ts", "cycle_low_ts"):
            self.assertIsNone(envelope[key])
        self.assertIsNone(envelope["phase"])
        self.assertEqual(envelope["evidence"], [])

    def test_expired_source_unavailable_envelope(self):
        expired_generated = NOW_MS - (72 + 1) * HOUR_MS
        source_path = self.write_source(make_source_payload(generated_at_ms=expired_generated))

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "unavailable")
        self.assertIsNone(envelope["martin_open_allowed"])
        self.assertEqual(envelope["reason_codes"][0], "CYCLE_SOURCE_EXPIRED")
        self.assertIn("CYCLE_SOURCE_TTL_EXPIRED", envelope["reason_codes"])
        self.assertIsNone(envelope["assessment_as_of_ms"])
        self.assertEqual(envelope["valid_until_ms"], NOW_MS + HOUR_MS)
        self.assertEqual(envelope["ttl_hours"], 1)
        self.assertIsNone(envelope["cycle_high"])

    def test_ttl_override_can_extend_freshness_window(self):
        generated = NOW_MS - 80 * HOUR_MS
        source_path = self.write_source(make_source_payload(generated_at_ms=generated))

        expired = self.evaluate(source_path)
        self.assertEqual(expired["gate_status"], "unavailable")

        accepted = self.evaluate(source_path, ttl_hours_override=100)
        self.assertEqual(accepted["gate_status"], "allowed")
        self.assertEqual(accepted["ttl_hours"], 100)
        self.assertEqual(accepted["valid_until_ms"], generated + 100 * HOUR_MS)

    def test_invalid_fields_produce_detail_codes(self):
        cases = [
            (
                {"cycle_high": 50000, "cycle_low": 60000},
                "CYCLE_SOURCE_INVALID_HIGH_LOW",
            ),
            (
                {"cycle_high": 0, "cycle_low": 60000},
                "CYCLE_SOURCE_INVALID_HIGH_LOW",
            ),
            (
                {"martin_open_allowed": "yes"},
                "CYCLE_SOURCE_INVALID_BOOL",
            ),
            (
                {"martin_open_allowed": 1},
                "CYCLE_SOURCE_INVALID_BOOL",
            ),
            (
                {"schema": "cycle_assessment.v1"},
                "CYCLE_SOURCE_INVALID_SCHEMA",
            ),
            (
                {"generated_at_ms": "not-a-time"},
                "CYCLE_SOURCE_INVALID_TIME",
            ),
            (
                {"cycle_high_ts": None},
                "CYCLE_SOURCE_INVALID_TS",
            ),
            (
                {"directions": "LONG"},
                "CYCLE_SOURCE_INVALID_DIRECTIONS",
            ),
            (
                {"asset_classes": "crypto"},
                "CYCLE_SOURCE_INVALID_ASSET_CLASSES",
            ),
            (
                {"ttl_hours": -3},
                "CYCLE_SOURCE_INVALID_TTL",
            ),
        ]
        for mutate, detail_code in cases:
            with self.subTest(detail_code=detail_code):
                source_path = self.write_source(
                    make_source_payload(**mutate),
                    name=f"invalid-{detail_code}.json",
                )

                envelope = self.evaluate(source_path)

                self.assertEqual(envelope["gate_status"], "unavailable")
                self.assertIsNone(envelope["martin_open_allowed"])
                self.assertEqual(envelope["reason_codes"][0], "CYCLE_SOURCE_INVALID")
                self.assertIn(detail_code, envelope["reason_codes"])
                # 非法源不透传点位结论。
                self.assertIsNone(envelope["cycle_high"])
                self.assertIsNone(envelope["cycle_low"])

    def test_partial_cycle_points_are_invalid(self):
        payload = make_source_payload(cycle_low=None, cycle_low_ts=None)
        source_path = self.write_source(payload)

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "unavailable")
        self.assertIn("CYCLE_SOURCE_INVALID_HIGH_LOW", envelope["reason_codes"])

    def test_malformed_json_is_invalid(self):
        source_path = self.write_source("{not valid json")

        envelope = self.evaluate(source_path)

        self.assertEqual(envelope["gate_status"], "unavailable")
        self.assertEqual(envelope["reason_codes"][0], "CYCLE_SOURCE_INVALID")
        self.assertIn("CYCLE_SOURCE_INVALID_JSON", envelope["reason_codes"])

    def test_unreadable_source_uses_missing_primary(self):
        directory_source = self.tmp / "source-dir"
        directory_source.mkdir()

        envelope = self.evaluate(directory_source)

        self.assertEqual(envelope["gate_status"], "unavailable")
        self.assertEqual(envelope["reason_codes"][0], "CYCLE_SOURCE_MISSING")
        self.assertIn("CYCLE_SOURCE_UNREADABLE", envelope["reason_codes"])


class CliAndAtomicWriteTest(PublisherTestBase):
    def test_cli_writes_parseable_atomic_json_with_0644(self):
        source_path = self.write_source(make_source_payload())
        output_path = self.tmp / "nested" / "cycle_assessment.json"

        rc = self.run_cli(
            [
                "--source",
                str(source_path),
                "--output",
                str(output_path),
                "--asset-classes",
                "crypto",
            ],
            now_ms=NOW_MS,
        )

        self.assertEqual(rc, 0)
        parsed = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["gate_status"], "allowed")

        mode = stat.S_IMODE(output_path.stat().st_mode)
        self.assertEqual(mode, 0o644)

        leftovers = [
            p.name for p in output_path.parent.iterdir() if p.name.startswith(".cycle_assessment.")
        ]
        self.assertEqual(leftovers, [])

    def test_cli_missing_source_still_writes_unavailable(self):
        output_path = self.tmp / "cycle_assessment.json"

        rc = self.run_cli(
            [
                "--source",
                str(self.tmp / "missing.json"),
                "--output",
                str(output_path),
            ],
            now_ms=NOW_MS,
        )

        self.assertEqual(rc, 0)
        parsed = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["gate_status"], "unavailable")
        self.assertEqual(parsed["reason_codes"][0], "CYCLE_SOURCE_MISSING")
        self.assertEqual(stat.S_IMODE(output_path.stat().st_mode), 0o644)

    def test_cli_check_only_does_not_write_or_create_dir(self):
        source_path = self.write_source(make_source_payload())
        output_path = self.tmp / "nested" / "should-not-exist.json"

        rc = self.run_cli(
            [
                "--source",
                str(source_path),
                "--output",
                str(output_path),
                "--check-only",
            ],
            now_ms=NOW_MS,
        )

        self.assertEqual(rc, 0)
        self.assertFalse(output_path.exists())
        self.assertFalse(output_path.parent.exists())

    def test_cli_check_only_missing_source_does_not_write(self):
        output_path = self.tmp / "nested" / "should-not-exist.json"

        rc = self.run_cli(
            [
                "--source",
                str(self.tmp / "missing.json"),
                "--output",
                str(output_path),
                "--check-only",
            ],
            now_ms=NOW_MS,
        )

        # check-only 是完整运行的干跑：unavailable 是评估结论而非进程失败。
        self.assertEqual(rc, 0)
        self.assertFalse(output_path.exists())
        self.assertFalse(output_path.parent.exists())

    def test_env_vars_provide_default_paths(self):
        source_path = self.write_source(make_source_payload())
        output_path = self.tmp / "from-env" / "out.json"

        env_patch = mock.patch.dict(
            os.environ,
            {
                "CYCLE_SOURCE_FILE": str(source_path),
                "CYCLE_OUTPUT_FILE": str(output_path),
            },
        )
        with env_patch:
            rc = self.run_cli([], now_ms=NOW_MS)

        self.assertEqual(rc, 0)
        payload = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["gate_status"], "allowed")

    def test_home_default_paths_do_not_depend_on_real_deploy_user(self):
        fake_home = self.tmp / "fakehome"
        source_path = (
            fake_home / ".dreambuddy" / "cycle-assessment" / "source" / "crypto_cycle_source.json"
        )
        source_path.parent.mkdir(parents=True)
        source_path.write_text(json.dumps(make_source_payload()), encoding="utf-8")
        output_path = (
            fake_home / "dreambuddy" / "14-V15经典马丁策略" / "data" / "cycle_assessment.json"
        )

        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}, clear=False):
            os.environ.pop("CYCLE_SOURCE_FILE", None)
            os.environ.pop("CYCLE_OUTPUT_FILE", None)
            rc = self.run_cli([], now_ms=NOW_MS)

        self.assertEqual(rc, 0)
        payload = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], "cycle_assessment.v1")

    def test_ttl_override_cli_flag(self):
        generated = NOW_MS - 10 * HOUR_MS
        source_path = self.write_source(make_source_payload(generated_at_ms=generated, ttl_hours=1))
        output_path = self.tmp / "out.json"

        rc = self.run_cli(
            [
                "--source",
                str(source_path),
                "--output",
                str(output_path),
                "--ttl-hours-override",
                "72",
            ],
            now_ms=NOW_MS,
        )

        self.assertEqual(rc, 0)
        payload = json.loads(output_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["gate_status"], "allowed")
        self.assertEqual(payload["ttl_hours"], 72)


class ContractFilesTest(PublisherTestBase):
    def test_contract_schemas_and_example_envelopes(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema 未安装；跳过契约 schema 校验")

        source_schema = json.loads(
            (CONTRACTS_DIR / "cycle_assessment_source.v1.json").read_text("utf-8")
        )
        output_schema = json.loads((CONTRACTS_DIR / "cycle_assessment.v1.json").read_text("utf-8"))

        self.assertEqual(source_schema["$id"], "cycle_assessment_source.v1.json")
        self.assertEqual(output_schema["$id"], "cycle_assessment.v1.json")
        jsonschema.Draft7Validator.check_schema(source_schema)
        jsonschema.Draft7Validator.check_schema(output_schema)

        example = json.loads(EXAMPLE_PATH.read_text("utf-8"))
        jsonschema.validate(example, source_schema)

        allowed_path = self.write_source(example, name="example.json")
        allowed = self.evaluate(allowed_path)

        blocked_path = self.write_source(
            {**example, "martin_open_allowed": False}, name="blocked.json"
        )
        blocked = self.evaluate(blocked_path)

        missing = self.evaluate(self.tmp / "missing.json")

        for envelope in (allowed, blocked, missing):
            jsonschema.validate(envelope, output_schema)


class InstallTimerScriptTest(TestCase):
    def test_install_script_contains_required_settings_and_bash_syntax(self):
        script = INSTALL_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("dreambuddy-cycle-assessment-provider.service", script)
        self.assertIn("dreambuddy-cycle-assessment-provider.timer", script)
        self.assertIn("00:40:00 UTC", script)
        self.assertIn("Persistent=true", script)
        self.assertIn("RandomizedDelaySec=3min", script)
        self.assertIn("User=luke", script)
        self.assertIn("EnvironmentFile=-", script)
        self.assertIn(".v15-trader.env", script)
        self.assertIn("venv-trading/bin/python", script)
        self.assertIn("cycle_assessment_publisher.py", script)
        self.assertIn("systemctl daemon-reload", script)
        self.assertIn("enable --now", script)

        bash = shutil.which("bash")
        if bash:
            result = subprocess.run(
                [bash, "-n", str(INSTALL_SCRIPT)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest_main(verbosity=2)
