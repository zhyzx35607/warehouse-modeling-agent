"""按分隔符拆列，并将多个 CSV 字段拼接为新字段。"""

from .core import apply_merge, apply_split, preview_merge, preview_split

__all__ = ["preview_split", "apply_split", "preview_merge", "apply_merge"]
