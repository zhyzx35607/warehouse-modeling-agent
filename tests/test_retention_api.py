from fastapi import FastAPI
from fastapi.testclient import TestClient

from wren_agent.api.cohorts import router


def test_retention_api_accepts_event_mapping_and_returns_distinct_daily_counts():
    app = FastAPI()
    app.include_router(router)
    source = (
        "user,at,event\n"
        "alice,2025-01-01,signup\n"
        "alice,2025-01-02,return\n"
        "alice,2025-01-02,return\n"
        "bob,2025-01-01,signup\n"
        "bob,2025-01-02,view\n"
        "carol,2025-01-03,signup\n"
    )
    response = TestClient(app).post("/api/demo/retention-cohorts/analyze", json={
        "csv_text": source,
        "user_column": "user",
        "timestamp_column": "at",
        "event_column": "event",
        "new_user_event": "signup",
        "return_event": "return",
        "period": "day",
    })

    assert response.status_code == 200
    result = response.json()
    cells = {(row["cohort_period"], row["age_period"]): row for row in result["rows"]}
    assert result["user_count"] == 3
    first_cohort_day_one = cells["2025-01-01", 1]
    assert (
        first_cohort_day_one["cohort_size"],
        first_cohort_day_one["retained_users"],
        first_cohort_day_one["retention_rate"],
    ) == (2, 1, 0.5)
    assert cells["2025-01-03", 1]["period_status"] == "future"
    assert cells["2025-01-03", 1]["retained_users"] is None
