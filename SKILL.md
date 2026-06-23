---
name: maxcompute-ddl-gen
description: 根据一个 MaxCompute/ODPS 数仓 SQL 任务（通常是已保存未提交、按产出表名指定，如 dwd_com_sys_oa_contract_seal_addition_df）生成该产出表的 CREATE TABLE 建表语句（DDL）。做法：拉取任务 SQL，逐列追踪最终 SELECT 每个输出字段的来源，反查源表元数据（类型+注释）后拼成对齐好的建表语句，默认 LIFECYCLE 400、分区字段 ds。仅在用户明确要求「生成/给出建表语句、DDL、CREATE TABLE、建表 SQL」时显式使用；不用于查数据、审查/debug、或修改在线 SQL 任务——那些请用 maxcompute-query。
---

# MaxCompute 建表语句生成

把「一个数仓 SQL 任务」变成「它产出表的建表语句」：拉取任务 SQL → 逐列追踪输出字段来自哪张源表的哪个字段
→ 反查源表元数据（类型 + 注释）→ 拼成对齐好的可执行 DDL。这是个机械活，重点是**别猜列名/类型/注释，
落到真实元数据上**。

本 skill 只做这一件事，**只生成文本、从不执行任何 DDL**。

## 依赖：复用 maxcompute-query 的连接能力

本 skill 不自带连库代码，连接全走同目录的 `maxcompute-query` skill（凭证、只读校验、配置共用一套环境变量）。
用稳定的项目相对路径调用它的两个脚本：

```bash
# 1) 按产出表名拉取任务的线上 SQL（含开发态=已保存未提交内容）
python .claude/skills/maxcompute-query/scripts/fetch_task_sql.py <产出表名>

# 2) 反查某张源表的字段类型 + 注释 + 分区字段
python .claude/skills/maxcompute-query/scripts/mc_query.py desc <源表名>
```

若这两个脚本不存在或报「未配置阿里云凭证」，说明前置 skill 没装好或环境变量没设——把这点告诉用户，
让其确认 `maxcompute-query` 可用、`ALIYUN_ACCESS_KEY_ID/SECRET` 已设，而不是另写连接代码绕过。

## 工作流

### 1. 拿到任务 SQL
- **用户给了任务/表名**（最常见，如 `dwd_com_sys_oa_contract_seal_addition_df`）→ 跑 `fetch_task_sql.py <name>`。
  读输出顶部 header 的 `来源`：
  - `来源=dev` → 这就是「已保存未提交」的代码，直接用。
  - `来源=prod` 且 `开发态存在=True` → 拉到的是旧生产版，但有未提交改动。**别直接用**——告诉用户
    「该任务有未提交的开发态改动，拉到的是生产版」，请其把当前 SQL 贴过来，或确认就用生产版。
    （建表语句要对得上当前字段清单，用错版本会少列/多列。）
  - 找不到（退出码 4）→ 多半表名拼错或不是这套环境的产出表：用
    `fetch_task_sql.py <关键字> --search` 看候选，或 `mc_query.py list-tables <关键字>` 核对真名。
- **用户直接贴了 SQL，或给了本地 `.sql` 文件路径** → 直接用，跳过拉取（这对未提交的活儿最稳）。

### 2. 定位最终写目标表的 SELECT
任务里可能有多段、含 tmp 中间表。只看**最终写入目标表**的那段：`INSERT OVERWRITE TABLE <目标>
[PARTITION(...)] SELECT ...`（或任务末尾的主 SELECT）。多目标任务只取与请求表名匹配的那段。
**输出列名 = 这段 SELECT 各列的别名**（MaxCompute INSERT 按位置对应，列名由你这份 DDL 定义，取别名最自然）。

