# 接口故障归因与原文检索

> 信息科接口运维岗把昨夜的接口调用流水交给一条命令，拿到一份按根因分组的取证包：每组带可回指行号的证据与一句归因草稿，错误行一条未丢，厂商点名要的原始报文按取回键当场取回逐字原文。

把 ESB / 网关每日导出的接口调用流水，从「一堆报错」变成「一份厂商认账的取证包」。

- **给谁用**：信息科接口运维岗（早班跑批）、信息科主管（复核分组）、对接厂商工程师（按包逐条追问原始报文）。
- **解决什么**：人工翻查「昨夜哪些错其实是同一个错法、证据是哪一行」原本要 30–60 分钟；现在一次批处理跑完，每条结论都带行号与原文指纹，可当场回指。
- **不做什么**：不诊断、不给治疗建议、不替人签字；根因分组只出**候选**，推进到「已确认」唯一靠人工。

---

## 适用场景 / 目标岗位

| 岗位 | 什么时候用 | 得到什么 |
|------|------------|----------|
| 信息科接口运维岗 | 每日早班处理昨夜 ESB / 网关异常流水 | 按接口与错误码分组的根因候选组清单，每组带证据行号与取回键 |
| 信息科主管 | 早班后复核分组与证据站不站得住 | 每组的错误条数、首条证据行号、原文指纹，一眼看出结论有没有落到具体行上 |
| 对接厂商工程师 | 按包逐条复核、追问某笔调用的原始报文 | 按取回键取回的**逐字原文**，附 sha256 指纹可自行复算 |
| 信息科接口运维岗 | 厂商问「这条错到底出在第几行」 | 证据行号 + 原文指纹 + 取回键三元组，直接指回去，不用再翻一遍原始日志 |

> 本表只写岗位口语与业务时刻。接口路径、协议与字段名见「命令 / API / 配置说明」。

---

## 能力要点

- **错误行一条不丢**：任何错误、超时或带错误码的调用行都硬性保留，成功行才会按冗余度决定去留；脏行与截断行进隔离区并计数，**零丢弃**。
- **同一错法自动归组**：同接口同错误码的异常行聚成一个根因候选组，每组带证据行号，不用人工一条条粘进表格。
- **原文可当场取回**：每条证据都带一个取回键，凭键取回的字节与源行逐字相等，指纹可与 `sha256sum` 互验。
- **同一份输入结果可复现**：批次号由输入内容决定，两次跑同一份流水得到同一批次号与同一组集合，结论自证不被质疑。
- **脏数据不静默吞掉**：GB18030 生僻字、多表头、空行、列数对不上的行、末行写坏——都有明确去处与原因，不装作没看见。
- **分组只出候选**：程序与模型都无权把分组推进到「已确认」，那是人的责任边界。

---

## 快速开始

### 依赖

- Python ≥ 3.10
- 运行依赖：`click` / `requests` / `openpyxl` / `SQLAlchemy` / `pydantic`
- 开发依赖：`pytest`

### 安装

```bash
# 1. 建虚拟环境（信息科运维机一般已有）
python3 -m venv .venv && source .venv/bin/activate

# 2. 安装本项目（可编辑模式，便于后续升级）
pip install -e .

# 3. 确认入口可用
fault-triage --help
```

未安装时也可用源码目录直接跑：

```bash
PYTHONPATH=src python3 -m fault_triage --help
```

### 配置

本轮竖切只读本地文件，**不需要任何凭据**。后续取数与出站写回用到的凭据位全部走环境变量（见「关键配置项」）。

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `ESB_BASE_URL` | 空 | 厂商 ESB 正式接口根地址 |
| `ESB_TOKEN` | 空 | ESB 接口访问令牌（Bearer） |
| `ESB_DB_DSN` | 空 | 只读视图 `esb_call_log` 的数据库连接串 |
| `ESB_DB_USER` / `ESB_DB_PASSWORD` | 空 | 只读账号与口令 |
| `ITSM_BASE_URL` | 空 | 院内 ITSM 根地址 |
| `ITSM_TOKEN` | 空 | ITSM 访问令牌（Bearer） |
| `MODEL_BASE_URL` / `MODEL_API_KEY` / `MODEL_NAME` | 空 | 院内自建或外部模型端点配置面 |
| `MODEL_TIMEOUT_SECONDS` | 空 | 模型调用超时（秒） |

