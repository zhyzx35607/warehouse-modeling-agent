# Customer retention cohorts

The Retention Cohorts screen accepts an uploaded activity CSV or a saved dataset from **Join datasets**. Map the customer identifier, signup date, and activity timestamp, choose week or month, and select an IANA timezone. Offset timestamps are converted to that timezone before assigning calendar periods; timestamps without an offset are interpreted in the selected timezone. The date preview shows source timestamps and their interpreted periods.

A customer's cohort is the calendar period containing their **signup date**. The cohort size is the denominator. Each customer counts once per cohort-period cell, regardless of repeated activity. Weeks begin Monday; months use calendar boundaries. Periods before the latest activity timestamp's period are complete, that latest period is marked partial, and later periods are future/unobserved. An observed period with no active customers is zero; future cells remain blank in the CSV export.

## Walkthrough with the sample

Use `examples/retention_cohorts/activity.csv` from **Join datasets** (upload it as a saved CSV) or select the file directly on the Cohort Retention screen. Map `user_id`, `signup_date`, and `event_at`, then keep the timezone at UTC. The 12 activity rows cover five invented customers and include week- and month-boundary offset timestamps. The [sample walkthrough](../examples/retention_cohorts/README.md) gives exact upload steps and expected matrices.

- In weekly view, `2024-01-01` starts a cohort of two customers, Alice and Bob. Both return in the week of `2024-01-08`; only Alice returns in the week of `2024-02-05`. Carol starts in the week of `2024-01-15`. Dave and Eve start in the week of `2024-01-29` and have no later activity. The week of `2024-02-12` is marked partial because the file ends during that week.
- In monthly view, Alice, Bob, Carol, and Eve form the `2024-01` signup cohort. Three of those four customers have February activity. Dave starts the `2024-02` cohort and has one activity in its partial February period. March cells are future and blank in the export.

Click a heatmap cell to see the distinct contributing customers and their source CSV rows. Download the matrix CSV for signup cohort sizes, counts, and retention percentages; its future cells are empty instead of zero.

The calculation is available to Python integrations:

```python
from pathlib import Path
from warehouse_modeling_agent.retention_cohorts import analyze_csv

result = analyze_csv(
    Path("examples/retention_cohorts/activity.csv").read_text(),
    user_column="user_id",
    timestamp_column="event_at",
    signup_column="signup_date",
    period="week",
    timezone_name="UTC",
)
print(result["matrix_csv"])
```
