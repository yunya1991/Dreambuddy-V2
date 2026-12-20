"""密码学/量子安全新闻方向先验回归测试（2026-12-20）。

缺陷背景：finbert-tone-chinese 把「以太坊计划 2027 年推进后量子升级，用户无需
转移资产即可切换抗量子密钥」判为 -0.98 利空——模型是财报语调分类器，正文里的
迁移风险提示句（操作风险/配置失误/不要急于迁移）使其饱和输出 Negative 0.99。
本测试锁定：标题立场明确的密码学事件由确定性先验给出方向，正文风险提示不翻向；
混合语义仍交回模型，不被白名单粗暴覆盖。
"""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_ENGINE_PATH = Path(__file__).resolve().parent.parent / "engines" / "sentiment_engine.py"
_spec = importlib.util.spec_from_file_location("sentiment_engine_under_test", _ENGINE_PATH)
_engine_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_engine_mod)

SentimentEngine = _engine_mod.SentimentEngine
cryptography_event_prior = _engine_mod.cryptography_event_prior

ZH_MODEL_ID = "yiyanghkust/finbert-tone-chinese"

ETH_TITLE = "以太坊计划2027年推进后量子升级，用户有望无需转移资产即可切换抗量子密钥"
ETH_BODY = (
    "Odaily星球日报讯 以太坊计划在 2027 年推进两项账户升级，使升级后的钱包能够永久停用旧密钥、"
    "切换至抗量子签名机制，用户有望无需转移资产即可完成后量子安全迁移。"
    "以太坊研究员 Derek Chiang 提醒，目前用户自行迁移至抗量子钱包仍存在操作风险，"
    "例如可能因配置失误而永久失去账户访问权限，相关风险甚至可能高于现有 ECDSA 加密机制"
    "遭受攻击的风险，因此建议大多数用户等待官方账户升级方案。"
)


class FakePipe:
    """模拟 transformers pipeline；记录是否被调用，以断言先验是否短路模型。"""

    def __init__(self, label: str, score: float = 0.99):
        self.label = label
        self.confidence = score
        self.calls = []
        self.model = SimpleNamespace(
            config=SimpleNamespace(id2label={0: "LABEL_0", 1: "LABEL_1", 2: "LABEL_2"})
        )

    def __call__(self, text):
        self.calls.append(text)
        return [{"label": self.label, "score": self.confidence}]


def _engine_with_zh(pipe: FakePipe) -> SentimentEngine:
    engine = SentimentEngine()
    engine._eng_ready = True
    engine._zh_pipe = pipe
    engine._zh_model_id = ZH_MODEL_ID
    engine._zh_label_map.update(engine._build_label_map_from_pipe(pipe, ZH_MODEL_ID))
    return engine


# --------------------------------------------------------------------------
# 1. 先验函数本身：采用 / 威胁 / 混合 / 非密码学
# --------------------------------------------------------------------------
def test_prior_is_positive_for_adoption_headline():
    assert cryptography_event_prior(ETH_TITLE) == 0.55


def test_prior_is_negative_for_threat_headline():
    assert (
        cryptography_event_prior("Anthropic论文称可更快求解格密码难题，削弱ML-KEM安全边际") == -0.60
    )
    assert (
        cryptography_event_prior(
            "比特币核心开发者质疑Hashstone提案安全模型：仍依赖有缺陷的安全假设"
        )
        == -0.60
    )


def test_prior_is_negative_for_urgent_migration_call():
    """官方「敦促/立即迁移」是威胁叙事，不按普通升级利好处理（与 29 域口径一致）。"""
    assert cryptography_event_prior("美国国家安全局敦促立即升级加密技术") == -0.60
    assert cryptography_event_prior("欧洲央行敦促银行转向后量子密码学标准") == -0.60


def test_prior_is_none_for_mixed_semantics():
    assert cryptography_event_prior("某交易所抗量子升级后遭攻击，用户资产被盗") is None


