# 设计令牌 · 接口故障归因与原文检索

> **唯一真源**：项目根 **`tokens.json`**。
> `src/fault_triage/theme.py` 只从这里取值，`src/fault_triage/pack/theme.py` 把取值映射成
> 导出表格的 openpyxl 样式。**源码里不出现裸色值与裸字号**——缺一个令牌键就报错，
> 不静默退回默认样式（那正是基线要防的事）。
>
> 硬约束：`uis/UI_BASELINE.md` v1。生成器原始方案保留在 `design-system/default/MASTER.md`
> 供溯源，改写依据见第五节。

---

## 一、两套表面，一套令牌

本产品的可见面有两处，底色不同，因此令牌分两组，但**同源同文件**：

| 表面 | 谁在看 | 底色 | 令牌段 |
|------|--------|------|--------|
| 终端 | 信息科接口运维岗早班跑批时 | 深色（终端自身背景） | `terminal.color.*` / `terminal.sgr.*` |
| 导出表格 | 厂商工程师与主管在院内 WPS / Excel 里逐条复核 | 浅色（纸张） | `color.*` |

终端深色取 Phase 1 视觉目标卡（`docs/concepts/visual-target.md`），表格浅色取
`uis/UI_BASELINE.md` §四 的医院色板。两套各自算对比度，**不做深浅反相**（基线明令禁止）。

---

## 二、令牌语义表（表格表面 · `color.*`）

| 键名 | 色值 | 用途 | 终端映射 | 表格映射 |
|------|------|------|----------|----------|
| `color.primary` | `#0B5A73` | 机构识别色（深青）。只用于关键数据与确认态 | `terminal.sgr.accent` | 根因组「已确认」行状态块底色 |
| `color.on-primary` | `#FFFFFF` | 主色上的文字 | — | 状态块上的文字色 |
| `color.background` | `#F7F8F8` | 页面底（比纯白柔和） | — | 表格外的说明区底色 |
| `color.surface` | `#FFFFFF` | 卡片 / 表格底 | — | 表体底色（Excel 默认白，不覆写） |
| `color.surface-muted` | `#EEF1F3` | 弱化面：表头底、禁用态 | — | 表头行底色、「已归集」状态块底色 |
| `color.border` | `#E3E7EA` | 1px 分隔线 | — | 单元格边框线色 |
| `color.text` | `#1A1F24` | 主文字（不用纯黑） | `terminal.color.foreground` | 表体字色 |
| `color.text-muted` | `#5B6670` | 次要文字：说明、时间、来源 | `terminal.color.muted` | 等宽列（sha256 / 取回键）字色 |
| `color.text-placeholder` | `#98A2AC` | 占位与禁用文字 | — | 预留字段占位 |
| `color.success` | `#067647` | 通过、已闭环 | `terminal.sgr.success` | 「已开工单 / 厂商已认」状态块底色 |
| `color.on-success` | `#FFFFFF` | 成功态文字 | — | 成功态文字色 |
| `color.danger` | `#B42318` | 失败、必须处理 | `terminal.sgr.danger` | 「写回待处理 / 取数整批失败」状态块底色 |
| `color.on-danger` | `#FFFFFF` | 失败态文字 | — | 失败态文字色 |
| `color.warning` | `#B54708` | 待确认、临界 | `terminal.sgr.warning` | 「待人工归并」状态块底色 |
| `color.on-warning` | `#FFFFFF` | 警告态文字 | — | 警告态文字色 |
| `color.info` | `#175CD3` | 提示、说明 | `terminal.sgr.info` | 「候选根因组（待确认）」状态块底色 |
| `color.on-info` | `#FFFFFF` | 信息态文字 | — | 信息态文字色 |
| `color.focus-ring` | `#175CD3` | 焦点环（对比度 ≥3:1） | — | 不适用（表格无焦点概念） |

## 三、令牌语义表（终端表面 · `terminal.*`）

| 键名 | 值 | 用途 | 表格映射 |
|------|----|------|----------|
| `terminal.color.surface` | `#0F1115` | 终端底色参考值（不覆写终端自身背景） | — |
| `terminal.color.foreground` | `#E6E6E6` | 终端正文 | `color.text` |
| `terminal.color.muted` | `#7D8590` | 终端次要信息（计数小字、来源行） | `color.text-muted` |
| `terminal.color.accent` | `#4C9AFF` | 强调：取回键 | `color.primary` |
| `terminal.color.success` | `#3FB950` | 终端成功态 | `color.success` |
| `terminal.color.danger` | `#F85149` | 终端错误态 | `color.danger` |
| `terminal.color.warning` | `#D29922` | 终端警告态 | `color.warning` |
| `terminal.color.info` | `#8B949E` | 终端提示态 | `color.info` |
| `terminal.sgr.*` | `38;5;254` 等 | 256 色 ANSI 参数（不写死裸 ANSI 序列） | 不适用 |
| `terminal.columns` | `120` | 终端默认列宽 | — |
| `terminal.columns-min` / `columns-max` | `80` / `160` | 终端列宽验收区间（截图任务核对） | — |
| `terminal.row-height` / `row-height-dense` | `24px` / `20px` | 终端行高 | — |
| `terminal.indent` | `2` | 缩进格数 | — |

## 四、字体与版面令牌