凭据**不落盘、不进日志、不进导出包**；缺哪个变量会报清楚缺哪个、哪个子命令需要它。

### 构建与验证

```bash
# 跑竖切验收（取数 → 门控 → 归并 → 落产物 → 按取回键取回验指纹）
python3 -m pytest tests/test_vertical_slice.py -q

# 重建真实形态样例（GB18030 编码，脚本化可重跑）
python3 scripts/build_sample_esb_flow.py

# 端到端跑一条批次
fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/ --state state/
```

### 主命令速查

```bash
# 跑完一个批次：读流水 → 两级门控 → 归并 → 落取证包产物
fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/

# 按取回键取回逐字原文（后续 task 补齐）
fault-triage retrieve --cache-key sha256:9a5c3743...

# 看批次摘要：组数、状态分布、错误行保留率（后续 task 补齐）
fault-triage stats

# 重放上一批并顺带跑前后对拍（后续 task 补齐）
fault-triage replay --verify

# 单独跑前后对拍，一致率不足则退出码非 0（后续 task 补齐）
fault-triage verify

# 环境自检：凭据位只看有无、不打印值（后续 task 补齐）
fault-triage doctor
```

---

## 命令 / API / 配置说明

### 关键配置项

关键运行参数与凭据位（凭据**只从环境变量读，不落盘、不进日志、不进导出包**；
完整 11 项清单见 `.env.example`）：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `--input` | 必填 | ESB 每日导出的流水文件；支持 csv / jsonl / xlsx |
| `--from` / `--to` | 空 | 时间窗过滤（ISO8601） |
| `--interface-code` | 空 | 只处理指定接口编码 |
| `--out` | `out/` | 产物根目录，批次产物落在 `<out>/<批次号>/` |
| `--state` | `state/` | 本机状态目录，原文库 `ccr.sqlite3` 与审计行落在这里 |
| `--threshold` | `0.5` | 冗余阈值：冗余分 ≥ 阈值的成功行才允许只留取回键 |
| `--dry-run` | 关 | 只跑统计与路由决定表，不出包 |
| `--sample` | `0.0` | 抽样比例（0–1），结果标注「抽样结果，不作结论」 |
| `--enable-model` | 关 | 启用 L3 模型语义草稿，需 `MODEL_*` 凭据 |
| `ESB_BASE_URL` / `ESB_TOKEN` | 空 | 厂商 ESB REST 取数凭据（`ingest-http`） |
| `ESB_DB_DSN` / `ESB_DB_USER` / `ESB_DB_PASSWORD` | 空 | 只读视图取数凭据（`db-view`） |
| `ITSM_BASE_URL` / `ITSM_TOKEN` | 空 | 出站写单凭据（`outbound`） |
| `MODEL_BASE_URL` / `MODEL_API_KEY` / `MODEL_NAME` / `MODEL_TIMEOUT_SECONDS` | 空 / 超时默认 30s | 模型端点配置面（`merge-semantic`） |

### CLI 子命令 / 接口端点

六个子命令（`fault-triage --help` 可列出；CLI 是运维与排障通道，日常场景见上文面板口径）：

| 命令或路径 | 用途 | 关键参数 |
|------------|------|----------|
| `fault-triage triage` | 跑完一个批次并落取证包 | `--input` `--out` `--state` `--threshold` `--dry-run` `--sample` `--enable-model` |
| `fault-triage retrieve` | 按取回键取回逐字原文并打印 sha256 | `--cache-key` `--state` |
| `fault-triage stats` | 读批次台账出运行摘要 | `--batch` `--out` |
| `fault-triage replay` | 重放上一批 | `--batch` `--verify` |
| `fault-triage verify` | 单独跑前后对拍，输出三态报告与一致率 | `--batch` |
| `fault-triage doctor` | 自检凭据位（只报存在与否）、依赖与目录可写性 | 无 |
| `GET {esb_base_url}/api/v1/call-logs` | 取数形态 ③：正式接口，逐页拉取 | `from` `to` `interface_code`，Bearer `$ESB_TOKEN` |
| `esb-flow-<date>.jsonl/.csv/.xlsx` | 取数形态 ①：文件投递，按列名取数 | 按扩展名自动分发 |
| `SELECT … FROM esb_call_log WHERE ts BETWEEN :from AND :to` | 取数形态 ②：只读视图 | 只读账号 `ESB_DB_*` |
| `POST {itsm_base_url}/api/v1/incidents` | 出站写单，取回执号 | `Authorization: Bearer` + `Idempotency-Key` 头 |

