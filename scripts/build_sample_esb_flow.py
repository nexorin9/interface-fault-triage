#!/usr/bin/env python3
"""构建真实形态的 ESB 导出流水样例（确定性，可重跑）。

样例 ``tests/samples/esb_flow_sample.csv`` 按 **GB18030** 编码落盘——院内
ESB 导出的中文文件常是 GB18030 而不是 UTF-8，取数层必须走编码级联回退。

样例里刻意保留的现场脏数据：

| 现场现象 | 在样例中的位置 |
|---------|--------------|
| 多表头（前两行是说明性文字，列名在第三行） | 文件开头 |
| 空行 | 数据区中间 |
| 列数多出（脏行） | ``04:40:00Z`` 那行 |
| 末行截断（写坏了） | 文件最后一行 |
| GB18030 生僻字 | ``编码转换失败`` 那行（𠮷 龘 齾） |
| 秒 / 毫秒混用的耗时 | ``1.5 s`` / ``30.0 s`` / ``86 ms`` |
| 状态取值各家不同 | ``200`` / ``OK`` / ``ERROR`` / ``TIMEOUT`` / ``500`` |
| 引号内换行的多行错误描述 | ``推送失败：下游报告服务返回 500`` 那条 |

本脚本**不产出** ``tests/gold/``：金标准必须人工标注，生成器造的数据只能进
``tests/samples/`` 与 ``tests/stress/``。

用法::

    python3 scripts/build_sample_esb_flow.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "tests" / "samples"
SAMPLE_NAME = "esb_flow_sample.csv"
ENCODING = "gb18030"

HEADER_BLOCK = [
    "ESB 每日接口调用流水导出,,,,,,,,,,",
    '"导出说明：统计范围 2026-11-19 00:00 至 08:00；导出人 esb-ops",,,,,,,,,,',
    "调用时间,接口编码,方向,状态,耗时,耗时单位,错误码,错误信息,链路ID,原始报文引用,来源系统",
]

DATA_ROWS = [
    "2026-11-19T00:12:04Z,HIS-001-门诊挂号,OUTBOUND,200,86,ms,,,tr-20261119-0001,,ESB-GW-01",
    "2026-11-19T00:13:11Z,HIS-001-门诊挂号,OUTBOUND,200,92,ms,,,tr-20261119-0002,,ESB-GW-01",
    "2026-11-19T00:15:47Z,HIS-001-门诊挂号,OUTBOUND,200,88,ms,,,tr-20261119-0003,,ESB-GW-01",
    "2026-11-19T00:16:02Z,HIS-001-门诊挂号,OUTBOUND,200,91,ms,,,tr-20261119-0004,,ESB-GW-01",
    "2026-11-19T00:21:38Z,HIS-001-门诊挂号,OUTBOUND,200,1.5,s,,,tr-20261119-0005,,ESB-GW-01",
    "2026-11-19T00:33:09Z,LIS-005-标本条码,INBOUND,OK,74,ms,,,tr-20261119-0006,,ESB-GW-01",
    "2026-11-19T00:41:55Z,LIS-005-标本条码,INBOUND,OK,69,ms,,,tr-20261119-0007,,ESB-GW-01",
    "2026-11-19T01:02:44Z,HIS-002-住院入参,OUTBOUND,ERROR,3200,ms,E1001,数据库连接超时：目标库 HIS-CORE-01 第 3 次重试仍失败,tr-20261119-0008,raw-20261119-0008,ESB-GW-01",
    "2026-11-19T01:03:12Z,HIS-002-住院入参,OUTBOUND,ERROR,3180,ms,E1001,数据库连接超时：目标库 HIS-CORE-01 第 4 次重试仍失败,tr-20261119-0009,raw-20261119-0009,ESB-GW-01",
    "2026-11-19T01:05:47Z,HIS-002-住院入参,OUTBOUND,ERROR,3410,ms,E1001,数据库连接超时：目标库 HIS-CORE-02 第 1 次重试仍失败,tr-20261119-0010,raw-20261119-0010,ESB-GW-01",
    "2026-11-19T01:07:03Z,HIS-002-住院入参,OUTBOUND,ERROR,3390,ms,E1001,数据库连接超时：目标库 HIS-CORE-01 第 5 次重试仍失败,tr-20261119-0011,raw-20261119-0011,ESB-GW-01",
    "2026-11-19T02:11:30Z,HIS-002-住院入参,OUTBOUND,TIMEOUT,30.0,s,E2002,上游超时：等待 结算-0031 超过 30000 ms,tr-20261119-0012,raw-20261119-0012,ESB-GW-01",
    "2026-11-19T02:14:19Z,HIS-002-住院入参,OUTBOUND,TIMEOUT,30.0,s,E2002,上游超时：等待 结算-0031 超过 30000 ms,tr-20261119-0013,raw-20261119-0013,ESB-GW-01",
    "2026-11-19T02:22:08Z,LIS-010-检验回传,OUTBOUND,ERROR,1520,ms,E1001,回写失败：检验系统返回报文缺少 patientName 字段,tr-20261119-0014,raw-20261119-0014,ESB-GW-02",
    "2026-11-19T02:23:55Z,LIS-010-检验回传,OUTBOUND,ERROR,1490,ms,E1001,回写失败：检验系统返回报文缺少 patientName 字段,tr-20261119-0015,raw-20261119-0015,ESB-GW-02",
    "2026-11-19T02:31:40Z,HIS-003-医保结算,OUTBOUND,TIMEOUT,30.0,s,,医保结算前置机无响应（无错误码）,tr-20261119-0016,raw-20261119-0016,ESB-GW-01",
    "2026-11-19T02:35:02Z,HIS-003-医保结算,OUTBOUND,TIMEOUT,29.5,s,,医保结算前置机无响应（无错误码）,tr-20261119-0017,raw-20261119-0017,ESB-GW-01",
    "2026-11-19T03:02:11Z,HIS-004-报告推送,OUTBOUND,500,880,ms,E3300,推送失败：下游报告服务返回 500,tr-20261119-0018,raw-20261119-0018,ESB-GW-02",
    "2026-11-19T03:44:27Z,HIS-004-报告推送,OUTBOUND,ERROR,760,ms,E5001,编码转换失败：报告标题含生僻字 𠮷 龘 齾，GB18030 转 UTF-8 丢失,tr-20261119-0019,raw-20261119-0019,ESB-GW-02",
    "2026-11-19T04:02:10Z,HIS-004-报告推送,OUTBOUND,ERROR,880,ms,E3300,\"推送失败：下游报告服务返回 500\n详细：报告编号 R20261119001 已被占用\",tr-20261119-0020,raw-20261119-0020,ESB-GW-02",
    "2026-11-19T04:15:33Z,HIS-005-门诊收费,OUTBOUND,200,120,ms,E1001,收费成功但上游返回告警码,tr-20261119-0021,raw-20261119-0021,ESB-GW-01",
    "2026-11-19T04:31:00Z,HIS-001-门诊挂号,OUTBOUND,200,83,ms,,,tr-20261119-0022,,ESB-GW-01",
    "2026-11-19T04:32:44Z,HIS-001-门诊挂号,OUTBOUND,200,87,ms,,,tr-20261119-0023,,ESB-GW-01",
    # 脏行：列数比表头多出且非空 ⇒ 隔离，不静默丢
    "2026-11-19T04:40:00Z,HIS-002-住院入参,OUTBOUND,ERROR,4100,ms,E1001,连接池耗尽,tr-20261119-0024,raw-20261119-0024,ESB-GW-01,多余字段",
    # 空行：现场导出常见，不计入总行数
    "",
    # 末行被写坏：列数对不上 ⇒ 隔离
    "2026-11-19T05:03:11Z,HIS-002-住院入参,OUTBOUND,ERROR,2700,ms,E1001,目标库 HIS-",
]


def build_text() -> str:
    return "\n".join(HEADER_BLOCK + DATA_ROWS)


def main() -> int:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    text = build_text()
    payload = text.encode(ENCODING)
    target = SAMPLES_DIR / SAMPLE_NAME
    target.write_bytes(payload)

    digest = hashlib.sha256(payload).hexdigest()
    physical_lines = payload.count(b"\n") + (0 if payload.endswith(b"\n") else 1)
    data_rows = len(DATA_ROWS)

    manifest_path = SAMPLES_DIR / "manifest.json"
    manifest = {
        "generator": "scripts/build_sample_esb_flow.py",
        "note": "样例由确定性脚本构造，无随机数；金标准不得由本脚本产出。",
        "files": [
            {
                "name": SAMPLE_NAME,
                "encoding": ENCODING,
                "sha256": digest,
                "bytes": len(payload),
                "physical_lines": physical_lines,
                "data_rows": data_rows,
                "dirty_shapes": [
                    "多表头：前两行说明性文字，列名在第三行",
                    "空行 1 处",
                    "脏行 1 处（列数多出）",
                    "末行截断 1 处（列数对不上）",
                    "GB18030 生僻字 1 处",
                    "耗时秒 / 毫秒混用",
                    "状态取值混用 200 / OK / ERROR / TIMEOUT / 500",
                    "引号内换行的多行错误描述 1 处",
                ],
            }
        ],
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已写出 {target}（{ENCODING}，sha256={digest[:16]}…，物理行 {physical_lines}）")
    print(f"已写出 {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
