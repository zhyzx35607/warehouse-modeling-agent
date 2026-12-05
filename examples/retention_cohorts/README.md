# Customer retention cohort walkthrough

Use the checked-in [`activity.csv`](activity.csv) to reproduce a small retention analysis. It has 12 activity rows for five invented customers, a stable signup date on every customer row, repeat activity, one-time customers, partial and future periods, and offset timestamps near week and month boundaries.

## Run the analysis

From the repository root:

1. Start the local dashboard with `python -m warehouse_demo --serve`.
2. Open `http://127.0.0.1:8000/cohort-explorer` and upload `examples/retention_cohorts/activity.csv`.
3. Map `user_id` to **Customer identifier column**, `signup_date` to **Signup date**, and `event_at` to **Activity timestamp column**. Choose **UTC**.
4. Choose **Week (Monday start)** and click **Analyze retention**. Record the weekly results below.
5. Change **Period** to **Month**, click **Analyze retention** again, and compare the monthly results.

For both views, each customer's cohort is the period containing their signup date after converting timestamps to UTC. Each customer counts once per period, even with repeated rows. The last activity is `2024-02-12T14:00:00Z`; its week and month are partial. A `—` below means the period is future and unobserved, not zero. A `*` marks an observed but partial period. Counts are distinct active customers; percentages use the signup cohort size as the denominator.

Two offset rows make timezone conversion visible. Bob's `2024-01-08T00:30:00+02:00` is Sunday `2024-01-07T22:30:00+00:00` in UTC, so it belongs to the week starting `2024-01-01`. Eve's signup `2024-02-01T00:30:00+02:00` is `2024-01-31T22:30:00+00:00`, so her cohort is the week starting `2024-01-29` and the month `2024-01`. Dave and Eve each have no activity after their signup row. Alice and Bob have repeated activity, but repeats still count once in a cell.

## Expected weekly results

Each age is one Monday-start week after that row's cohort week. Cells show `active customers / cohort size (retention %)`. For example, Alice and Bob's cohort returns in the week of January 8, while only Alice is active the week of February 5.

| Cohort week | Size | Age 0 | Age 1 | Age 2 | Age 3 | Age 4 | Age 5 | Age 6 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2024-01-01 | 2 | 2/2 (100%) | 2/2 (100%) | 0/2 (0%) | 0/2 (0%) | 0/2 (0%) | 1/2 (50%) | 1/2 (50%)* |
| 2024-01-15 | 1 | 1/1 (100%) | 0/1 (0%) | 0/1 (0%) | 0/1 (0%) | 1/1 (100%)* | — | — |
| 2024-01-29 | 2 | 2/2 (100%) | 0/2 (0%) | 0/2 (0%)* | — | — | — | — |

The age-0 activity weeks are the cohort weeks shown in the first column. Each later age advances one week: for the January 1 cohort, age 5 is February 5 and age 6 is February 12. The final observed week is partial; after it, blank cells are future.

## Expected monthly results

Each age advances one calendar month from that row's cohort month.

| Cohort month | Size | Age 0 | Age 1 | Age 2 |
|---|---:|---:|---:|---:|
| 2024-01 | 4 | 4/4 (100%) | 3/4 (75%)* | — |
| 2024-02 | 1 | 1/1 (100%)* | — | — |

The January cohort contains Alice, Bob, Carol, and Eve; Alice, Bob, and Carol have February activity. January is complete, February is partial at the cutoff, and March and later periods are future. The February cohort has Dave alone; his February cell is partial and March is future.

Click an observed heatmap cell to inspect its contributing customers and source CSV rows. **Download matrix CSV** exports signup cohort sizes, counts, percentages, and status. Future periods have blank count and percentage fields. To exercise the checked-in file through the upload/API/export flow, run this smoke command from the repository root:

```bash
python3 scripts/smoke-retention-cohorts.py
```
