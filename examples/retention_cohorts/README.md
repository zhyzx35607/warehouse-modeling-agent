# Customer activity cohort walkthrough

In the dashboard, open **Retention Cohorts** (`/cohort-explorer`), upload `activity.csv`, map `user_id` to **User ID** and `event_at` to **Activity timestamp**, and choose a timezone. Switch **Period** between weekly and monthly, then select **Analyze retention**. The dataset is invented and has 10 activity rows across four customers; repeated events stay visible in drill-through but count once per customer and period.

Weekly cohorts use Monday starts: Alice and Bob first appear in the week of January 1, Carol in the week of January 15, and Dave in the week of February 1. Monthly cohorts group Alice, Bob, and Carol together in January, while Dave starts in February. That difference comes from changing the cohort calendar, not the customer history. February is the last observed month in this file, so its retention counts are partial; later cells are unobserved rather than zero.

Click any observed heatmap cell to see the customers and CSV rows behind its count. **Download matrix CSV** exports cohort sizes, active-customer counts, and retention percentages; a blank cell means its period has not been observed.