| 令牌 | 取值 | 用途 |
|------|------|------|
| `font.family.sans` / `sans-windows` | `PingFang SC` / `微软雅黑` | 表格正文与表头（跨 macOS / Windows 院内机） |
| `font.family.mono` / `mono-windows` | `Menlo` / `Consolas` | sha256 与取回键列（逐字要能对上） |
| `font.stack-sans` / `stack-mono` | 中文系统栈 | 终端输出参考栈 |
| `font.size.*` | `11px / 12px / 13px / 14px / 16px / 20px / 26px / 32px` | 字号阶梯（基线 §二，基数 14） |
| `font.pt.*` | `8.25 / 9 / 9.75 / 10.5 / 12 / 15 / 19.5 / 24` | 同一阶梯的磅值，供 openpyxl 用（磅 = 像素 × 0.75） |
| `font.weight.*` | `400 / 500 / 600` | 只用三档（中文 700 以上会糊） |
| `font.line-height.*` | `1.25 / 1.5 / 1.35 / 1.1` | 标题 / 正文 / 表格 / 数字 |
| `space.1`–`space.10` | `4px`–`40px` | 间距栅格（4 基数、8 主格） |
| `radius.sm/md/lg/full` | `4px / 6px / 8px / 999px` | 圆角（按钮 6px） |
| `shadow.card/overlay/modal` | 三级阴影 | 三级：卡片 / 浮层 / 模态 |
| `table.column-width-min/max/pad` | `8.0 / 48.0 / 2.0` | 导出表格列宽区间与留白 |
| `table.row-height` / `header-row-height` | `18.0 / 22.0` | 导出表格行高 |
| `motion.dur-1`–`dur-4` | `120ms / 180ms / 240ms / 320ms` | 四档时长**只登记不启用** |

---

## 五、改写记录（相对生成器原始方案，改了什么、依据基线哪一条）

生成器原始方案见 `design-system/default/MASTER.md`（保留作溯源）。按
`uis/UI_BASELINE.md` 逐项改写如下：

| # | 改了什么 | 生成器原值 | 改后 | 依据 |
|---|----------|-----------|------|------|
| 1 | 主题由「暗色 OLED 绿」改为**表格浅色 + 终端深色两套表面** | 单一暗色（`#0F172A` 底 / `#16A34A` 主色） | 表格浅色 `#F7F8F8` 底、`#0B5A73` 深青主色；终端深色 `#0F1115` 底 | 基线 §四「主色只用于主按钮、选中态、关键数据，不要给主色配大面积背景」「深色模式必须走独立令牌」 |
| 2 | 主色由饱和绿改为**机构识别色深青** | `#16A34A` | `#0B5A73` | 基线 §四「主色：默认取机构识别色（多数医院是深青或深蓝）」 |
| 3 | 语义四色改为基线指定值 | 仅 `destructive` / `accent` 两色 | `danger #B42318` / `warning #B54708` / `success #067647` / `info #175CD3` | 基线 §四语义四色表 |
| 4 | 补齐中性色阶（页面 / 卡片 / 分隔线 / 三级文字） | 无 | `#F7F8F8` / `#FFFFFF` / `#E3E7EA` / `#1A1F24` / `#5B6670` / `#98A2AC` | 基线 §四「中性色（任何医院产品都先建立这一层）」 |
| 5 | 字体由 `JetBrains Mono` 改为**中文系统栈** | JetBrains Mono | `PingFang SC` / `微软雅黑` + 等宽 `Menlo` / `Consolas` | 基线 §二中文系统字体栈；生成器自带的「Google Fonts 引入」不采用（院内网出不去） |
| 6 | 字号阶梯由生成器自拟改为**基线八档**（基数 14） | 无 | `11 / 12 / 13 / 14 / 16 / 20 / 26 / 32 px`，另存同阶梯磅值 | 基线 §二字号阶梯表 |
| 7 | 间距由 `4/8/16/24/32/48/64` 改为**基线 4 基数八档** | 七档 | `4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 px` | 基线 §三间距与栅格表 |
| 8 | 补齐圆角与三级阴影 | 阴影四档但无圆角令牌 | `radius` 四档 + `shadow.card/overlay/modal` | 技能书 UI 质量条「圆角与阴影分卡片/浮层/模态三级」 |
| 9 | 动效**全登记、启用 0 处** | 生成器给了 300–450ms 交错动画与 GSAP 示例 | 四档 `120/180/240/320ms` 登记在案，`motion.enabled = false` | 基线 §六；本产品终端与表格形态**无悬停、无视图过渡** |
| 10 | 去掉 `backdrop-filter` 毛玻璃与 `transition: all` 全量过渡 | 生成器组件示例含毛玻璃与全量过渡 | 不采用（终端与 xlsx 都无此能力） | 基线 §四禁止「渐变做页面背景，霓虹描边，玻璃拟态」 |
| 11 | 状态色**不单独承载含义** | 生成器以颜色区分状态 | 状态一律**带文字**（`merged_candidate` / `pending_manual_merge` 等原文），颜色只作辅助 | 基线 §四「用颜色单独承载含义…状态必须同时有图标或文字（WCAG 1.4.1）」 |
| 12 | 数字列右对齐 + 等宽 | 生成器未约束 | `number_alignment()` 右对齐、`mono_font()` 等宽、`font.pt` 磅值 | 基线 §二「所有表格数值列…必须 tabular-nums」 |
| 13 | 令牌落到**单一文件**并写死路径 | 生成器输出散在 `design-system/default/` | 真源 `interface-fault-triage/tokens.json`，读取方 `theme.py`，表格映射方 `pack/theme.py` | 技能书「令牌先行」；任务 2 步骤 2–4 |

---

## 六、落地与自检

```bash
# 令牌自检（主色 + 语义四色齐备、缺键即报错）
PYTHONPATH=src python3 -c "from fault_triage.theme import get_theme; t=get_theme(); t.check_complete(); print(t.semantic_colors())"

# 令牌相关测试
python3 -m pytest tests/test_theme.py -q
```

**不通过就算未完成**：源码出现裸色值 / 裸字号，或令牌缺主色与语义四色。
