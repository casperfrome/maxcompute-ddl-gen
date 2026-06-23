# maxcompute-ddl-gen

一个轻量、**仅显式调用**的项目级 Claude Skill：根据一个 MaxCompute/ODPS 数仓 SQL 任务
（通常是已保存未提交、按产出表名指定），生成该产出表的 **CREATE TABLE 建表语句**。

做法：拉取任务 SQL → 逐列追踪最终 SELECT 每个输出字段的来源 → 反查源表元数据（类型 + 注释）
→ 拼成对齐好的可执行 DDL（默认 `LIFECYCLE 400`、分区字段 `ds`）。

**只生成文本，从不执行任何 DDL。**

## 依赖

本 skill 复用同目录 `maxcompute-query` skill 的连接能力，**需先确保它已安装可用**：
- `maxcompute-query/scripts/fetch_task_sql.py` —— 按产出表名从 DataWorks 拉任务 SQL（含开发态/未提交内容）
- `maxcompute-query/scripts/mc_query.py desc <表>` —— 反查源表字段类型 + 注释 + 分区
- 凭证走环境变量 `ALIYUN_ACCESS_KEY_ID` / `ALIYUN_ACCESS_KEY_SECRET`（两 skill 共用）

> 为什么不用 MaxCompute MCP：通用 MCP 能跑 SQL、取 schema，但拿不到「按产出表名拉取未提交
> DataWorks 任务代码」这一核心能力，反而新增依赖。故直接复用已实战的脚本。

## 目录结构

```
SKILL.md                    技能说明 + 工作流（核心）
scripts/
  render_ddl.py             确定性格式化器：JSON spec → 对齐好的可执行 DDL（仅标准库，不连库）
references/
  ddl_template.md           结构模板 + 对齐规则 + 类型推断表 + 完整 worked example
evals/
  evals.json                测试用例
```

## 用法

显式触发，例如：

> 给 `dwd_com_sys_oa_contract_seal_addition_df` 这个任务生成建表语句。

skill 会拉取该任务 SQL、逐列反查源表元数据、产出建表语句。生命周期（默认 400）、分区字段（默认 ds）、
表/字段注释都可在结果上让 Claude 再调整。

格式化脚本也可单独用（已有字段清单时）：

```bash
python .claude/skills/maxcompute-ddl-gen/scripts/render_ddl.py spec.json
python .claude/skills/maxcompute-ddl-gen/scripts/render_ddl.py spec.json --commented   # 注释版
```

## 安装为 Skill

放到 Claude Code 的 skills 目录下：

```
<project>/.claude/skills/maxcompute-ddl-gen/
```
