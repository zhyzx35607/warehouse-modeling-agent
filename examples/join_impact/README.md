# 关联指标影响示例

本目录提供三组使用虚构记录的 UTF-8 CSV。三组数据共用同一个模型。模型中的 `orders_customers` 关系以订单 `orders` 为左表、客户 `customers` 为右表，使用单键 `customer_id` 等值关联。命令指定左表的 `orders.amount` 为待核对指标，支持 `left` 和 `inner`。[模型定义](model.json)

| 场景 | 左表 | 右表 | 需要观察的问题 |
| --- | --- | --- | --- |
| 一对一关联 | [`normal_orders.csv`](normal_orders.csv) | [`normal_customers.csv`](normal_customers.csv) | 每个客户键在两侧最多一行，关联不改变金额 |
| 维度键重复造成扇出 | [`fanout_orders.csv`](fanout_orders.csv) | [`fanout_customers.csv`](fanout_customers.csv) | `C201` 在客户表有两行，一笔订单展开成两行 |
| 未匹配键 | [`unmatched_orders.csv`](unmatched_orders.csv) | [`unmatched_customers.csv`](unmatched_customers.csv) | 客户键为 `C399` 的订单 `U-3003` 没有匹配客户，客户 `C303` 没有订单 |

## 预期结果

结果金额为关联后的左表 `amount` 总和，来源与结果均按行计数，不按业务键去重；结果行数包含匹配重复客户所展开的行。工具会在内存 SQLite 中执行生成的只读查询，真实计算关联行数和金额总和。`left` 保留所有订单，`inner` 只保留匹配到客户的订单。

| 场景 | 左表行数 / 金额 | 右表行数 | left 输出行数 / 金额 | inner 输出行数 / 金额 | 重复或未匹配键 |
| --- | ---: | ---: | ---: | ---: | --- |
| 一对一关联 | 3 / 330 | 3 | 3 / 330 | 3 / 330 | 无 |
| 维度键重复造成扇出 | 3 / 230 | 4 | 4 / 330 | 4 / 330 | `C201` 左侧 1 行、右侧 2 行，展开为 2 行 |
| 未匹配键 | 3 / 260 | 3 | 3 / 260 | 2 / 200 | 左侧 `C399`，右侧 `C303` |

一对一场景中，每笔订单只匹配一条客户记录。两种连接都输出 3 行，金额合计均为 `100 + 150 + 80 = 330`。

扇出场景的来源金额是 `100 + 50 + 80 = 230`。`C201` 的两条客户记录让订单 `F-2001` 输出两次，因此关联金额变为 `100 × 2 + 50 + 80 = 330`，比来源多 100，约为来源的 1.435 倍。两条订单各匹配一行，一条订单匹配两行。

未匹配场景中，左连接保留 `U-3003`，金额合计为 `120 + 80 + 60 = 260`。内连接去掉这笔金额为 60 的订单，金额合计为 `120 + 80 = 200`。右侧的 `C303` 也没有匹配的订单。

## 运行扇出示例

安装项目后，从仓库根目录执行以下命令；未设置 `TMPDIR` 时使用 `/tmp`。[快速开始](../../README.md#快速开始)

```bash
impact_dir="$(mktemp -d "${TMPDIR:-/tmp}/warehouse-join-metric-impact.XXXXXX")"
warehouse-join-metric-impact \
  examples/join_impact/fanout_orders.csv \
  examples/join_impact/fanout_customers.csv \
  --model examples/join_impact/model.json \
  --relation orders_customers \
  --measure left:amount \
  --join-type left \
  --report-out "$impact_dir/report.json" \
  --sql-out "$impact_dir/verify.sql"
```

报告保存在 `$impact_dir/report.json`，用于复核的 SQLite 查询保存在 `$impact_dir/verify.sql`。执行查询前，将同一对 CSV 分别导入 `orders` 和 `customers` 表并保留原字段名。

将两个 CSV 的 `fanout_` 前缀同时换成 `normal_` 或 `unmatched_` 可核对其他场景。用 `--join-type inner` 可查看内连接的结果。
