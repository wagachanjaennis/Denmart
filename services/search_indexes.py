"""Best-effort PostgreSQL trigram indexes for fast catalogue type-ahead search."""
from __future__ import annotations
import threading
from sqlalchemy import text
from extensions import db

_lock = threading.Lock()
_ready = False
_attempted = False


def ensure_catalogue_search_indexes() -> bool:
    global _ready, _attempted
    if _ready:
        return True
    if _attempted:
        return False
    if db.engine.dialect.name != "postgresql":
        return False
    with _lock:
        if _ready:
            return True
        if _attempted:
            return False
        _attempted = True
        try:
            with db.engine.begin() as connection:
                connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                statements = (
                    "CREATE INDEX IF NOT EXISTS ix_products_name_trgm ON products USING gin (name gin_trgm_ops)",
                    "CREATE INDEX IF NOT EXISTS ix_products_brand_trgm ON products USING gin (brand gin_trgm_ops)",
                    "CREATE INDEX IF NOT EXISTS ix_products_keywords_trgm ON products USING gin (search_keywords gin_trgm_ops)",
                    "CREATE INDEX IF NOT EXISTS ix_product_aliases_alias_trgm ON product_aliases USING gin (alias gin_trgm_ops)",
                )
                for statement in statements:
                    connection.execute(text(statement))
            _ready = True
            return True
        except Exception:
            # Search remains functional without the optional extension/indexes;
            # never let an index permission issue take the storefront offline.
            try:
                import logging
                logging.getLogger("denmart.search").warning("Catalogue trigram index setup was unavailable", exc_info=True)
            except Exception:
                pass
            return False
