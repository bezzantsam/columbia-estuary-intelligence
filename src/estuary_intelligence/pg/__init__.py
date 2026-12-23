"""PostgreSQL information-system layer for Columbia Estuary Intelligence.

Schema and migrations live in ``db/migrations``; the data model is described in
``docs/iee505/DATA_MODEL.md``. The connection string is read from the
``CEI_DATABASE_URL`` environment variable and is never printed.
"""

DATABASE_URL_ENV = "CEI_DATABASE_URL"
SCHEMA = "cei"
