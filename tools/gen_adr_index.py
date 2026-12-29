"""Generate docs/adr/README.md from each ADR's front-matter (Q4).

Front-matter is the single source of truth for status/date/supersede links; the index
table used to be hand-edited and drifted (0004/0014 still said "已确认草案" after shipping).
``--check`` exits 1 when the committed index differs, so CI can enforce the generated form.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ADR_DIR = ROOT / "docs" / "adr"
INDEX = ADR_DIR / "README.md"

INTRO = """# sc2_agent_next 决策记录（ADR）

本目录记录重构的架构决策。每个文件只写：背景、决定、边界、反例、验收标准。
正式代码开始前，请先审阅以下文档。

> 索引由 `python tools/gen_adr_index.py` 生成，状态/日期来自每个 ADR 的 front-matter。
> 现行架构见 `../ARCHITECTURE.md`；当前门禁见 `../STATUS.md`。

| 编号 | 决策 | 状态 | 日期 |
|---|---|---|---|
"""

USAGE = """
## 使用方式

- 状态：草案待审 → 已确认 → 已实现 → 已废弃 / 部分实现。
- **状态必须跟实现同步推进**：代码已发布而 ADR 仍写"草案/尚未实现"属于文档缺陷。
- 如果讨论推翻某条决定，追加新 ADR 并标记旧 ADR 已废弃，不原地改写历史。
- 修改本文件请改对应 ADR 的 front-matter 后运行 `python tools/gen_adr_index.py`；
  `--check` 模式下索引与 front-matter 不一致会 exit 1。
"""


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Parse the leading ``---`` block into a flat string dict (no YAML dependency)."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    fields: dict[str, str] = {}
    for index in range(1, len(lines)):
        line = lines[index].strip()
        if line == "---":
            return fields, "\n".join(lines[index + 1 :]) + ("\n" if text.endswith("\n") else "")
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return {}, text  # unterminated front-matter: treat as none


def _heading(body: str) -> str | None:
    for line in body.splitlines():
        match = re.match(r"^#\s+ADR-(\d{4})\s*[:：]?\s*(.*)$", line.strip())
        if match:
            return match.group(2).strip()
    return None


def load_entries(adr_dir: Path = ADR_DIR) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in sorted(adr_dir.glob("0*.md")):
        number = path.name[:4]
        fields, body = parse_front_matter(path.read_text(encoding="utf-8"))
        title = fields.get("title") or _heading(body) or path.stem.replace("-", " ")
        entries.append(
            {
                "number": number,
                "title": title,
                "status": fields.get("status") or "未标注（请补 front-matter）",
                "date": fields.get("date") or "",
                "superseded_by": fields.get("superseded_by") or "",
                "path": path,
            }
        )
    return entries


def render_index(entries: list[dict[str, Any]]) -> str:
    lines = [INTRO.rstrip("\n")]
    for entry in entries:
        status = entry["status"]
        if entry["superseded_by"]:
            status = f"{status}；由 {entry['superseded_by']} 取代"
        lines.append(f"| {entry['number']} | {entry['title']} | {status} | {entry['date']} |")
    return "\n".join(lines) + "\n" + USAGE


def check(adr_dir: Path = ADR_DIR, index: Path = INDEX) -> bool:
    return index.is_file() and index.read_text(encoding="utf-8") == render_index(load_entries(adr_dir))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 if README.md is stale")
    args = parser.parse_args(argv)
    rendered = render_index(load_entries())
    if args.check:
        if check():
            print("adr index: up to date")
            return 0
        print("adr index: stale; run `python tools/gen_adr_index.py`", file=sys.stderr)
        return 1
    INDEX.write_text(rendered, encoding="utf-8")
    print(f"wrote {INDEX.relative_to(ROOT)} ({len(load_entries())} ADRs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