def test_prior_is_neutral_when_headline_denies_threat():
    """「尚无实际威胁 / 未被攻破」是安抚口径，不能被威胁词带成利空。"""
    assert cryptography_event_prior("谷歌称量子计算对比特币尚无实际威胁") == 0.0
    assert cryptography_event_prior("Gemini：椭圆曲线密码学尚未被攻破") == 0.0
    assert cryptography_event_prior("币安：没有公开证据表明量子计算机可以破解签名算法") == 0.0


def test_prior_is_none_outside_crypto_scope():
    assert cryptography_event_prior("公司因财务造假被立案调查") is None


def test_prior_supports_english_crypto_headline():
    assert (
        cryptography_event_prior(
            "Ethereum wallets should be quantum safe without moving funds in 2027"
        )
        == 0.55
    )


# --------------------------------------------------------------------------
# 2. 端到端：模型判负，但标题采用语义 → 先验纠正为利好，且不调用模型
# --------------------------------------------------------------------------
def test_eth_quantum_upgrade_is_positive_and_skips_model():
    pipe = FakePipe("LABEL_2", score=0.99)
    engine = _engine_with_zh(pipe)
    result = engine.analyze_text(f"{ETH_TITLE}。{ETH_BODY}", with_meta=True)

    assert result["score"] > 0.2
    assert result["sentiment"] == "positive"
    assert result["model"] == "rule_cryptography_event"
    assert result["confidence"] == 0.8
    assert pipe.calls == [], "标题立场明确时不应再进模型，避免正文风险提示翻向"


def test_vaneck_cautiously_optimistic_is_positive():
    pipe = FakePipe("LABEL_2", score=0.99)
    engine = _engine_with_zh(pipe)
    result = engine.analyze_text(
        "VanEck：对比特币未来12个月持谨慎乐观，后量子密码学进展成关键变量",
        with_meta=True,
    )
    assert result["sentiment"] == "positive"
    assert result["model"] == "rule_cryptography_event"


def test_skeptical_crypto_headline_is_negative():
    pipe = FakePipe("LABEL_1", score=0.99)  # 模型误判为利好
    engine = _engine_with_zh(pipe)
    result = engine.analyze_text(
        "比特币核心开发者质疑Hashstone提案安全模型：仍依赖有缺陷的安全假设",
        with_meta=True,
    )
    assert result["sentiment"] == "negative"
    assert result["model"] == "rule_cryptography_event"


# --------------------------------------------------------------------------
# 3. 不误伤：非密码学 / 混合语义仍走模型
# --------------------------------------------------------------------------
def test_non_crypto_text_still_uses_model():
    pipe = FakePipe("LABEL_2", score=0.95)
    engine = _engine_with_zh(pipe)
    result = engine.analyze_text("公司因财务造假被立案调查", with_meta=True)

    assert result["sentiment"] == "negative"
    assert result["model"] == ZH_MODEL_ID
    assert pipe.calls, "非密码学文本必须继续交给模型"


def test_mixed_crypto_text_falls_back_to_model():
    pipe = FakePipe("LABEL_2", score=0.95)
    engine = _engine_with_zh(pipe)
    result = engine.analyze_text("某交易所抗量子升级后遭攻击，用户资产被盗", with_meta=True)

    assert result["model"] == ZH_MODEL_ID
    assert result["score"] < 0
    assert pipe.calls


# --------------------------------------------------------------------------
# 4. USE_FINBERT=0 也保留确定性先验（模型关闭不等于方向判断失效）
# --------------------------------------------------------------------------
def test_prior_applies_even_when_finbert_disabled(monkeypatch):
    monkeypatch.setenv("USE_FINBERT", "0")
    engine = SentimentEngine()
    result = engine.analyze_text(ETH_TITLE, with_meta=True)

    assert result["sentiment"] == "positive"
    assert result["model"] == "rule_cryptography_event"
