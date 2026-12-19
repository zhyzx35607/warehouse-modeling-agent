# orders_daily

每日订单汇总。

## 字段字典

| 字段名 | 类型 | 可空 | 默认值 | 说明 | 来源位置 |
| --- | --- | --- | --- | --- | --- |
| order_id | BIGINT | 否 | 0 | 订单唯一标识。 | ods_orders.order_id |
| customer_id | VARCHAR(32) | 是 | unknown | 下单客户编号。 | ods_orders.customer_id |
| discount_amount | DECIMAL(12, 2) | 是 | 0.00 | （未提供） | COALESCE(SUM(discount), 0) |

## 关联关系

（暂无关联关系）
