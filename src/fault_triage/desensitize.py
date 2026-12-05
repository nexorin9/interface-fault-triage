"""字段级脱敏与出包前残留自检（规则 R8）。

依据国务院令第735号《医疗保障基金使用监督管理条例》第二十四条：共享数据
使用全过程要可管可控。原始报文可能带患者标识（住院号、姓名片段），取证包
不能带出去——脱敏在**入库前**做（原文库只留脱敏后内容与其 sha256），出包前
再做一次残留自检兜底。自检不可绕过：命中即报错，列出文件与行号，不产包。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

__all__ = [
    "MASK",
    "SENSITIVE_FIELDS",
    "Finding",
    "ResidualSensitiveError",
    "is_sensitive_key",
    "mask_value",
    "desensitize_text",
    "desensitize_record",
    "prepare_for_storage",
    "scan_text",
    "scan_export_dir",
    "assert_clean_export_dir",
]

#: 掩码占位符：不得随包外发原值。
MASK = "***REDACTED***"

#: 脱敏白名单的反面：这些字段（含中英文别名）入库前一律掩码。
SENSITIVE_FIELDS = (
    "request_body",
    "patient_name",
    "id_card",
    "idcard",
    "phone",
    "mobile",
    "patient_id",
    "name",
    "password",
    "token",
    "secret",
    "authorization",
    "姓名",
    "患者姓名",
    "身份证",
    "身份证号",
    "手机号",
    "住院号",
)

_FIELD_ALTERNATION = "|".join(re.escape(name) for name in SENSITIVE_FIELDS)
# 字段名后跟 : 或 = 才算「敏感字段出现」，避免正文里普通词误报。
_FIELD_PATTERN = re.compile(
    rf"(?i)({_FIELD_ALTERNATION})\s*[:：=＝]\s*\"?([^\s\",}}\]\n]+)"
)
_LONG_DIGITS = re.compile(r"(?<!\d)\d{15,}(?!\d)")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_HEX_TOKEN = re.compile(r"\bsha256:[0-9a-fA-F]{64}\b|\b[0-9a-fA-F]{64}\b")

#: 扫描哪些文本产物（xlsx / sqlite3 等二进制不扫，避免误命中随机字节）。
TEXT_SUFFIXES = frozenset(
    {".csv", ".tsv", ".md", ".json", ".jsonl", ".txt", ".log",
     ".yaml", ".yml", ".xml", ".html", ".ini", ".cfg"}
)


@dataclass(frozen=True)
class Finding:
    """一处残留命中：文件 + 行号 + 命中模式 + 脱敏后的片段。"""

    file: str
    line_no: int
    pattern: str
    snippet: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line_no} 命中 {self.pattern}：{self.snippet}"


class ResidualSensitiveError(RuntimeError):
    """出包前残留自检命中；带全部命中位置，供人工逐条补规则。"""

    def __init__(self, findings: Iterable[Finding]) -> None:
        self.findings = list(findings)
        lines = "\n".join(f"  - {f}" for f in self.findings)
        super().__init__(
            f"出包前残留自检命中 {len(self.findings)} 处，禁止出包：\n{lines}"
            "\n请补齐脱敏规则后重跑（自检不可绕过）。"
        )


def _is_sensitive_key(key: Any) -> bool:
    name = str(key).strip().lower()
    return any(field.lower() == name for field in SENSITIVE_FIELDS)


def is_sensitive_key(key: Any) -> bool:
    """字段名是否在敏感清单内（精确匹配，大小写不敏感）。"""
    return _is_sensitive_key(key)


def mask_value(value: Any = None) -> str:
    """敏感字段的入库值：一律替换为掩码。"""
    return MASK


def _protect_hex(text: str) -> tuple[str, list[str]]:
    """临时保护 sha256 / 取回键，避免长数字串规则误伤指纹列。"""
    tokens: list[str] = []

    def stash(match: re.Match[str]) -> str:
        tokens.append(match.group(0))
        return f"\x00HEX{len(tokens) - 1}\x00"

    return _HEX_TOKEN.sub(stash, text), tokens


def _restore_hex(text: str, tokens: list[str]) -> str:
    for index, token in enumerate(tokens):
        text = text.replace(f"\x00HEX{index}\x00", token)
    return text


def desensitize_text(text: str) -> str:
    """掩码一段文本中的敏感字段值、手机号、身份证号与长数字串。"""
    protected, tokens = _protect_hex(text)
    protected = _FIELD_PATTERN.sub(lambda m: f"{m.group(1)}={MASK}", protected)
    protected = _ID_CARD.sub(MASK, protected)
    protected = _PHONE.sub(MASK, protected)
    protected = _LONG_DIGITS.sub(MASK, protected)
    return _restore_hex(protected, tokens)


def desensitize_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """字段白名单 + 掩码：敏感字段整体掩码，其余字段递归处理。"""
    result: dict[str, Any] = {}
    for key, value in record.items():
        if _is_sensitive_key(key):
            result[key] = MASK
        elif isinstance(value, Mapping):
            result[key] = desensitize_record(value)
        elif isinstance(value, list):
            result[key] = [
                desensitize_record(v) if isinstance(v, Mapping)
                else desensitize_text(v) if isinstance(v, str)
                else v
                for v in value
            ]
        elif isinstance(value, str):
            result[key] = desensitize_text(value)
        else:
            result[key] = value
    return result


def prepare_for_storage(payload: str | bytes | Mapping[str, Any]) -> str:
    """入库前脱敏：JSON 对象按字段处理，纯文本按模式处理。返回脱敏后文本。"""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if isinstance(payload, Mapping):
        return json.dumps(desensitize_record(payload), ensure_ascii=False)
    text = str(payload)
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(parsed, Mapping):
                return json.dumps(desensitize_record(parsed), ensure_ascii=False)
            if isinstance(parsed, list):
                return json.dumps(
                    [desensitize_record(v) if isinstance(v, Mapping) else v for v in parsed],
                    ensure_ascii=False,
                )
    return desensitize_text(text)


def scan_text(text: str, *, file: str = "<text>") -> list[Finding]:
    """按敏感字段名 + 手机号 / 身份证 / 长数字串模式扫描一段文本。"""
    protected, tokens = _protect_hex(text)
    findings: list[Finding] = []
    for line_no, line in enumerate(protected.splitlines(), start=1):
        hits: list[tuple[str, str]] = []
        for match in _FIELD_PATTERN.finditer(line):
            hits.append((f"敏感字段 {match.group(1)}", match.group(0)))
        for match in _ID_CARD.finditer(line):
            hits.append(("身份证号格式", match.group(0)))
        for match in _PHONE.finditer(line):
            hits.append(("手机号格式", match.group(0)))
        for match in _LONG_DIGITS.finditer(line):
            hits.append(("长数字串", match.group(0)))
        for pattern, hit in hits:
            snippet = desensitize_text(_restore_hex(hit, tokens))
            findings.append(Finding(file=file, line_no=line_no, pattern=pattern, snippet=snippet))
    return findings


def scan_export_dir(path: str | Path) -> list[Finding]:
    """扫描导出目录的全部文本产物；命中汇总返回（不修改任何文件）。"""
    root = Path(path)
    if not root.is_dir():
        return []
    findings: list[Finding] = []
    for file in sorted(root.rglob("*")):
        if not file.is_file():
            continue
        if file.suffix.lower() not in TEXT_SUFFIXES and file.suffix != "":
            continue
        try:
            text = file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue  # 二进制或不可读文件不参与文本扫描
        findings.extend(scan_text(text, file=str(file.relative_to(root))))
    return findings


def assert_clean_export_dir(path: str | Path) -> None:
    """出包前残留自检：命中即抛错。导出流程必须调用且不可绕过。"""
    findings = scan_export_dir(path)
    if findings:
        raise ResidualSensitiveError(findings)
