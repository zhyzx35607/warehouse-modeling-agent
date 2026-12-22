"""Compatibility re-export for the canonical retention cohorts module."""

from warehouse_modeling_agent.retention_cohorts.core import (
    analyze_csv,
    export_matrix_csv,
    export_summary_csv,
    summarize,
)

__all__ = ["analyze_csv", "export_matrix_csv", "export_summary_csv", "summarize"]
