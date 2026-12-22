"""RFM customer segmentation for order CSVs."""

from .core import SEGMENT_NAMES, analyze_orders, export_csv, preview_csv

__all__ = ["SEGMENT_NAMES", "analyze_orders", "export_csv", "preview_csv"]
