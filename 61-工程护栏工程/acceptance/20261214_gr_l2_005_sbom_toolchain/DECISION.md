# GR-L2-005 SBOM / 构建溯源工具链确认与实测决策记录

- 日期：2026-12-14
- 关联：45 SPEC §5.3 E-H3；《五层工程护栏体系》GR-L2-005；SPEC-DUAL-GUARDRAIL §8 P2
- 结论状态：**工具链选型已实测确认；生产根信任与 CI blocking 切换待人工授权**
- 本记录只登记可复现事实与决策，不代替人工对「私钥保管 / 制品范围 / 仓库卫生」的授权

## 1. 决策摘要

| 决策点 | 选定方案 | 状态 |
|---|---|---|
| 源码制品形态 | `git archive --format=tar <commit>`（不含 `.git/`，同一 commit 两次导出 sha256 一致） | ✅ 实测 |
| SBOM 格式 | **CycloneDX 1.7 JSON**（Syft 输出；SPDX 可作为第二格式但暂不双产） | ✅ 实测 |
| SBOM 生成器 | **Syft v1.57.2**（锚定版本 + 官方 release checksums 校验；linux_amd64 / darwin_arm64 摘要见 §6） | ✅ 实测 |
| 签名/证明 | **cosign v3.1.6 本地密钥对 + 无 Rekor signing-config 的离线 `sign-blob`**，签名对象为 provenance `predicate.json` | ✅ 实测 |
| 验证器 | `61-工程护栏工程/supply_chain/provenance_gate.py verify`（现场重算 digest + 实际调 cosign，fail-closed） | ✅ 36 单测 + 真实 E2E |
| GitHub Artifact Attestations | **不采用**：私有非 Enterprise 仓库不可用（官方文档明确 + 本机 API 404） | ✅ 已排除 |
| GitHub dependency-graph SBOM 导出 | **当前不可用**：`GET /repos/.../dependency-graph/sbom` 实测 404 | ⚠️ 不作为依赖 |
| 直接 `syft scan` 源码树作为完整 SBOM | **禁止直接采信**：range requirements 零识别、误纳被跟踪 `.venv` | ⚠️ 需补依赖解析层（§5） |
| CI blocking / 私钥入 GitHub Secrets | 待人工授权（密钥生成主体、保管位置、轮换、是否允许 CI 私钥） | ⏸ 挂起 |
| 被跟踪 `.venv`（1251 文件）清理 | 待人工授权删除/加 `.gitignore`（涉及历史与部署内容） | ⏸ 挂起，独立卫生项 |

## 2. 为什么不能照搬「镜像 digest」口径

本仓库是 Python 单体：云端通过 `git pull` 部署，唯一 Dockerfile 是 `deploy/mcp/Dockerfile`
（MCP 网关，非主交易系统）。因此 E-H3 的 `build_digest` 必须先定义为**可复现源码制品摘要**：

```
commit_sha ──git archive──> source.tar ──sha256──> artifact_digest
                                                   │
Syft 扫描同一 source.tar ──> SBOM.metadata.component.version = sha256:<artifact_digest>
                                                   │
predicate{commit_sha, artifact_digest, sbom_digest} ──cosign sign-blob──> bundle
```

三方一致由 `provenance_gate.py` 现场重算，不信任调用方自报的 `attestation_verified=true`。

## 3. 实测环境与结果

- 仓库：`yunya1991/dream-multiskill-v2`（**private**，owner=个人，当前账号 admin）
- 真实 E2E 绑定 commit：`73838f3d97aed6134372a8091358bb191fa58435`
- artifact：`head-current.tar`，529MB，
  `sha256:959d2061cc2ef63454199d60bd7b85332ac062555bb41d678c0a1cdfbaa5efd1`
- SBOM：CycloneDX 1.7，2102 components，
  `sha256:075dba7074f552838e551afe7a7345bb3677000d2638b363744610268e850732`
- cosign：临时实验密钥（仅 `/tmp`，**未入仓、未写入 CI、非生产根密钥**）
- 结果：`provenance_gate verify --mode blob` → **rc=0，ok=true，signature_verified=true，issues=[]**

