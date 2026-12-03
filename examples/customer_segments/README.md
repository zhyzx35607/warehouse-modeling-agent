# Customer segments sample

Upload `orders.csv` in the Customer Segments dashboard and map `customer_id`, `order_id`, `order_date`, and `order_value`. The other two amount columns make the refund treatment visible; they are not separate transactions.

The file is synthetic and has one row per order, repeat orders, older customers, and two partial refunds. Amounts are in USD. `order_value` is the net order amount, calculated as `gross_order_value - refund_amount`. Map `order_value` so each order contributes its net amount once. Do not add `refund_amount` separately or treat it as a second negative order; that would double-count the refund. Every sample order remains positive after refunds, so frequency counts the number of eligible order rows without ambiguity.

For a quick date-change check, start with an analysis date of `2025-03-31`: later orders are outside the analysis window. Then use `2026-03-01` to include the later orders and observe the customer calculations and segment membership update. Recency is measured in calendar days from the selected analysis date to each customer's latest eligible order; frequency counts eligible orders; monetary value sums their net `order_value` amounts.

With the dashboard defaults of 90 recency days, 3 orders, and 500 value units at `2025-03-31`, the sample contains all four groups: 1 high-value, 2 frequent, 2 recent, and 1 lapsed customer.