### 3. 逐列血缘
对 SELECT 投影里的每个输出列，判断它从哪来：
- **直传**：`a.col` / `col` 直接来自某源表字段 → 记下 `(源表, 源列)`（注意 JOIN 别名，确定是哪张表的列）。
- **派生**：表达式 / 函数 / 聚合 / `CAST` / 字面量 / DataWorks 变量 `${bizdate}` → 标为派生列，类型按 SQL 语义定。
- **`SELECT *` / `t.*`**：对该源表 `desc` 展开成具体字段，逐个纳入。
- **分区列 `ds`**：来自 `PARTITION(ds=...)`，或动态分区时作为 SELECT 末列出现 → **移入 `PARTITIONED BY`，
  从普通列清单剔除**。

### 4. 反查源表元数据
把第 3 步出现的源表去重，逐张跑 `mc_query.py desc <源表>`，拿到每个源列的**类型 + 注释**。
然后给每个输出列定类型和注释：
- **类型**：结合「SQL 对这列做了什么」+「源字段真实类型」综合判断——直传取源类型、`CAST` 取目标类型、
  聚合/函数按语义、`${bizdate}`/字面量推断。详见 [references/ddl_template.md](references/ddl_template.md) 的类型推断表。
  - **最高优先级覆盖：ID/标识类字段（列名是 `id` 或以 `_id` 结尾，如 `request_id`/`apply_user_id`/
    `attachment_id`）一律 STRING**——即使源字段是 BIGINT、即使 SELECT 里没 cast。因为 ID 是标识符、
    不做算术，DWD 层统一存 STRING 能避免大整数精度/溢出，并和其它表/层的 join 键类型保持一致（这也是
    任务里常把 `xxxid` `cast(... as string)` 当 join 键的原因）。`_code` 等编码列不算 ID 类，按常规取源类型。
- **注释**：取源列的 comment；派生列由别名/上下文推断；源列无注释就留空。

### 5. 拼装并输出 DDL
把字段清单组织成 JSON spec，交给格式化脚本渲染（列对齐、前导逗号这些细活别手写，交给脚本保证一致）：

```bash
python .claude/skills/maxcompute-ddl-gen/scripts/render_ddl.py spec.json
```

spec 形如（`lifecycle` 默认 400、`partition` 默认 ds，可省略；字段清单不含分区列）：

```json
{
  "table": "dwd_com_sys_oa_contract_seal_addition_df",
  "table_comment": "OA_合同类文件用印_新增_费控",
  "columns": [
    {"name": "data_date", "type": "STRING", "comment": "数据日期"},
    {"name": "id",        "type": "STRING", "comment": "OA表单ID"}
  ]
}
```

把 spec 写成一个临时 `.json` 文件再 `render_ddl.py spec.json` 即可（中文走文件比走命令行管道稳）。
默认输出**可直接执行**的 DDL；若用户要注释版，加 `--commented`。
目标表注释从任务里已有的建表注释、或表名/任务名语义推断；实在无从判断再问用户。

### 6. 交付
给出建表语句，并简要说明：哪些列直传自源表（哪张表）、哪些是派生列及推断依据；提醒
**lifecycle / 分区 / 表注释都可改**，开头的 `DROP TABLE IF EXISTS` 在表已有数据时执行需谨慎。

## 什么时候自己查、什么时候问用户（保持轻量）
- **能查就别问**：列名、源表、字段类型/注释——`desc` 一下就有答案，自己查清，不打扰用户。
- **取决于用户才问**：一个输出列能对应多张源表的同名列、且靠别名/限定名也消歧不了；目标表中文注释
  无从推断。这类用 `AskUserQuestion` 带选项问。其余尽量自动完成——这是个轻量工具，别动辄发问。

## 连接说明
AK/SK 只来自环境变量 `ALIYUN_ACCESS_KEY_ID` / `ALIYUN_ACCESS_KEY_SECRET`（回退 `ODPS_ACCESS_ID` /
`ODPS_SECRET`），与 `maxcompute-query` 共用，配置在 `maxcompute-query/scripts/config.py`。本 skill 自己
只有一个纯格式化脚本 `render_ddl.py`（不连库、仅标准库）。
