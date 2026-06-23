# 建表语句结构模板 / 对齐规则 / 类型推断 / 完整示例

本文件是 SKILL.md 的细节附录。SKILL.md 给流程，这里给「长什么样、怎么定类型、怎么用 spec」。

## 1. 结构模板（可执行版）

最终产出长这样（leading-comma 风格、列对齐；这套对齐由 `scripts/render_ddl.py` 自动完成，
你不用手数空格）：

```sql
DROP TABLE IF EXISTS dwd_com_sys_oa_contract_seal_approval_df;
CREATE TABLE dwd_com_sys_oa_contract_seal_approval_df
(
    data_date                    STRING COMMENT '数据日期'
   ,id                           STRING COMMENT 'OA表单ID'
   ,request_id                   STRING COMMENT '流程请求ID'
   ,apply_user_staff_dept_name_1 STRING COMMENT '申请人一级部门'
)
COMMENT 'OA_合同类文件用印审批流程_费控'
PARTITIONED BY (ds STRING COMMENT '分区日期 yyyyMMdd')
LIFECYCLE 400
;
```

要点（均已是默认）：
- 开头 `DROP TABLE IF EXISTS <表>;`，便于重跑。**这是会删表的语句**，本 skill 只生成文本、绝不执行；
  交付时提醒用户：表已有数据时谨慎执行 DROP。
- 分区字段 `ds` 写在 `PARTITIONED BY`，**不**出现在普通列清单里。
- 生命周期默认 `LIFECYCLE 400`。
- 表注释 `COMMENT '...'`：从任务里已有的建表注释、或任务名/表名语义推断；实在无从判断再问用户。

## 2. 字段类型推断（核心）

每个输出列的类型 = **结合「SQL 对这列做了什么」+「源字段真实类型」** 综合判断，而不是无脑照搬源类型、
也不是无脑全 STRING：

| SELECT 里这列的形态 | 类型怎么定 |
|---|---|
| **列名是 `id` 或以 `_id` 结尾（ID/标识列）** | **一律 `STRING`（最高优先级，覆盖下面所有行）——即使源是 BIGINT、即使未 cast** |
| 直接取源表字段 `a.col`（直传） | 用源列在 `desc` 里的真实类型 |
| `CAST(x AS BIGINT)` / `CAST(x AS DECIMAL(38,18))` | 用 CAST 的目标类型 |
| 数值聚合 `SUM(a.amt)` / `COUNT(...)` | `COUNT`→`BIGINT`；`SUM/AVG`→源数值类型或 `DECIMAL`，按源字段定 |
| 字符串函数 `CONCAT/SUBSTR/GET_JSON_OBJECT/...` | `STRING` |
| 日期函数 | `TO_CHAR`→`STRING`；`TO_DATE`→`DATETIME`；按函数语义 |
| 算术表达式 `a.x + a.y` | 数值类型（按操作数推断） |
| 字面量 / DataWorks 变量 `'1'` / `${bizdate}` / `'${bizdate}'` | 多为 `STRING`（按字面量语义） |

**关于 ID 列那条覆盖规则的 why**：ID 是标识符、不参与算术，DWD 层统一存 STRING 能避免大整数精度/溢出，
并和其它表/层的 join 键类型保持一致（任务里常见把 `xxxid` `cast(... as string)` 当 join 键，就是这个道理）。
所以哪怕源表把 `id`/`request_id` 存成 BIGINT、SELECT 里又原样直传，目标 DDL 里也写 STRING。`_code` 等编码列
不属 ID 类，按常规取源类型。

除 ID 列外：拿不准且是干净直传时，**优先源类型**；纯派生又判不准时，`STRING` 是安全兜底——但能判准就别偷懒。

**注释**统一从源表 `desc` 反查取源列的 comment；派生列（无源列）的注释由别名/上下文推断
（如 `data_date` → '数据日期'）。源列没有注释时，留空即可（`render_ddl.py` 会自动省略该列的 COMMENT）。

## 3. 完整示例：从 SELECT + 源表元数据 到 DDL

