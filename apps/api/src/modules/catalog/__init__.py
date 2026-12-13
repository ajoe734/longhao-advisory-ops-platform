"""Portfolio catalogue bounded context used by the M05 Pantheon adapter.

The catalogue deliberately owns only the LongGood listing and review records.
Pantheon remains authoritative for legal entity, pool, agent, portfolio and
snapshot facts; those facts are retained as immutable source snapshots here.
"""

from .repository import CatalogRepository
from .service import PortfolioCatalogService

__all__ = ["CatalogRepository", "PortfolioCatalogService"]
