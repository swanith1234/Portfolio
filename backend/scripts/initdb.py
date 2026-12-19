"""Create every table. Run once: `python -m scripts.initdb` from backend/."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.db import dispose, init_db  # noqa: E402

if __name__ == "__main__":
    settings = get_settings()
    print(f"store: {'postgres' if settings.supabase_on else settings.database_url}")
    init_db()
    print("schema ready")
    dispose()
