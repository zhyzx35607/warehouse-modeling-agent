"""Compatibility imports for the column dictionary implementation."""

from warehouse_modeling_agent.column_dictionary.core import (
    build_dictionary,
    export_csv,
    export_markdown,
    normalize_fields,
)

__all__ = ["build_dictionary", "export_csv", "export_markdown", "normalize_fields"]
