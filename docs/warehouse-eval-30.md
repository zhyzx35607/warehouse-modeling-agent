# Warehouse modeling regression evaluation

This offline suite detects **30 of 30 injected faults** and reports **zero false positives across five controls**. The [raw report](warehouse-eval-30.json) records every expected and observed check.

| Fixture | Faults detected | Clean controls |
| --- | ---: | ---: |
| Ecommerce | 10/10 | 2/2 |
| SaaS billing | 12/12 | 1/1 |
| Supply chain | 7/7 | 1/1 |
| SCD Type 2 history | 1/1 | 1/1 |

Reproduce the report with:

```sh
python -S -m warehouse_demo.evaluate
```

Each mutated copy is isolated from its clean control. A fault passes only when the observed set of failing checks exactly matches the expected set; a control passes only when that set is empty. The suite exercises cash fan-out, currency consistency, refunds, orphan keys, usage and billing linkage, monthly amortization, MRR/ARR, inventory conservation, over-receipts, and SCD interval overlap. The results describe these fictional fixtures.
