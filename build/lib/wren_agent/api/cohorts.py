"""Customer cohort analysis APIs for the dashboard."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    event_column: str | None = Field(default=None, max_length=256)
    new_user_event: str | None = Field(default=None, max_length=256)
    return_event: str | None = Field(default=None, max_length=256)
    period: Literal["day", "week", "month"] = "week"
    timezone_name: str = Field(default="UTC", min_length=1, max_length=64)
    source_name: str = Field(default="activity.csv", min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_event_mapping(self):
        event_values = (self.event_column, self.new_user_event, self.return_event)
        if any(value is not None for value in event_values):
            if not all(value is not None for value in event_values):
                raise ValueError("请选择事件类型字段、新增用户事件和回访事件")
            if self.period == "month":
                raise ValueError("事件留存仅支持日粒度或周粒度")
            if self.signup_column is not None:
                raise ValueError("事件队列不能同时指定注册时间字段")
        return self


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
            event_column=request.event_column,
            new_user_event=request.new_user_event,
            return_event=request.return_event,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
