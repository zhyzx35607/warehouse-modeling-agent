# Revenue Drivers walkthrough

The sample `examples/revenue-drivers/revenue.csv` contains revenue for 2025-Q1 and 2025-Q2 across regions, products, and channels. Its totals are 3,650 and 3,800, for a net change of +150. East and Platform are new in Q2, while West and Edge have no Q2 rows. The -100 Cloud row records a negative revenue adjustment.

## Browser

Build the dashboard once if needed, then start the local app:

```sh
cd dashboard
npm ci
npm run build
cd ..
python -m warehouse_demo --serve
```

Open `http://127.0.0.1:8000/revenue-drivers`, upload `examples/revenue-drivers/revenue.csv`, and map `revenue` as the amount, `period` as the period, and `region` as the breakdown. Select 2025-Q1 as baseline and 2025-Q2 as current, then analyze and export CSV or HTML. Change the breakdown to `product` and analyze again. In both views the signed group contributions sum to +150. This is an arithmetic breakdown of the observed change, not a causal explanation.

## CLI

Create a ranked CSV by region:

```sh
python -m warehouse_modeling_agent.revenue_drivers.cli examples/revenue-drivers/revenue.csv --amount-column revenue --period-column period --dimension-column region --baseline-period 2025-Q1 --current-period 2025-Q2 --format csv --output /tmp/revenue-by-region.csv
```

Change the selected dimension to product:

```sh
python -m warehouse_modeling_agent.revenue_drivers.cli examples/revenue-drivers/revenue.csv --amount-column revenue --period-column period --dimension-column product --baseline-period 2025-Q1 --current-period 2025-Q2 --format csv --output /tmp/revenue-by-product.csv
```

Export the product analysis as HTML:

```sh
python -m warehouse_modeling_agent.revenue_drivers.cli examples/revenue-drivers/revenue.csv --amount-column revenue --period-column period --dimension-column product --baseline-period 2025-Q1 --current-period 2025-Q2 --format html --output /tmp/revenue-by-product.html
```
