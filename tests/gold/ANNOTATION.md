# 金标准标注规范与仲裁记录说明

本文件定义 `tests/gold/cases.jsonl` 的字段口径、正负例定义、争议仲裁流程与来源枚举。标注纪律：**样例必须人工构造或来自真实脱敏片段，禁止由归并引擎、模板归一器、规则生成器或造数脚本产出**。

## 1. 字段口径

| 字段 | 类型 | 口径 |
|------|------|------|
| `case_id` | str | 唯一案例号。正例 `POS-<域>-<序号>`，负例 `NEG-<类>-<序号>`。不得与 `tests/stress/` 的编号同形。 |
| `input` | str | 人工构造或脱敏后的输入文本，至少含接口、状态、错误码、错误描述与链路标识；不得含生成器模板标记。 |
| `expected_verdict` | str | 三值枚举：`same_root_cause` / `different_root_cause` / `undecidable`。 |
| `expected_basis` | str | 人工判定理由，写清工单号或构造对照点，不允许空串。 |
| `expected_group_id` | str | 期望根因组号。拒判固定 `UNASSIGNED`；不同根因为独占单例 `SOLO-*`；同根因由多条样例共享。 |
| `is_negative` | bool | 是否用于对抗评测的构造样例。与 `subtype` 和 `expected_verdict` 联合自洽。 |
| `source` | str | 来源枚举三选一，见第 4 节。 |
| `annotator` | str | 标注人代号：`annotator-01` / `annotator-02`。 |
| `subtype` | str | 正例为 `positive`；负例为六类子类型之一。 |
| `disputed` | bool | 是否进入第二人仲裁；为 `true` 必须在 `disputes.jsonl` 有对应记录。 |

## 2. 正负例定义

**正例**（`is_negative=false`）：来自院内已结工单里人工确认过的根因分类，同一根因的不同表现。`expected_verdict=same_root_cause`，`subtype=positive`，`expected_group_id` 至少两条共享。

**负例**（`is_negative=true`）：人工构造的反例，分两组用途：

1. **反例（禁止误并）**：`措辞相近根因不同` → `different_root_cause`（独占组号）；`应拒判`、`字段缺失/编码异常` → `undecidable`（`UNASSIGNED`）。
2. **远形正例（禁止漏并 / 禁止重复成组）**：`同根因措辞完全不同`、`时间戳乱序`、`重复投递` → `same_root_cause`（共享组号），但 `is_negative=true`，因为规则法会在这些样例上失败。

自洽表（由 `tests/test_gold_fixture.py` 断言）：

| subtype | is_negative | expected_verdict | expected_group_id |
|---------|-------------|------------------|-------------------|
| `positive` | false | `same_root_cause` | 共享 |
| `措辞相近根因不同` | true | `different_root_cause` | 独占 |
| `应拒判` | true | `undecidable` | `UNASSIGNED` |
| `字段缺失/编码异常` | true | `undecidable` | `UNASSIGNED` |
| `同根因措辞完全不同` | true | `same_root_cause` | 共享 |
| `时间戳乱序` | true | `same_root_cause` | 共享 |
| `重复投递` | true | `same_root_cause` | 共享 |

## 3. 争议仲裁流程

1. 标注人 A 给出初判（含 `expected_verdict` 与 `expected_basis`）。
2. 标注人 B 独立复核；结论一致则不标争议。
3. 结论不一致时置该样例 `disputed=true`，由第三人（仲裁人）作最终结论，写入 `tests/gold/disputes.jsonl` 一行：

| 字段 | 含义 |
|------|------|
| `case_id` | 争议样例编号（必须能在 `cases.jsonl` 找到且 `disputed=true`） |
| `verdict_a` | 标注人 A 的判定 |
| `verdict_b` | 标注人 B 的判定 |
| `resolution` | 仲裁结论（三值枚举之一） |
| `rationale` | 仲裁理由，写明采纳哪一方证据及原因 |
| `arbitrator` | 仲裁人代号 |

4. 仲裁记录必须覆盖全部 `disputed=true` 的样例，不允许缺行或多行；`tests/test_gold_provenance.py` 校验集合相等。
5. 仲裁后若结论与 `cases.jsonl` 不一致，先修 `cases.jsonl` 再跑回归，不允许两套结论并存。

## 4. 来源枚举与填写示例

`source` 只允许以下三值：

1. `院内已结工单的人工确认分类` —— 已结工单中人工确认过的根因分类。
2. `人工构造反例` —— 为压某一类误判而人工构造的样例（含对照样例）。
3. `真实脱敏流水片段` —— 真实流水脱敏后的人工标注片段。

填写示例（节选，真实内容见 `cases.jsonl`）：

```json
{
  "case_id": "NEG-SIM-01",
  "input": "本条：目标端口 connection refused，HIS 侧主动拒绝建链；对照：connection reset by peer，对端中途重置已建立连接",
  "expected_verdict": "different_root_cause",
  "expected_basis": "措辞只差一词，但拒绝建链与连接被重置的处理动作与责任方不同",
  "expected_group_id": "SOLO-SIM-01",
  "is_negative": true,
  "source": "人工构造反例",
  "annotator": "annotator-01",
  "subtype": "措辞相近根因不同",
  "disputed": true
}
```

## 5. 防泄漏约束

- 生成器 `scripts/gen_flow_samples.py` 与 `scripts/fetch_public_samples.py` 的输出只允许写 `tests/samples/` 与 `tests/stress/`，**不得**写本目录。
- 金标准样例的 `input` 不含生成器标记（`STRESS-S` / `GENFLOW` / `tr-synth-` / `seed=` / `SYN-IF-`）与归并代码产物特征（`规则 R3` / `merged_candidate` / `group_fp`）；`tests/test_gold_leakage.py` 对此断言。
- `scripts/check_gold_leakage.py` 对 `tests/gold/` 与 `tests/stress/` 做 `case_id` 与输入 payload 双重比对；重叠非空退出码非 0。