负向实测（均 rc=1 拦截）：

| 用例 | 命中码 |
|---|---|
| 追加字节篡改制品 | `PREDICATE_ARTIFACT_MISMATCH` + `SBOM_SUBJECT_MISMATCH` |
| 签名后篡改 predicate commit | `ATTESTATION_INVALID` + `COMMIT_MISMATCH` |
| 错误期望 commit | `COMMIT_MISMATCH` |
| cosign 不存在 | `ATTESTATION_INVALID`（fail-closed） |
| SBOM components 清空 | `SBOM_DIGEST_MISMATCH` + `SBOM_EMPTY` |

> 注意：E2E 期间仓库 HEAD 被其他自动任务多次推进（7ae08d4→7fd38a2→73838f3）。
> 本证据包绑定的是上述**不可变 commit + 已复制留存的 predicate/bundle/公钥/摘要**；
> 归档原件与完整 SBOM 在 `/tmp/oka-sbom-spike`（可重建，不入仓）。
> 生产流水线必须用 `git rev-parse HEAD` 与 `git archive <sha>` 显式固定同一 SHA，
> 禁止先取 HEAD 再单独 archive 工作树/浮动分支。

## 4. 关键工具链实验事实（避免重复踩坑）

1. **GitHub Attestations 私有库限制**
   官方文档：GitHub Free/Pro/Team 的 artifact attestations 仅公开仓库；私有/内部需
   GitHub Enterprise Cloud。实测 `GET /repos/.../attestations` 404。
   → 不做「CI 调 actions/attest-build-provenance + gh attestation verify」方案。

2. **cosign v3 离线签名配置**
   默认会尝试 TUF/Rekor，沙箱/离线环境会因 `~/.sigstore` 不可写或网络失败。
   需 `cosign signing-config create --out no-services.json`（无 Fulcio/Rekor/TSA），
   签名时显式 `--signing-config no-services.json --bundle ...`，
   验证时 `verify-blob --insecure-ignore-tlog`。
   `--tlog-upload=false` 在 v3 与默认 signing-config 冲突，不要再用旧写法。

3. **大制品限制**
   `verify-blob-attestation` 对 529MB tar 报
   `size of layer (554680320) exceeded the limit (134217728)`（128MiB）；
   改扩展名无效。`sign-blob` / `verify-blob` 对同一 529MB 制品实测成功。
   → 生产模式签名 **predicate.json（小文件）**，制品完整性由 predicate 内 digest 绑定。
   这不是降级：签名覆盖含三方 digest 的 predicate，制品/SBOM 又经现场重算比对。

4. **Syft 解析边界（重要）**
   - `requests==2.32.5` pinned requirements：可识别；
   - `requests>=2.31` range requirements：**No packages discovered**；
   - 本仓 14 个 tracked requirements 中多数为 range（如 45），直接全仓扫描只得到
     16 个 Python 组件（其中还包含被跟踪的 `41-文件索引系统/.venv`）。
   - 因此当前 2102 组件中 JavaScript 1478 / Rust 487 / Python 16，**不能宣称完整覆盖
     本仓 Python 依赖**。`PROV_SBOM_EMPTY` 只能防「零发现」，不能证明覆盖完整。

5. **pip-audit 可补 Python 依赖解析**
   `pip-audit -r 45-评测系统/requirements.txt -f cyclonedx-json` 可解析 range 与传递依赖
   （45 域得到 32 组件，CycloneDX 1.4），但无 `metadata.component` subject，且需联网解析。
   → 建议下一最小步：按域生成 resolved SBOM（pip-audit CycloneDX 或 `pip-compile`/锁定后
   交 Syft），合并为统一 SBOM，并建立「各域 requirements 覆盖率」指标/门禁。

## 5. 待人工决策（不硬闯）

1. **生产根信任**：cosign 私钥由谁生成、存哪（GitHub Secrets / KMS / 离线介质）、
   口令如何托管、公钥如何固定与轮换。当前实验公钥仅用于证明工具链可用，**不得直接用于生产**。
