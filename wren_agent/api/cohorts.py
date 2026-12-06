"""Customer cohort analysis APIs for the dashboard."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(tags=["Cohort Explorer"])


class CohortAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv_text: str = Field(min_length=1, max_length=16 * 1024 * 1024)
    customer_column: str = Field(min_length=1, max_length=256)
    date_column: str = Field(min_length=1, max_length=256)
    value_column: str | None = Field(default=None, max_length=256)
    source_name: str = Field(default="orders.csv", min_length=1, max_length=256)


class RetentionCohortRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csv_text: str = Field(min_length=1, max_length=16 * 1024 * 1024)
    user_column: str = Field(min_length=1, max_length=256)
    signup_column: str | None = Field(default=None, max_length=256)
    timestamp_column: str = Field(min_length=1, max_length=256)
    period: Literal["week", "month"] = "week"
    timezone_name: str = Field(default="UTC", min_length=1, max_length=64)
    source_name: str = Field(default="activity.csv", min_length=1, max_length=256)


@router.post("/api/demo/cohorts/analyze")
def analyze_cohorts(request: CohortAnalysisRequest):
    from warehouse_modeling_agent.cohort_explorer import analyze_orders

    try:
        return analyze_orders(
            request.csv_text,
            request.customer_column,
            request.date_column,
            request.value_column,
            source_name=request.source_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        import duckdb

        if isinstance(exc, duckdb.Error):
            raise HTTPException(
                status_code=400,
                detail="Check the selected columns and CSV formatting.",
            ) from exc
        raise


@router.post("/api/demo/retention-cohorts/analyze")
def analyze_retention_cohorts(request: RetentionCohortRequest):
    from warehouse_modeling_agent.retention_cohorts import analyze_csv

    try:
        return analyze_csv(
            request.csv_text,
            request.user_column,
            request.timestamp_column,
            period=request.period,
            timezone_name=request.timezone_name,
            source_name=request.source_name,
            signup_column=request.signup_column,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
