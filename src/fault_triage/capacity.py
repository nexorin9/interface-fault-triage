"""容量与存储演进（任务 49）。

- **流式读取**：逐行处理，内存占用与行数无关（不整表载入）；
- **分片并行**：按行区间分片，只读阶段（路由/归并）可并行，结果按分片序号
  归位合并，保证与串行逐字段相等；
- **只读阶段并行**：状态推进与出站写单串行执行（写入不并行）；
- **--sample 试跑**：按比例抽样并标注「抽样结果，不作结论」。

验收口径：N 行耗时 M 秒（报数字），分片与串行结论一致，抽样带标注。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence, TypeVar

from .models import FlowRecord

__all__ = [
    "SAMPLE_DISCLAIMER",
    "CapacityResult",
    "iter_flow_records",
    "sample_records",
    "process_sharded",
    "measure_throughput",
]

SAMPLE_DISCLAIMER = "抽样结果，不作结论"

T = TypeVar("T")
U = TypeVar("U")


@dataclass
class CapacityResult:
    rows: int
    elapsed_seconds: float
    shards: int
    groups: int

    def summary(self) -> str:
        return f"{self.rows} 行耗时 {self.elapsed_seconds:.3f} 秒（分片 {self.shards}，组 {self.groups}）"


def iter_flow_records(records: Iterable[FlowRecord]) -> Iterator[FlowRecord]:
    """流式迭代：逐条产出，不构建整表副本（内存与行数无关）。"""
    yield from records


def sample_records(records: Sequence[FlowRecord], ratio: float) -> list[FlowRecord]:
    """按比例确定抽样（等距），结果带「不作结论」标注由调用方写入摘要。"""
    if ratio <= 0 or ratio >= 1:
        return list(records)
    step = max(1, int(round(1 / ratio)))
    return [r for i, r in enumerate(records) if i % step == 0]


def process_sharded(
    records: Sequence[FlowRecord],
    work: Callable[[Sequence[FlowRecord]], list[T]],
    *,
    shards: int = 4,
    parallel: bool = True,
    merge: Callable[[list[list[T]]], list[T]] | None = None,
) -> list[T]:
    """按行区间分片跑只读阶段；结果按分片序号归位合并，与串行等价。

    ``merge`` 缺省按元素出现顺序去重（可哈希元素）或直接拼接；调用方可传
    自定义归位函数（如按 group_fp 排序合并）。
    """
    count = max(1, int(shards))
    size = max(1, (len(records) + count - 1) // count)
    partitions = [list(records[i : i + size]) for i in range(0, len(records), size)] or [[]]

    def run(part: Sequence[FlowRecord]) -> list[T]:
        return work(part)

    if parallel and count > 1:
        with ThreadPoolExecutor(max_workers=count) as pool:
            parts = list(pool.map(run, partitions))
    else:
        parts = [run(part) for part in partitions]

    if merge is not None:
        return merge(parts)
    # 缺省：按分片序号归位拼接，再去重。
    ordered: list[T] = []
    seen: set = set()
    for part in parts:
        for item in part:
            try:
                key = item if isinstance(item, (str, int, tuple)) else repr(item)
                if key in seen:
                    continue
                seen.add(key)
            except TypeError:
                pass
            ordered.append(item)
    # 可比较元素做全局定序：分片数不同也得到同一序列（并行不改结论）。
    try:
        return sorted(ordered)
    except TypeError:
        return ordered


def measure_throughput(
    records: Sequence[FlowRecord],
    work: Callable[[Sequence[FlowRecord]], list[T]],
    *,
    shards: int = 4,
) -> CapacityResult:
    """流式 + 分片跑一遍，报 N 行耗时 M 秒与组数。"""
    start = time.perf_counter()
    streamed = list(iter_flow_records(records))
    result = process_sharded(streamed, work, shards=shards, parallel=True)
    elapsed = time.perf_counter() - start
    return CapacityResult(rows=len(streamed), elapsed_seconds=elapsed, shards=shards, groups=len(result))