### 输入：任务最终写目标表的片段
```sql
INSERT OVERWRITE TABLE dwd_demo_order_df PARTITION (ds = '${bizdate}')
SELECT
     '${bizdate}'                       AS data_date      -- 派生：变量
    ,o.order_id                         AS order_id       -- 直传：oms_order_df.order_id
    ,o.shop_name                        AS shop_name      -- 直传：oms_order_df.shop_name
    ,CAST(o.amount AS DECIMAL(38,6))    AS amount         -- CAST：目标类型
    ,COUNT(i.item_id)                   AS item_cnt       -- 聚合：BIGINT
FROM oms_order_df o
LEFT JOIN oms_order_item_df i ON o.order_id = i.order_id
WHERE o.ds = MAX_PT('oms_order_df') AND i.ds = MAX_PT('oms_order_item_df')
GROUP BY o.order_id, o.shop_name, o.amount
;
```

### 反查源表（节选 `mc_query.py desc` 结果）
```
oms_order_df:
  order_id    STRING   -- 订单ID
  shop_name   STRING   -- 店铺名称
  amount      DOUBLE   -- 订单金额
```

### 逐列血缘 + 定类型
| 输出列 | 来源 | 类型判定 | 注释来源 |
|---|---|---|---|
| `data_date` | 派生（`'${bizdate}'`） | `STRING` | 推断「数据日期」 |
| `order_id` | 直传 `oms_order_df.order_id` | ID 类 → `STRING`（覆盖规则；此处源恰好也是 STRING） | 源注释「订单ID」 |
| `shop_name` | 直传 `oms_order_df.shop_name` | 源类型 `STRING` | 源注释「店铺名称」 |
| `amount` | `CAST(... AS DECIMAL(38,6))` | CAST 目标 `DECIMAL(38,6)` | 源注释「订单金额」 |
| `item_cnt` | `COUNT(...)` | `BIGINT` | 推断「订单行项数」 |
| `ds` | `PARTITION(ds=...)` | → 进 `PARTITIONED BY`，不进列清单 | — |

### 喂给 render_ddl.py 的 spec.json
```json
{
  "table": "dwd_demo_order_df",
  "table_comment": "示例_订单明细",
  "columns": [
    {"name": "data_date", "type": "STRING",         "comment": "数据日期"},
    {"name": "order_id",  "type": "STRING",         "comment": "订单ID"},
    {"name": "shop_name", "type": "STRING",         "comment": "店铺名称"},
    {"name": "amount",    "type": "DECIMAL(38,6)",  "comment": "订单金额"},
    {"name": "item_cnt",  "type": "BIGINT",         "comment": "订单行项数"}
  ]
}
```
`lifecycle` 省略 → 默认 400；`partition` 省略 → 默认 `ds STRING COMMENT '分区日期 yyyyMMdd'`。

### 产出
```sql
DROP TABLE IF EXISTS dwd_demo_order_df;
CREATE TABLE dwd_demo_order_df
(
    data_date STRING        COMMENT '数据日期'
   ,order_id  STRING        COMMENT '订单ID'
   ,shop_name STRING        COMMENT '店铺名称'
   ,amount    DECIMAL(38,6) COMMENT '订单金额'
   ,item_cnt  BIGINT        COMMENT '订单行项数'
)
COMMENT '示例_订单明细'
PARTITIONED BY (ds STRING COMMENT '分区日期 yyyyMMdd')
LIFECYCLE 400
;
```

## 4. render_ddl.py spec 字段速查

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `table` | 是 | — | 目标表名 |
| `columns[]` | 是 | — | 普通字段：`{name, type, comment}`，**不含分区列** |
| `table_comment` | 否 | 空（省略 COMMENT 行） | 表注释 |
| `lifecycle` | 否 | `400` | 生命周期 |
| `partition` | 否 | `{name:"ds", type:"STRING", comment:"分区日期 yyyyMMdd"}` | 分区列 |

调用：`python .claude/skills/maxcompute-ddl-gen/scripts/render_ddl.py spec.json`
（需要注释版加 `--commented`）。