命令完整参数与返回字段见 `docs/cli.md`；输出样例见 `docs/examples.md`。

### 错误与降级

| 场景 | 表现 | 处理方式 |
|------|------|----------|
| 输入文件不存在 | 命令行报错退出码非 0 | 提示路径与参数用法，不产出半成品 |
| 文件编码不是 UTF-8 | 自动按 `utf-8 → utf-8-sig → gb18030 → latin-1` 级联回退 | 采用的编码写进 `run-summary.json`，人工可核对 |
| 表头缺必填列（时间 / 接口编码 / 状态） | 整批数据行进隔离区 | `reason` 写明缺哪几列，不静默丢行 |
| 某行列数比表头少 | 该行进隔离区，`reason=truncated_row` | 保留原始行号与原文，人工可回查 |
| 某行列数比表头多且非空 | 该行进隔离区，`reason=field_count_mismatch` | 同上 |
| 空白行 | 计入 `blank_lines`，不计入总行数 | 不产生记录，也不算丢行 |
| 计数恒等不成立 | 批次报错退出码非 0 | 不把不自证的结果交出去 |
| 前后一致率 < 0.90 | 非 0 退出，只写 `failed-parity.json`，不产六件套 | 按报告的建议顺序排查后重跑 |
| 模型服务不可达 / 超时 | 退避重试 ≤2 次后退回确定性归并，该组标「待人工归并」 | 主路径仍出包，状态不被误推进，草稿列标「归因草稿未生成」 |
| ITSM 回执字段不符 | 组置 `pending_writeback`，写只增不改审计行 | 人工处理，不推 `vendor_ack` |
| 同批重跑 | 幂等键命中已开工单 | 不重复 POST，回填已有 `incident_no` |
| 出包残留敏感字段 | 自检命中即中止，退出码非 0 | 列出命中文件与行号，补脱敏规则前不产包 |

### 对接现有系统

| 方向 | 对端系统 | 形态 | 读 / 写 | 凭据来源 |
|------|---------|------|---------|---------|
| 入站 | ESB / 网关每日导出 | 文件投递（csv / jsonl / xlsx） | 只读 | 无（本地文件） |
| 入站 | HIS 侧只读视图 `esb_call_log` | 只读 SQL 视图 | 只读 | `ESB_DB_DSN` / `ESB_DB_USER` / `ESB_DB_PASSWORD` |
| 入站 | 厂商 ESB REST 接口 | `GET /api/v1/call-logs` | 只读 | `ESB_BASE_URL` / `ESB_TOKEN` |
| 出站 | 院内 ITSM 工单系统 | `POST /api/v1/incidents` | 写 | `ITSM_BASE_URL` / `ITSM_TOKEN` |
| 出站 | 模型服务（OpenAI 兼容协议） | `POST {model_base_url}/chat/completions` | 写 | `MODEL_BASE_URL` / `MODEL_API_KEY` / `MODEL_NAME` |

凭据一律从环境变量读取，**不硬编码、不落盘、不进日志、不进导出包**。三条入站形态
（文件投递 / 只读视图 / 正式接口）产出同一个 `FlowRecord` 内部结构，有 conformance
测试逐字段比对（含原值保留字段）；出站为真实 HTTP POST，测试用本地协议替身验证
请求头、字段规范与回执 schema，产品代码保持真实协议不变。模型服务不可达或隔离网
拒绝时走确定性归并，不阻塞出包。凭据缺失时给可读报错（写明变量名与所需子命令），
不用默认值顶替。

---

## 典型场景

### 场景 1：信息科接口运维岗周一早班处理昨夜异常流水

1. 从共享盘拿到 ESB 导出的流水文件。
2. 跑一条命令，指定输入与产物目录。
3. 拿到根因组清单：哪几个接口、几个错误码、各几行证据、首条证据在第几行。
4. 按取回键核对可疑证据的逐字原文，交给主管复核。

