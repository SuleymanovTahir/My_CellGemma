from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "скрипты" / "создать_структуру_баз.py"
SPEC = importlib.util.spec_from_file_location("cellgemma_schema_initializer", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load CellGemma migration script")
MIGRATIONS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATIONS)


class MigrationScriptTests(unittest.TestCase):
    def test_migration_files_are_sequential_and_named_correctly(self):
        files = sorted(MIGRATIONS.MIGRATIONS_DIR.glob("*.sql"))
        self.assertEqual([MIGRATIONS.migration_version(path) for path in files], [1, 2, 3, 4, 5, 6])
        for path in files:
            self.assertTrue(path.read_text(encoding="utf-8").strip(), path.name)

    def test_sql_migrations_have_balanced_dollar_quote_delimiters(self):
        for path in sorted(MIGRATIONS.MIGRATIONS_DIR.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            self.assertEqual(
                sql.count("AS $$"),
                sql.count("$$;"),
                f"{path.name} has an unbalanced PL/pgSQL body delimiter",
            )
            self.assertNotIn("AS $\\n", sql, f"{path.name} contains a broken AS $ delimiter")
            self.assertNotIn("\\n$;", sql, f"{path.name} contains a broken closing dollar delimiter")

    def test_local_database_url_rejects_remote_host(self):
        with patch.dict(
            os.environ,
            {"LOCAL_DATABASE_URL": "postgresql://user:pass@db.example.com:5432/cellgemma"},
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "только на PostgreSQL localhost"):
                MIGRATIONS.local_connection_kwargs()

    def test_generic_database_url_is_also_restricted_to_loopback(self):
        with patch.dict(
            os.environ,
            {"DATABASE_URL": "postgresql://user:pass@localhost:5432/cellgemma"},
            clear=True,
        ):
            kwargs = MIGRATIONS.local_connection_kwargs()
            self.assertIn("conninfo", kwargs)

    def test_generic_pg_host_rejects_remote_host(self):
        with patch.dict(
            os.environ,
            {"PGHOST": "db.example.com", "PGPASSWORD": "test"},
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "только на localhost"):
                MIGRATIONS.local_connection_kwargs()


if __name__ == "__main__":
    unittest.main()
