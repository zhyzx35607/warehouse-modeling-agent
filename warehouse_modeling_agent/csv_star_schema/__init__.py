"""Build and preview a one-fact star schema from a directory of CSV files."""

from .modeling import build_proposal, run_preview
from .profiling import infer_relationships, profile_csvs

__all__ = ["build_proposal", "infer_relationships", "profile_csvs", "run_preview"]