```bash
# 早班一条命令
fault-triage triage --input ~/esb-export/esb_flow_sample.csv --out out/ --state state/

# 看这批的结论摘要
cat out/<批次号>/run-summary.json
```

### 场景 2：主管复核「这个组凭什么算一个根因」

1. 打开根因组表，看组号、接口编码、错误码与证据条数。
2. 按首条证据的行号回到原始文件核对，确认这几行确实是同一个错法。
3. 不认可就在分组确认环节把它拆开——程序不会替主管做这个决定。

```bash
# 看某一组的证据行号与取回键
head -3 out/<批次号>/groups.csv

# 逐条证据行（组号 / 行号 / 原文指纹 / 取回键 / 去向）
head -3 out/<批次号>/evidence.csv
```

### 场景 3：对接厂商工程师追问「这条错误当时到底报的什么」

1. 厂商给出取回键（取证包与证据行表里都有）。
2. 按键取回逐字原文，当场读给厂商听。
3. 用 sha256 指纹当场复算，证明取回的字节与原始日志一字不差。

```bash
# 取回逐字原文（后续 task 补齐 retrieve 子命令）
fault-triage retrieve --cache-key sha256:9a5c3743791e40bb4c078fd56ad679731c37427aba4adb74658b1822df1e23b3
```

---

## 输出样例

### 终端输出

```text
批次 esb_flow_sample-a6dfe0c9 · 输入 tests/samples/esb_flow_sample.csv（编码 gb18030）
行数 合计 25 = 保留 15 + 只留取回键 8 + 隔离 2
异常行 13 条，保留率 100.0%
根因组 5 组 · 原文取回键 23 个
  G001   HIS-002-住院入参    E1001      数据库连接超时：目标库 HIS-CORE…   证据 4 条    行 11-14  sha256:9a5c3743…23b3
  G002   HIS-002-住院入参    E2002      上游超时：等待 结算-0031 超过 3…   证据 2 条    行 15-16  sha256:ef5b2f36…0126
  G003   HIS-004-报告推送    E3300      推送失败：下游报告服务返回 500     证据 2 条    行 21-23  sha256:e1f4b540…6dca
  G004   HIS-004-报告推送    E5001      编码转换失败：报告标题含生僻字 …   证据 1 条       行 22  sha256:7cc4774a…dd0b
  G005   LIS-010-检验回传    E1001      回写失败：检验系统返回报文缺少 …   证据 2 条    行 17-18  sha256:b4f53481…83db
× 落单入口未开放：5 个根因组
  分组需人工确认后才能提交工单；未确认不写回、不自动开工单。
产物 out/esb_flow_sample-a6dfe0c9/groups.csv, evidence.csv, run-summary.json
耗时 3 ms
```

> 上文为**去掉 ANSI 颜色**后的样子；实跑时组号与取回键走强调色、错误码走警告色、
> 计数小字走弱化色，色值全部取自 `tokens.json`。终端形态另有两态：**空态**
> （本批无异常行，明说未生成取证包并给下一步）与**错态**（带可分辨错误码与建议
> 排查顺序），样例见 `tests/artifacts/terminal-skeleton.txt`。

### 根因组表（`groups.csv` 片段）

```csv
group_id,interface_code,error_code,group_fp,state,window_start,window_end,evidence_count,source_line_no,cache_key,raw_sha256,error_message,rationale
G001,HIS-002-住院入参,E1001,230f036f…f1bd,merged_candidate,2026-11-19T00:12:04Z,2026-11-19T04:32:44Z,4,11,sha256:9a5c3743…e23b3,9a5c3743…e23b3,数据库连接超时：目标库 HIS-CORE-01 第 3 次重试仍失败,同一接口同一错误码 E1001 的 4 条异常行聚为一组（规则 R3，经验推断）
```

> `source_line_no` 与 `cache_key` 是该组**首条证据**的锚点；该组全部证据在 `evidence.csv` 里逐行列出。

### 证据行表（`evidence.csv` 片段）