2. **制品范围**：是否继续以全仓 `git archive` 为发布制品（529MB，含历史数据/模型/运行期产物），
   还是收敛为「部署所需代码 + 锁文件」的 release 包。后者能显著降低 SBOM 噪声与签名/存储成本。
3. **`.venv` 跟踪清理**：`git ls-files | grep /\.venv/` = **1251** 个文件（41 域为主），
   会污染 SBOM 且增大归档；删除/忽略需人工确认是否影响云端部署。
4. **CI blocking 时机**：在（1）（2）确定、且 Python 依赖覆盖补齐前，E-H3 只保持
   `draft / advisory` 与本地可复现，不升级为 blocking，避免「空 SBOM 也通过」的假绿。
5. **是否需要 Rekor/TSA**：本地密钥 + 无 tlog 方案提供完整性与来源绑定，但不具备公开透明日志
   的不可否认性；若合规要求审计时间戳，需另选 TSA 或升级 Enterprise attestation。

## 6. 固定版本与校验和（本次实测）

| 工具 | 版本 | 平台 | sha256（官方 checksums 校验通过） |
|---|---|---|---|
| syft | v1.57.2 | darwin/arm64 tar.gz | `38afbcc03a9d9afac2d7572432fd2c435e051e03930582ea90f4710ffb515224` |
| syft | v1.57.2 | linux/amd64 tar.gz | `ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b` |
| cosign | v3.1.6 | darwin/arm64 | `0ce6045c42e9f21427b3a8b70d54b130ca35cdd88a38358cc303fc6fec7366ba` |
| cosign | v3.1.6 | linux/amd64 | `318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6` |

> CI 安装时必须再次核对 release checksums（或使用官方 action 并固定 commit SHA），
> 禁止 `curl | sh` 裸装 latest。

## 7. 复现命令（本地，无需生产密钥）

```bash
cd <repo>
COMMIT=$(git rev-parse HEAD)
git archive --format=tar "$COMMIT" -o /tmp/source.tar
syft scan /tmp/source.tar -o cyclonedx-json=/tmp/sbom.cdx.json -q

python3 61-工程护栏工程/supply_chain/provenance_gate.py build-predicate \
  --commit "$COMMIT" --artifact /tmp/source.tar --sbom /tmp/sbom.cdx.json \
  --out /tmp/predicate.json
```

`build-predicate` 现场重算两个文件 sha256，输出确定性 JSON（sort_keys/indent=2，
实测重复生成逐字节一致），生成后即可签名。

```bash
cosign signing-config create --out no-services.json
COSIGN_PASSWORD='***' cosign sign-blob --key cosign.key \
  --signing-config no-services.json --bundle predicate.sigstore.json predicate.json
cosign verify-blob --key cosign.pub --bundle predicate.sigstore.json \
  --insecure-ignore-tlog predicate.json

python3 61-工程护栏工程/supply_chain/provenance_gate.py verify \
  --commit "$COMMIT" --artifact /tmp/source.tar --sbom /tmp/sbom.cdx.json \
  --predicate /tmp/predicate.json --attestation predicate.sigstore.json \
  --public-key cosign.pub --cosign /path/to/cosign --mode blob \
  --evidence-out evidence.json
```

## 8. 验收证据索引

- `evidence/gate-valid.json`：真实 cosign 验签 + 三方绑定通过的完整输出
- `evidence/evidence-provenance.json`：结构化证据（schema v1）
- `evidence/predicate.json` / `evidence/predicate.sigstore.json` / `evidence/cosign-spike.pub`
- `evidence/sbom-summary.json`：SBOM 2.6MB 原件的 sha256、组件数、subject、工具信息
- `evidence/negative-*.json`：5 个负向拦截实测输出
- 单测：`supply_chain/tests/test_provenance_gate.py` **36 passed**
  （RED=模块不存在 → GREEN；含真实 DSSE 解析、CLI build/verify 端到端、假 cosign 进程边界）
- 回归：61 域 `rules + metrics + boundary + supply_chain` 全绿；`make check` PASS；
  B-003 ratchet rc=0；ruff/black 通过
