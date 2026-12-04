# Join workbench examples

Upload `customers.csv` as the left dataset and `orders.csv` as the right dataset, then join on `customer_id`.

- Customer 2 appears twice in `customers.csv`, and has two orders. The join produces four rows for that key.
- Customer 3 has no orders.
- Order 104 references customer 99, which is absent from the customer file.

The examples are intentionally small so each expanded and unmatched row is visible in the preview.
