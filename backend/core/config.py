import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = Path(os.getenv("MEDIQ_DB_PATH", BASE_DIR / "mediq.db"))
SCHEMA_PATH = BASE_DIR / "backend" / "db" / "schema.sql"

JWT_SECRET_KEY = os.getenv("MEDIQ_JWT_SECRET", "mediq-dev-secret-change-in-prod-2026")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 12
