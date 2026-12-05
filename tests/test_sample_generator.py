"""任务 31 S3/S4：生成器可复现、规模可控、脏形态齐备、断网降级。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fetch_public_samples as fetch  # noqa: E402
import gen_flow_samples as gen  # noqa: E402

ROWS = 24


def _files(out_dir: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(out_dir.iterdir()) if p.is_file()}


def _manifest(out_dir: Path) -> dict:
    return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))


class _FakeResponse:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return self._data


def test_same_seed_twice_produces_identical_bytes(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    gen.generate(seed=42, rows=ROWS, out=a)
    gen.generate(seed=42, rows=ROWS, out=b)
    files_a, files_b = _files(a), _files(b)
    assert files_a.keys() == files_b.keys()
    for name in files_a:
        assert hashlib.sha256(files_a[name]).digest() == hashlib.sha256(files_b[name]).digest(), (
            f"同种子两次生成的文件 {name} 不一致"
        )


def test_different_seed_produces_different_files(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    gen.generate(seed=42, rows=ROWS, out=a)
    gen.generate(seed=43, rows=ROWS, out=b)
    assert _files(a)["flow_seed42_24.jsonl"] != _files(b)["flow_seed43_24.jsonl"]
    assert _manifest(a)["seed"] == 42 and _manifest(b)["seed"] == 43


def test_three_formats_and_manifest(tmp_path: Path) -> None:
    out = tmp_path / "out"
    gen.generate(seed=7, rows=ROWS, out=out)
    names = set(_files(out))
    assert {
        "flow_seed7_24.jsonl", "flow_seed7_24.csv", "flow_seed7_24.xlsx", "manifest.json",
    } <= names
    for name in ("flow_seed7_24.jsonl", "flow_seed7_24.csv", "flow_seed7_24.xlsx"):
        assert (out / name).stat().st_size > 0


def test_manifest_records_rows_sha256_and_seed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    manifest = gen.generate(seed=9, rows=ROWS, out=out)
    assert manifest["seed"] == 9 and manifest["rows"] == ROWS
    assert len(manifest["files"]) == 3
    for entry in manifest["files"]:
        payload = (out / entry["name"]).read_bytes()
        assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
        assert entry["rows"] == ROWS
        assert entry["seed"] == 9
        assert entry["bytes"] == len(payload)
        assert entry["physical_lines"] >= ROWS


def test_dirty_shapes_present_in_csv_and_jsonl(tmp_path: Path) -> None:
    out = tmp_path / "out"
    gen.generate(seed=11, rows=ROWS, out=out)
    text = (out / "flow_seed11_24.csv").read_bytes().decode("gb18030")
    lines = text.splitlines()

    # 多表头：前两行说明，第三行才是列名
    assert "GENFLOW" in lines[0] and "seed=11" in lines[0]
    assert "生成说明" in lines[1]
    assert lines[2].startswith("case_id,调用时间,接口编码")

    # GB18030 生僻字、秒毫秒混用、额外列、字段缺失、空行、末行截断、多行描述
    assert all(ch in text for ch in ("𠮷", "龘", "齾"))
    assert ",ms," in text and ",s," in text
    assert "额外列（列数多于表头）" in text
    assert any(line.startswith("STRESS-S11-000003,") and line.count(",") < 10 for line in lines)
    assert "STRESS-S11-000006," not in text
    assert lines[-1].startswith("STRESS-S11-000024,") and not lines[-1].endswith("GENFLOW-GW-01")
    assert "详细：报告编号" in text

    records = [
        json.loads(line)
        for line in (out / "flow_seed11_24.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == ROWS + 2
    assert {r["case_id"] for r in records} == {
        *(f"STRESS-S11-{i:06d}" for i in range(1, ROWS + 1)),
        "STRESS-S11-H0001", "STRESS-S11-H0002",
    }
    assert any(r.get("dirty") == "truncated" for r in records)


def test_fetch_falls_back_on_connection_error(tmp_path: Path, monkeypatch) -> None:
    def boom(url, timeout=None):
        raise OSError("network is unreachable")

    monkeypatch.setattr(fetch, "urlopen", boom)
    out = tmp_path / "fallback"
    rc = fetch.main([
        "--url", "https://example.invalid/esb-samples.jsonl",
        "--out", str(out), "--seed", "5", "--rows", str(ROWS),
    ])
    assert rc == 0, "断网时退出码仍应为 0"
    log = (out / "fetch_public_samples.log").read_text(encoding="utf-8")
    assert "网络不可用" in log and "回落本地合成" in log
    assert (out / f"flow_seed5_{ROWS}.csv").is_file()
    assert not list(out.glob("public_sample_*.jsonl"))


def test_fetch_prefers_public_source_when_reachable(tmp_path: Path, monkeypatch) -> None:
    payload = (b'{"case_id":"PUB-1","input":"public row"}\n'
               b'{"case_id":"PUB-2","input":"another public row"}\n')
    monkeypatch.setattr(fetch, "urlopen", lambda url, timeout=None: _FakeResponse(payload))
    out = tmp_path / "public"
    rc = fetch.main([
        "--url", "https://example.invalid/esb-samples.jsonl",
        "--out", str(out), "--seed", "5", "--rows", str(ROWS),
    ])
    assert rc == 0
    assert (out / "public_sample_seed5.jsonl").is_file()
    assert not list(out.glob("flow_seed*.csv"))
    assert "公开样例获取成功" in (out / "fetch_public_samples.log").read_text(encoding="utf-8")


def test_fetch_without_url_falls_back(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ESB_PUBLIC_SAMPLE_URL", raising=False)
    monkeypatch.setattr(
        fetch, "urlopen",
        lambda url, timeout=None: (_ for _ in ()).throw(AssertionError("不应发起网络请求")),
    )
    out = tmp_path / "no_url"
    rc = fetch.main(["--out", str(out), "--seed", "6", "--rows", str(ROWS)])
    assert rc == 0
    log = (out / "fetch_public_samples.log").read_text(encoding="utf-8")
    assert "未配置公开样例地址" in log and "回落本地合成" in log
