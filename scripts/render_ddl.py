#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
render_ddl.py — 把结构化字段清单（JSON spec）渲染成对齐好的 MaxCompute 建表语句。

为什么单独有这个脚本：列对齐、前导逗号、COMMENT 转义这类细活儿，LLM 手写时极易差一两个
空格或漏逗号。把「血缘追踪 + 类型推断」留给模型，把「确定性格式化」交给脚本，每次产出一致。

用法：
    python render_ddl.py spec.json                 # 从文件读 spec，打印可执行 DDL
    python render_ddl.py -                          # 从 stdin 读 spec
    cat spec.json | python render_ddl.py -          # 同上
    python render_ddl.py spec.json --commented      # 整段加 `-- ` 前缀（默认不加，输出可直接执行）

spec（JSON）结构：
    {
      "table": "dwd_com_sys_oa_contract_seal_addition_df",   # 必填：目标表名
      "table_comment": "OA_合同类文件用印_新增",              # 选填：表注释（空则不输出 COMMENT 行）
      "lifecycle": 400,                                       # 选填：默认 400
      "partition": {                                          # 选填：默认 ds / STRING / '分区日期 yyyyMMdd'
        "name": "ds", "type": "STRING", "comment": "分区日期 yyyyMMdd"
      },
      "columns": [                                            # 必填：普通字段清单（不含分区列）
        {"name": "data_date", "type": "STRING", "comment": "数据日期"},
        {"name": "id",        "type": "STRING", "comment": "OA表单ID"}
      ]
    }

输出形如（默认可执行版）：
    DROP TABLE IF EXISTS dwd_com_sys_oa_contract_seal_addition_df;
    CREATE TABLE dwd_com_sys_oa_contract_seal_addition_df
    (
        data_date STRING COMMENT '数据日期'
       ,id        STRING COMMENT 'OA表单ID'
    )
    COMMENT 'OA_合同类文件用印_新增'
    PARTITIONED BY (ds STRING COMMENT '分区日期 yyyyMMdd')
    LIFECYCLE 400
    ;
"""

import argparse
import json
import sys

# Windows GBK 控制台打印/读取中文不乱码（stdin 供 `-` 从管道读 spec 时用）
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
except Exception:
    pass

DEFAULT_LIFECYCLE = 400
DEFAULT_PARTITION = {"name": "ds", "type": "STRING", "comment": "分区日期 yyyyMMdd"}


def _sql_str(text: str) -> str:
    """把字符串安全地放进 SQL 单引号字面量：单引号按 MaxCompute 规则双写。"""
    return str(text).replace("'", "''")


def build_ddl(spec: dict, commented: bool = False) -> str:
    """根据 spec 渲染建表语句文本。spec 不合法时抛 ValueError。"""
    table = (spec.get("table") or "").strip()
    if not table:
        raise ValueError("spec 缺少 'table'（目标表名）。")

    columns = spec.get("columns") or []
    if not columns:
        raise ValueError("spec 的 'columns' 为空——至少要有一个普通字段。")

    # 规整每列，校验必填项
    norm_cols = []
    for i, col in enumerate(columns):
        name = (col.get("name") or "").strip()
        ctype = (col.get("type") or "").strip()
        comment = (col.get("comment") or "").strip()
        if not name:
            raise ValueError(f"第 {i + 1} 个字段缺少 'name'。")
        if not ctype:
            raise ValueError(f"字段 '{name}' 缺少 'type'。")
        norm_cols.append({"name": name, "type": ctype, "comment": comment})

    # 分区列：默认 ds STRING；不进普通列清单
    part = dict(DEFAULT_PARTITION)
    part.update({k: v for k, v in (spec.get("partition") or {}).items() if v})
    pname = str(part["name"]).strip()
    ptype = str(part["type"]).strip()
    pcomment = str(part.get("comment") or "").strip()

    lifecycle = spec.get("lifecycle")
    if lifecycle in (None, ""):
        lifecycle = DEFAULT_LIFECYCLE

    table_comment = (spec.get("table_comment") or "").strip()

    # 对齐：列名、类型各自按最长值左对齐，COMMENT 才能整齐起步
    name_w = max(len(c["name"]) for c in norm_cols)
    type_w = max(len(c["type"]) for c in norm_cols)

    lines = []
    lines.append(f"DROP TABLE IF EXISTS {table};")
    lines.append(f"CREATE TABLE {table}")
    lines.append("(")
    for i, c in enumerate(norm_cols):
        prefix = "    " if i == 0 else "   ,"   # 首列 4 空格；其余 3 空格 + 前导逗号（列名仍对齐）
        body = f"{prefix}{c['name'].ljust(name_w)} {c['type'].ljust(type_w)}"
        if c["comment"]:
            body = f"{body} COMMENT '{_sql_str(c['comment'])}'"
        lines.append(body.rstrip())
    lines.append(")")
    if table_comment:
        lines.append(f"COMMENT '{_sql_str(table_comment)}'")
    part_line = f"PARTITIONED BY ({pname} {ptype}"
    if pcomment:
        part_line += f" COMMENT '{_sql_str(pcomment)}'"
    part_line += ")"
    lines.append(part_line)
    lines.append(f"LIFECYCLE {lifecycle}")
    lines.append(";")

    if commented:
        lines = [f"-- {ln}".rstrip() for ln in lines]

    return "\n".join(lines)


def load_spec(path: str) -> dict:
    """从文件路径或 stdin（'-'）读取 JSON spec。"""
    if path == "-":
        raw = sys.stdin.read()
    else:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    try:
        spec = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"spec 不是合法 JSON：{e}") from e
    if not isinstance(spec, dict):
        raise ValueError("spec 顶层必须是一个 JSON 对象 {...}。")
    return spec


def main():
    p = argparse.ArgumentParser(
        description="把 JSON 字段清单渲染成对齐的 MaxCompute 建表语句（不连库、纯格式化）。",
    )
    p.add_argument("spec", help="JSON spec 文件路径；用 '-' 表示从 stdin 读取")
    p.add_argument(
        "--commented",
        action="store_true",
        help="给每行加 `-- ` 前缀（默认不加，输出为可直接执行的 DDL）",
    )
    args = p.parse_args()

    try:
        spec = load_spec(args.spec)
        print(build_ddl(spec, commented=args.commented))
    except (ValueError, FileNotFoundError) as e:
        print(f"[错误] {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
