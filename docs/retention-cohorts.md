# Retention cohorts

The dashboard's Retention Cohorts view accepts an activity CSV, a user identifier column, a timestamp column, and weekly or monthly periods. Cohort membership is based on each user's **first observed activity in the uploaded file**; it does not claim to know a user's first activity outside the file. A user contributes at most once to a cohort-period cell even when the source has duplicate events. The cohort size is the denominator for every percentage in that cohort.

Weeks start on Monday and months follow calendar months. The observation cutoff is the latest valid timestamp in the upload. Periods through that timestamp's calendar period are observed, including zero-activity periods; cells after it are unobserved and exported blank rather than as zero. Cell details list the contributing user IDs and the one-based CSV record numbers (the header is record 1).

The hand-checkable sample at `examples/retention_cohorts/activity.csv` has four users, duplicate events, a Sunday-to-Monday boundary, and returns in later weeks. For example, the `2024-01-01` weekly cohort has two users, both return in the week of `2024-01-08`, and one returns in the week of `2024-02-05`. The February first-activity cohort also makes its next monthly period visibly unobserved at the cutoff.

The calculation is available to Python integrations:

```python
from pathlib import Path
from warehouse_modeling_agent.retention_cohorts import analyze_csv

result = analyze_csv(
    Path("examples/retention_cohorts/activity.csv").read_text(),
    user_column="user_id",
    timestamp_column="event_at",
    period="week",
)
print(result["matrix_csv"])
print(result["summary_text"])
```
