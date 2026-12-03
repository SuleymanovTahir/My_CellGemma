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
    def test_split_sql_respects_comments_strings_and_dollar_quoted_bodies(self):
        sql = """-- semicolon in a comment ;
SELECT 'value; still one statement', "quoted;identifier";
/* block ; comment */
DO $migration$
BEGIN
    PERFORM 'inside; body';
    PERFORM $$also; inside$$;
END;
$migration$;
SELECT 3;
"""
        statements = MIGRATIONS.split_sql(sql)
        self.assertEqual(len(statements), 3)
        self.assertIn("DO $migration$", statements[1])
        self.assertIn("PERFORM $$also; inside$$", statements[1])
        self.assertEqual(statements[2], "SELECT 3")

    def test_split_sql_rejects_unclosed_quoted_body(self):
        with self.assertRaisesRegex(ValueError, "Незакрытая"):
            MIGRATIONS.split_sql("DO $migration$ BEGIN PERFORM 1;")

    def test_local_database_url_rejects_remote_host(self):
        with patch.dict(
            os.environ,
            {"LOCAL_DATABASE_URL": "postgresql://user:pass@db.example.com:5432/cellgemma"},
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "только для PostgreSQL на localhost"):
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
