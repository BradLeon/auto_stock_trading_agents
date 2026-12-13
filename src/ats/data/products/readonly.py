"""Read-only data products over a platform data database, for code that reads a whole run from one place.

Agent roles may not open a repository themselves (`workflow/architecture_guards.py`); they take these products.
No consumption snapshot is recorded, and the structured repository cannot write.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .base import DataProducts


class ReadOnlyDataProducts(DataProducts):
    def snapshot_manifest(self, **kwargs):
        return None

    def company_disclosures(self, symbol: str, *, as_of: datetime | None = None) -> list[dict]:
        from .company_disclosure_metrics import series

        return series(self.structured, symbol, as_of=as_of)

    def company_disclosure_ratios(self, symbol: str, *, as_of: datetime | None = None) -> list[dict]:
        from .company_disclosure_ratios import derived

        return derived(self.structured, symbol, as_of=as_of)

    def newest_document_text(self, document_id: str) -> str:
        """Stored text of the latest version of one document."""
        version = self.unstructured.document_versions(document_id)[0]
        return Path(version["local_path"]).read_text(encoding="utf-8", errors="ignore")


def open_readonly_products(*, data_db: Path | None = None, artifacts: Path | None = None) -> ReadOnlyDataProducts:
    """Products over `data_db` (default: the platform data database)."""
    from ..runtime.repository import platform_artifact_root, platform_data_db_path
    from ..stores.structured.repository import SQLiteStructuredRepository
    from ..stores.unstructured.platform import PlatformUnstructuredRepository

    data_db = Path(data_db or platform_data_db_path())
    structured = SQLiteStructuredRepository(data_db, artifact_root=Path(artifacts or platform_artifact_root()),
                                            readonly=True)
    return ReadOnlyDataProducts(structured_repository=structured,
                                unstructured_repository=PlatformUnstructuredRepository(data_db))