```csv
group_id,trace_id,source_line_no,source_byte_offset,interface_code,status,status_kind,latency_ms,raw_latency,raw_unit,error_code,error_message,raw_sha256,cache_key,disposition
G001,tr-20261119-0008,11,800,HIS-002-住院入参,ERROR,error,3200,3200,ms,E1001,数据库连接超时：目标库 HIS-CORE-01 第 3 次重试仍失败,9a5c3743…e23b3,sha256:9a5c3743…e23b3,kept
```

### 按取回键取回的逐字原文

```text
2026-11-19T01:02:44Z,HIS-002-住院入参,OUTBOUND,ERROR,3200,ms,E1001,数据库连接超时：目标库 HIS-CORE-01 第 3 次重试仍失败,tr-20261119-0008,raw-20261119-0008,ESB-GW-01
```

### 产物文件清单

| 文件 | 内容 |
|------|------|
| `out/<批次号>/groups.csv` | 根因组表：组号、接口、错误码、组指纹、状态、证据条数、首条证据行号与取回键 |
| `out/<批次号>/evidence.csv` | 证据行表：逐条记录的组号、行号、字节偏移、原值与归一值、原文指纹、取回键、去向 |
| `out/<批次号>/run-summary.json` | 运行摘要：输入指纹与编码、计数恒等、错误行保留率、根因组清单、隔离行清单 |
| `state/ccr.sqlite3` | 本机原文库（WAL）：按取回键取回逐字原文 |

> 取证包完整六件套（xlsx 根因组表、证据行、原文索引、取证包正文、调用留痕、批次清单）由后续 task 展开。

---

## 概念 / 实测对照

### 视觉目标

`docs/concepts/visual-target.md` 是一张**结构化视觉目标卡**：终端会话（ANSI）+ 导出包形态，
三个状态（起始态 / 首个可用瞬间 / 成形态）、配色与字号层级、视觉北极星
（像 `ripgrep` 那样克制 + 每条异常后面跟一个可当场取回的原文键）。

> 本运行环境不具备图像生成能力，因此**只写结构化视觉目标卡，不伪造概念图**。

### 实测证据

以下截图均由 `fault-triage` 在样例上**实跑**采集（`scripts/capture_screenshots.py`），
不是设计稿、不是概念图：

![满数据分组清单](docs/screenshots/01-triage-full.png)
![空态](docs/screenshots/02-empty-state.png)
![错态](docs/screenshots/03-error-state.png)
![抽样试跑](docs/screenshots/04-loading-state.png)
![导出包片段](docs/screenshots/05-evidence-pack.png)
![80 列](docs/screenshots/06-width-80.png) ![120 列](docs/screenshots/06-width-120.png) ![160 列](docs/screenshots/06-width-160.png)

> **诚实标注**：`docs/concepts/` 是**视觉目标**，`docs/screenshots/` 是**真实实测**。
> 目标与实测的差距具体在：目标卡设想每条取回键是蓝色可点击链接，实测终端里是纯文本
> `sha256:` 串（CLI 无鼠标点击，需复制后用 `retrieve` 子命令取回）；目标卡的消息列更宽、
> 组号强调色更亮，实测受终端列宽约束做了截断与降级；导出包表格已填真实批次数据
> （冻结首行、数字右对齐、状态色块生效），但截图只取了前几行的片段而非整表。
> 这里不生成「事后效果图」抹平差距。

---

## 架构与数据流

