#!/usr/bin/env python3
"""把 WorkBuddy 格式的 agents/*.md 同步为 Codex 的 .codex/agents/*.toml。

单一事实源是 agents/*.md（YAML frontmatter + 正文）。本脚本只做格式转换，
不改写内容；md 改了重跑一次即可，输出是幂等的。

用法：
    python3 scripts/sync-adapters.py          # 生成 .codex/agents/*.toml
    python3 scripts/sync-adapters.py --check  # 只校验是否与 md 同步（CI 用）

退出码：0 成功/同步；1 有差异或解析失败。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
AGENT_DIR = ROOT / "agents"
OUT_DIR = ROOT / ".codex" / "agents"


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """只取 name / description 两个单行字段，其余（displayName/profession 等）不需要。"""
    if not text.startswith("---"):
        raise ValueError("缺少 YAML frontmatter")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("frontmatter 未闭合")
    front, body = parts[1], parts[2]

    meta: dict[str, str] = {}
    for key in ("name", "description"):
        m = re.search(rf"^{key}:\s*(.+?)\s*$", front, re.MULTILINE)
        if not m:
            raise ValueError(f"frontmatter 缺少 {key}")
        value = m.group(1).strip()
        if value.startswith('"') and value.endswith('"'):
            value = json.loads(value)  # 处理转义
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        meta[key] = value
    return meta, body.lstrip("\n")


def toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def toml_multiline(value: str) -> str:
    """优先用字面量多行串（不转义反斜杠），含 ''' 时退回基础多行串。"""
    if "'''" not in value and not value.endswith("'"):
        return "'''\n" + value + "\n'''"
    escaped = value.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return '"""\n' + escaped + '\n"""'


def build_agent(md_path: pathlib.Path) -> str:
    meta, body = parse_front_matter(md_path.read_text(encoding="utf-8"))
    return (
        f"# 由 scripts/sync-adapters.py 从 agents/{md_path.name} 生成，请勿手改。\n"
        f"name = {toml_string(meta['name'])}\n"
        f"description = {toml_string(meta['description'])}\n"
        f"developer_instructions = {toml_multiline(body)}\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只校验，不写盘")
    args = parser.parse_args()

    md_files = sorted(p for p in AGENT_DIR.glob("*.md"))
    if not md_files:
        print("未找到 agents/*.md", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    drifted: list[str] = []
    written = 0

    for md_path in md_files:
        try:
            content = build_agent(md_path)
        except ValueError as exc:
            print(f"FAIL {md_path.name}: {exc}", file=sys.stderr)
            return 1

        toml_path = OUT_DIR / (md_path.stem + ".toml")
        if toml_path.exists() and toml_path.read_text(encoding="utf-8") == content:
            continue

        if args.check:
            drifted.append(md_path.name)
        else:
            toml_path.write_text(content, encoding="utf-8")
            written += 1

    # 清理 md 已删除后残留的 toml
    known = {p.stem for p in md_files}
    for toml_path in OUT_DIR.glob("*.toml"):
        if toml_path.stem not in known:
            if args.check:
                drifted.append(f"(残留) {toml_path.name}")
            else:
                toml_path.unlink()

    if args.check:
        if drifted:
            print("TOML 与 agents/*.md 不同步：" + ", ".join(drifted), file=sys.stderr)
            return 1
        print(f"OK：{len(md_files)} 个 agent 已同步")
        return 0

    print(f"完成：写入 {written} 个 TOML，共 {len(md_files)} 个 agent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
