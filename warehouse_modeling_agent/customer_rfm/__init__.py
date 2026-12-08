"""从订单 CSV 计算客户最近购买、购买频次和消费金额。"""

from .core import SEGMENT_LABELS, SEGMENT_NAMES, analyze_orders, export_csv, preview_csv

__all__ = ["SEGMENT_LABELS", "SEGMENT_NAMES", "analyze_orders", "export_csv", "preview_csv"]