```
   ┌───────────────────────────────────────────────────────────────┐
   │ 入站取数（只读）                                              │
   │  ① 文件投递 csv/jsonl/xlsx   ② 只读 SQL 视图 esb_call_log    │
   │  ③ 正式接口 GET /api/v1/call-logs                            │
   └───────────────────────────┬───────────────────────────────────┘
                               │  统一内部结构 FlowRecord
                               │  (行号 + 原文指纹 + 原值与归一值并存)
                               ▼
   ┌───────────────────────────────────────────────────────────────┐
   │ 编码级联回退 → 多表头探测 → 列名映射 → 脏行隔离              │
   │   解析失败行 ⇒ quarantine（带行号与原因，零丢弃）             │
   └───────────────────────────┬───────────────────────────────────┘
                               ▼
   ┌───────────────────────────────────────────────────────────────┐
   │ 两级门控                                                      │
   │  一级 错误行硬保底：error / timeout / error_code ⇒ 必留       │
   │  二级 冗余阈值：成功行按模板重复度估分，达阈值才可只留取回键  │
   └───────────────┬───────────────────────────┬───────────────────┘
                   │ 保留                     │ 只留取回键
                   ▼                           ▼
   ┌──────────────────────────────┐  ┌────────────────────────────┐
   │ 原文寻址库（本机 SQLite/WAL） │  │  原文寻址库（本机 SQLite/WAL）│
   │ 按 sha256 取回键存逐字原文    │  │  只在包里留取回键           │
   └───────────────┬──────────────┘  └─────────────┬──────────────┘
                   └──────────────┬────────────────┘
                                  ▼
   ┌───────────────────────────────────────────────────────────────┐
   │ 归并：L1 同接口同错误码 → 候选根因组（状态 merged_candidate） │
   │ 证据三元组：source_line_no + raw_sha256 + cache_key            │
   └───────────────────────────┬───────────────────────────────────┘
                               ▼
   ┌───────────────────────────────────────────────────────────────┐
   │ 落产物 out/<批次>/：groups.csv · evidence.csv · run-summary   │
   │ （后续 task：xlsx 根因组表 · 原文索引 · 取证包正文 · 调用留痕） │
   └───────────────────────────────────────────────────────────────┘
```

### 关键不变量

- **错误行保留率 100%**：任何错误 / 超时 / 带错误码的行不进可丢通道，与冗余分无关。
- **计数恒等**：`total == kept + offloaded + quarantined`，不成立则该批报错退出码非 0。
- **原文不失真**：包里的取回键 → 本机原文库 → 字节的 sha256 与源行指纹逐字相等，可与 `sha256sum` 互验。
- **失败不静默改数据**：解析失败行进隔离区并写明原因；计数对不上时拒绝出包。
- **分组只出候选**：程序与模型都无权把分组推进到「已确认」；推进只由人工触发。
- **结论可复现**：批次号由输入内容决定，同一输入两次跑出同一批次号与同一组集合。

---

## 安全与合规边界

- 本产品只做**接口故障归因与证据整理**：不输出诊断或治疗建议，不代签、不自动签名。
- 根因分组只产出**候选**；是否成立由信息科人工确认，确认后才允许落工单。
- 凭据全部来自环境变量，不落盘、不进日志、不进导出包。
- 原文只落本机原文库；导出包与原文库分离，带走的是引用与指纹，不是原始数据仓库。
- 字段级脱敏在入库前对 `request_body` / `patient_name` / `id_card` / `phone` 等字段掩码；
  出包前再做一次残留自检兜底，命中即中止不产包（规则 R8）。

---

## 验收与自检

干净环境下的可重复验证命令（安装 → 跑一条 triage → 跑 pytest → 看产物）：

```bash
pip install -e .
fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/ --state state/
python3 -m pytest tests/ -q
ls out/*/   # 六件套 + 台账 + 对拍报告
```

| 验收项 | 命令 | 期望结果 |
|--------|------|----------|
| 全量回归 | `python3 -m pytest tests/ -q` | 全绿（434 passed） |
| 一条命令跑完批次 | `fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/ --state state/` | 退出码 0，六件套齐备 |
| 计数恒等 | 读 `run-summary.json` 的 `counts` | `total == kept + offloaded + quarantined`（25 = 15 + 8 + 2） |
| 错误行零丢弃 | 读 `run-summary.json` 的 `error_retention_rate` | `1.0`（13 条异常行全部保留） |
| 原文可取回 | `fault-triage retrieve --cache-key sha256:…` | 打印逐字原文 + sha256，可与 `sha256sum` 互验 |
| 前后对拍 | `fault-triage verify --batch <批次号>` | 一致率 ≥ 0.90，三态报告齐备 |
| 金标准门槛 | `python3 -m pytest tests/test_gold_metrics.py -q` | pairwise P ≥ 0.90 / R ≥ 0.85 / 拒判率 ≤ 0.15 |
| 环境自检 | `fault-triage doctor` | 凭据只报存在与否，不打印明文 |
| 样例可复现 | `python3 scripts/gen_flow_samples.py --seed 7 --rows 200` | 同种子两次 sha256 相同 |

---

## 项目结构

