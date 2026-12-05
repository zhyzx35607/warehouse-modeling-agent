# Signup-to-purchase funnel example

Use [`signup-to-purchase.csv`](signup-to-purchase.csv) to reproduce a three-step funnel. Map `user_id`, `event_name`, and `event_at`, then define **signup → trial_started → purchase**. Set the observation range to January 1–14, 2025, and use a seven-day completion window.

The file contains six distinct signups and deliberately stores events out of timestamp order. `u-103` has two trial events but counts once at that step. `u-104` has a trial row before signup in the file and another after signup; only the latter can advance the funnel. `u-102` purchases exactly seven days after signup, exercising the inclusive completion-window boundary. `u-105` purchases seven days and one second after signup, so it appears in the selected date range but does not reach the final step. `u-106` starts near the end of observation, so the full seven-day window is not yet observed.

The expected sequential counts are 6 signups, 5 users reaching a trial, and 3 users reaching purchase. The user-level overall conversion is 3/6 (50%). Inspecting step rows should show the source CSV rows that established progression; repeated trial rows do not create extra users. The last signup has an incomplete completion window through January 17 and should be called out when interpreting its drop-off.

Run the dashboard upload, mapping, funnel, drill-through, and export smoke flow from the repository root:

```bash
python3 scripts/smoke-conversion-funnels.py
```
