"""Compatibility re-export for the original retention cohort package."""

from warehouse_modeling_agent.cohort_retention.core import (  # noqa: F401
    analyze_csv,
    export_matrix_csv,
    export_summary_csv,
    summarize,
)

__all__ = ["analyze_csv", "export_matrix_csv", "export_summary_csv", "summarize"]
