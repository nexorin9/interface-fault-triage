# 金标准夹具（tests/gold/）

本目录是判定内核的**人工标注基线**，用于证伪「根因归并判得对不对」。它必须先于归并规则落地：先有金标准，后写内核，避免自己出题自己答题。

## 0. 目录纪律

| 目录 | 用途 | 是否参与通过判定 |
|------|------|------------------|
| `tests/gold/` | 人工标注的 ≥60 例金标准 | 是（判定内核评测的唯一真源） |
| `tests/stress/` | 生成器造数（容量 / 脏行 / 编码） | 否（只做压力与容量验收） |
| `tests/samples/` | 真实形态样例（多表头 / GB18030 / 截断行） | 否（只验取数适配层） |

三者**物理隔离**：同一 `case_id` 或同一输入 payload 同时出现在 `gold/` 与 `stress/` 即视为泄漏，视为自证循环。`scripts/check_gold_leakage.py` 负责复检，重叠非空时退出码非 0。

## 1. 夹具规模

- `cases.jsonl`：90 例（人工逐条标注，非脚本产出）。
- 负样本 60 例，占 66.7%（门槛 ≥33 例且 ≥55%）。
- 正样本 30 例，分布在 6 个已结工单的人工确认根因组，每组 5 例。
- `disputes.jsonl`：12 条仲裁记录，覆盖全部标注为有争议的样例。
- `ANNOTATION.md`：字段口径、正负例定义、争议仲裁流程、来源枚举与填写示例。

## 2. 六类负样本（子类型 `subtype`）

| 子类型 | 条数 | 要压的错误 |
|--------|------|------------|
| 措辞相近根因不同 | 15 | 同形误并：措辞只差一词，根因不同 |
| 同根因措辞完全不同 | 20 | 远形漏并：同一根因，措辞与数字形态完全不同 |
| 应拒判 | 8 | 证据不足仍硬判：应输出 `undecidable` 转人工 |
| 字段缺失/编码异常 | 8 | 脏数据被静默吞掉或误归并 |
| 时间戳乱序 | 5 | 靠时间先后而非根因内容做归并 |
| 重复投递 | 4 | 同一故障的多次投递被算成多个根因 |

正样本子类型固定为 `positive`。六类负样本合计 60 例，覆盖 ≥55% 负样本门槛。

## 3. 字段含义

每行一个 JSON 对象，字段：

| 字段 | 含义 |
|------|------|
| `case_id` | 案例唯一标识，人工编号（`POS-*` 正例、`NEG-*` 负例），不复用生成器编号 |
| `input` | 人工构造/脱敏后的输入文本，含接口、状态、错误码、错误描述与链路标识 |
| `expected_verdict` | `same_root_cause` / `different_root_cause` / `undecidable` |
| `expected_basis` | 判定依据：来源工单号或构造理由，必须非空 |
| `expected_group_id` | 期望根因组标识；拒判固定 `UNASSIGNED`，不同根因为独占单例 |
| `is_negative` | 是否为负样本（用于对抗评测的构造样例） |
| `source` | 来源枚举三选一，见 `ANNOTATION.md` |
| `annotator` | 标注人代号（`annotator-01` / `annotator-02`） |
| `subtype` | 正样本为 `positive`，负样本为六类子类型之一 |
| `disputed` | 是否进入第二人仲裁；为 `true` 时必须在 `disputes.jsonl` 有对应记录 |

## 4. 正负例与自洽口径

- 正例：`subtype=positive`、`is_negative=false`、`expected_verdict=same_root_cause`，且 `expected_group_id` 至少被两条样例共享。
- 负例中三类是「反例」（`different_root_cause` 或 `undecidable`）：它们禁止被误并组。
- 负例中三类是「远形正例」（`同根因措辞完全不同` / `时间戳乱序` / `重复投递`）：`expected_verdict=same_root_cause`，但 `is_negative=true`，因为朴素模板/关键词规则会在这些样例上漏并或重复成组。
- `undecidable` 样例的 `expected_group_id` 必须为 `UNASSIGNED`；`different_root_cause` 样例的组号必须独占；`same_root_cause` 样例的组号必须被至少两条样例共享。该规则由 `tests/test_gold_fixture.py` 断言。

## 5. 标注与仲裁规范

1. 每条样例写明来源与标注人；来源只能是「院内已结工单的人工确认分类」「人工构造反例」「真实脱敏流水片段」三类。
2. 标注人给出初判，第二人复核；结论不一致的样例置 `disputed=true`，写入 `disputes.jsonl`（双方判定、仲裁结论、理由、仲裁人）。
3. 争议样例的仲裁结论覆盖全部冲突样例，不允许「有争议无结论」。
4. 任何脚本、生成器、归并引擎、模板归一器都**不得**写本目录。金标准的输入文本由人工构造，从不复用生成器模板。

## 6. 使用方式

```bash
# 夹具结构与自洽性
python3 -m pytest tests/test_gold_fixture.py -q --basetemp=.pytest_tmp/gold
# 与压力集的双重不重叠、非生成器产出
python3 -m pytest tests/test_gold_leakage.py -q --basetemp=.pytest_tmp/gold
# 来源登记与仲裁覆盖
python3 -m pytest tests/test_gold_provenance.py -q --basetemp=.pytest_tmp/gold
# 独立泄漏复检脚本（重叠非空退出码非 0）
python3 scripts/check_gold_leakage.py
```
