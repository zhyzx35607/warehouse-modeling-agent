# Warehouse modeling regression evaluation

This offline suite uses small fictional CSV fixtures in `examples/saas-billing-csv` and `examples/supply-chain-csv`, plus in-memory SCD Type 2 history. Run it with:

```sh
python -S -m warehouse_demo.evaluate --output docs/warehouse-eval-30.json
```

Each mutated copy is isolated from its clean control; the expected invariant must be reported and the unmodified control must report no failures. The suite exercises cash fan-out, currency consistency, refunds, orphan keys, usage and billing linkage, monthly amortization, MRR/ARR, inventory conservation, over-receipts, and SCD interval overlap. These deterministic checks demonstrate fixture behavior, not performance on held-out production data.
