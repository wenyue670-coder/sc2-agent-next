"""Inspect Battle.net product.db for registered game paths (diagnostic only)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB = Path(r"C:\ProgramData\Battle.net\Agent\product.db")


def main() -> None:
    con = sqlite3.connect(str(DB))
    cur = con.cursor()
    tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    print("tables:", tables)
    for table in tables:
        print(f"\n--- {table} ---")
        try:
            cols = [c[1] for c in cur.execute(f"PRAGMA table_info({table})")]
            print("cols:", cols)
            rows = cur.execute(f"SELECT * FROM {table} LIMIT 20").fetchall()
            for row in rows:
                print(row)
        except Exception as exc:
            print("error:", exc)
    con.close()


if __name__ == "__main__":
    main()