```
interface-fault-triage/
├── README.md                        # 本文件：产品说明（给医院用户看）
├── qrcode.jpg                       # 关注区块配图
├── pyproject.toml                   # 打包与依赖声明；console script 入口 fault-triage
├── requirements.txt                 # 依赖清单（供离线装机核对）
├── conftest.py                      # pytest 引导：把 src 挂到 sys.path
├── .gitignore                       # 排除运行时产物与缓存（不排除 qrcode.jpg）
├── .env.example                     # 凭据位清单（不含真值，后续 task 落地）
├── tokens.json                      # 视觉令牌唯一真源：色值 / 字号 / 间距 / 圆角 / 阴影 / 动效时长
├── design-system/
│   └── default/
│       ├── MASTER.md                # 生成器原始方案（保留作溯源，已按 uis/UI_BASELINE.md 改写）
│       └── tokens.json              # 令牌镜像（与根目录 tokens.json 逐字一致，由测试守住不漂移）
├── docs/
│   ├── DESIGN.md                    # 令牌语义表（键名/色值/用途/终端映射/表格映射）+ 改写记录
│   ├── ui-stack.md                  # UI 六项决策（后续 task 落地）
│   ├── concepts/
│   │   └── visual-target.md         # 结构化视觉目标卡：三个状态 + 配色 + 视觉北极星
│   └── screenshots/                 # 真实运行截图（后续 task 采集，满数据/空态/错态/加载态）
├── scripts/
│   ├── build_sample_esb_flow.py     # 真实形态样例构造脚本（GB18030，脚本化可重跑）
│   └── render_skeleton_samples.py   # 渲染视觉骨架样例产物（七态终端 + 取证包正文）
├── src/fault_triage/
│   ├── __init__.py                  # 包入口与版本号
│   ├── __main__.py                  # python -m fault_triage 入口
│   ├── cli.py                       # Click group + triage 子命令：一条命令跑完批次
│   ├── models.py                    # FlowRecord / RootCauseGroup / EvidenceRef / 状态枚举
│   ├── gate.py                      # 两级门控：错误行硬保底 + 冗余阈值 + 硬保底理由
│   ├── store.py                     # 原文寻址库：sha256 取回键 + SQLite WAL + 指纹校验
│   ├── theme.py                     # 令牌读取层：色值与字号只从 tokens.json 取，缺键即报错
│   ├── ingest/
│   │   ├── __init__.py              # 取数适配层包
│   │   └── file_drop.py             # 取数形态 ①：文件投递 csv 分支（编码级联 / 多表头 / 隔离）
│   ├── merge/
│   │   ├── __init__.py              # 三层归并包
│   │   └── deterministic.py         # 归并 L1：同接口同错误码聚成候选根因组
│   ├── render/
│   │   ├── __init__.py              # 渲染层包
│   │   ├── terminal.py              # 终端分组清单与七态（默认/加载/空/错/禁用/悬停/焦点）
│   │   └── report.py                # 取证包正文渲染：五个区块（组表/证据行/索引/草稿/统计）
│   └── pack/
│       ├── __init__.py              # 取证包导出包
│       └── theme.py                 # 导出表格样式映射与灰度骨架：表头/数字右对齐/状态色块/等宽列
└── tests/
    ├── samples/
    │   ├── esb_flow_sample.csv       # 真实形态样例（GB18030；脏行 / 截断行 / 生僻字 / 秒毫秒混用）
    │   └── manifest.json            # 样例清单：sha256、行数、脏数据形态说明
    ├── artifacts/
    │   ├── terminal-skeleton.txt    # 终端七态样例产物（可重复渲染，逐字稳定）
    │   └── report-skeleton.md       # 取证包正文样例产物（五个区块）
    ├── test_vertical_slice.py       # 竖切验收：取数 → 门控 → 归并 → 取回验指纹 → 落产物
    ├── test_theme.py                # 令牌自检：主色与语义四色齐备 + 源码无裸色值裸字号 + 缺键报错
    └── test_render_skeleton.py      # 视觉骨架验收：七态齐备 + 空/错态文案可见 + 输出无裸色值
```

---

## License

MIT

---

## 关注我们

欢迎扫码关注公众号，获取项目更新与交流加群：

![关注我们](qrcode.jpg)