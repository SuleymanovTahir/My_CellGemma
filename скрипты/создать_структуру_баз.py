#!/usr/bin/env python3
"""Создаёт одинаковую схему CellGemma в локальном PostgreSQL и Supabase.

Скрипт только создаёт схему/таблицы и записывает версию миграции.
Он не загружает исходные файлы, медицинские данные или результаты CellGemma.
Все таблицы размещаются в отдельной схеме PostgreSQL: cellgemma.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from typing import Any

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
MIGRATIONS_DIR = ROOT / "database" / "migrations"
APP_NAME = "My_CellGemma schema initializer"

EXPECTED_TABLES = {
    "schema_migrations",
    "datasets",
    "compounds",
    "analysis_batches",
    "batch_conditions",
    "analysis_runs",
    "generation_chunks",
    "genes",
    "gene_results",
    "decoder_gene_values",
    "analysis_events",
    "analysis_errors",
    "analysis_artifacts",
    "dataset_assets",
    "dataset_cell_types",
    "dataset_qc_checks",
    "analysis_run_validations",
    "admin_audit_log",
}


def load_settings() -> None:
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=False)
    else:
        print(f"Внимание: файл .env не найден по пути {ENV_FILE}")


def local_connection_kwargs() -> dict[str, Any]:
    """Resolve and strictly validate a loopback PostgreSQL target for local migrations."""
    local_dsn = os.getenv("LOCAL_DATABASE_URL")
    if local_dsn:
        parsed = urlparse(local_dsn)
        if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {
            "localhost", "127.0.0.1", "::1"
        }:
            raise RuntimeError(
                "LOCAL_DATABASE_URL должен указывать только на PostgreSQL localhost. "
                "Удалённые адреса, включая Supabase, запрещены."
            )
        return {"conninfo": local_dsn}

    local_keys = (
        "LOCAL_PGHOST", "LOCAL_PGPORT", "LOCAL_PGDATABASE", "LOCAL_PGUSER",
        "LOCAL_PGPASSWORD", "LOCAL_POSTGRES_PASSWORD",
    )
    has_explicit_local_parameters = any(os.getenv(key) for key in local_keys)
    generic_dsn = os.getenv("DATABASE_URL")
    if generic_dsn and not has_explicit_local_parameters:
        parsed = urlparse(generic_dsn)
        if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {
            "localhost", "127.0.0.1", "::1"
        }:
            raise RuntimeError(
                "DATABASE_URL не указывает на локальный PostgreSQL. "
                "Для режима --only local настрой отдельные LOCAL_PG* переменные; "
                "для Supabase используй --only supabase."
            )
        return {"conninfo": generic_dsn}

    host = os.getenv("LOCAL_PGHOST") or os.getenv("PGHOST") or "localhost"
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(
            "Локальная миграция разрешена только на localhost/127.0.0.1/::1. "
            "Удалённый PGHOST не будет использован."
        )
    port = os.getenv("LOCAL_PGPORT") or os.getenv("PGPORT") or "5432"
    dbname = os.getenv("LOCAL_PGDATABASE") or os.getenv("PGDATABASE") or "cellgemma"
    user = os.getenv("LOCAL_PGUSER") or os.getenv("PGUSER") or "cellgemma_app"
    password = (
        os.getenv("LOCAL_PGPASSWORD")
        or os.getenv("LOCAL_POSTGRES_PASSWORD")
        or os.getenv("PGPASSWORD")
    )
    if not password and sys.stdin.isatty():
        password = getpass.getpass("Пароль локального PostgreSQL (ввод скрыт): ")
    if not password:
        raise RuntimeError(
            "Не найден пароль локального PostgreSQL. "
            "Добавь LOCAL_DATABASE_URL/LOCAL_PGPASSWORD в .env."
        )

    return {
        "host": host,
        "port": int(port),
        "dbname": dbname,
        "user": user,
        "password": password,
    }



def supabase_connection_kwargs() -> dict[str, Any]:
    required = (
        "SUPABASE_TEST_HOST",
        "SUPABASE_TEST_PORT",
        "SUPABASE_TEST_DATABASE",
        "SUPABASE_TEST_USER",
    )
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError(
            "Не найдены настройки Supabase в .env: " + ", ".join(missing)
        )

    password = os.getenv("SUPABASE_TEST_PASSWORD")
    if not password and sys.stdin.isatty():
        password = getpass.getpass("Пароль Supabase (ввод скрыт): ")
    if not password:
        raise RuntimeError(
            "Не найден SUPABASE_TEST_PASSWORD. "
            "Добавь его в локальный .env; GitHub Secret автоматически "
            "не передаётся на твой Mac."
        )

    return {
        "host": os.environ["SUPABASE_TEST_HOST"],
        "port": int(os.environ["SUPABASE_TEST_PORT"]),
        "dbname": os.environ["SUPABASE_TEST_DATABASE"],
        "user": os.environ["SUPABASE_TEST_USER"],
        "password": password,
        "sslmode": os.getenv("SUPABASE_TEST_SSLMODE", "require"),
    }


def split_sql(sql_text: str) -> list[str]:
    """Split SQL while respecting quoted strings, comments and dollar-quoted bodies."""
    statements: list[str] = []
    start = 0
    index = 0
    state = "normal"
    dollar_tag: str | None = None

    while index < len(sql_text):
        char = sql_text[index]
        nxt = sql_text[index + 1] if index + 1 < len(sql_text) else ""

        if state == "line_comment":
            if char == "\n":
                state = "normal"
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and nxt == "/":
                state = "normal"
                index += 2
            else:
                index += 1
            continue
        if state in {"single_quote", "double_quote"}:
            quote = "'" if state == "single_quote" else '"'
            if char == quote:
                if nxt == quote:
                    index += 2
                    continue
                state = "normal"
            elif char == "\\" and state == "single_quote":
                index += 2
                continue
            index += 1
            continue
        if state == "dollar_quote":
            if sql_text.startswith(dollar_tag or "", index):
                index += len(dollar_tag or "")
                state = "normal"
                dollar_tag = None
            else:
                index += 1
            continue

        if char == "-" and nxt == "-":
            state = "line_comment"
            index += 2
            continue
        if char == "/" and nxt == "*":
            state = "block_comment"
            index += 2
            continue
        if char == "'":
            state = "single_quote"
            index += 1
            continue
        if char == '"':
            state = "double_quote"
            index += 1
            continue
        if char == "$":
            match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", sql_text[index:])
            if match:
                dollar_tag = match.group(0)
                state = "dollar_quote"
                index += len(dollar_tag)
                continue
        if char == ";":
            statement = sql_text[start:index].strip()
            if statement:
                statements.append(statement)
            start = index + 1
        index += 1

    if state in {"single_quote", "double_quote", "block_comment", "dollar_quote"}:
        raise ValueError(f"Незакрытая SQL-конструкция: {state}")
    tail = sql_text[start:].strip()
    if tail:
        statements.append(tail)
    return statements



def migration_version(path: Path) -> int:
    match = re.match(r"^(\d+)_.*\.sql$", path.name)
    if not match:
        raise ValueError(f"Неправильное имя файла миграции: {path.name}")
    return int(match.group(1))


def ensure_migration_ledger(connection: psycopg.Connection[Any]) -> None:
    connection.execute("CREATE SCHEMA IF NOT EXISTS cellgemma")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS cellgemma.schema_migrations (
            version INTEGER PRIMARY KEY,
            filename TEXT NOT NULL,
            checksum_sha256 CHAR(64) NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    connection.commit()


def apply_migrations(connection: psycopg.Connection[Any]) -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not files:
        raise RuntimeError(f"Файлы миграций не найдены: {MIGRATIONS_DIR}")

    ensure_migration_ledger(connection)

    applied_rows = connection.execute(
        "SELECT version, checksum_sha256 FROM cellgemma.schema_migrations"
    ).fetchall()
    connection.commit()
    applied = {int(version): str(checksum).strip() for version, checksum in applied_rows}

    available_versions = {migration_version(path) for path in files}
    unknown_versions = sorted(set(applied) - available_versions)
    if unknown_versions:
        raise RuntimeError(
            "В базе есть версии миграций, которых нет в проекте: "
            + ", ".join(map(str, unknown_versions))
        )

    for path in files:
        version = migration_version(path)
        content = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()

        if version in applied:
            if applied[version] != checksum:
                raise RuntimeError(
                    f"Контрольная сумма миграции {path.name} отличается от уже применённой. "
                    "Не изменяй старые миграции; создай новую миграцию с новым номером."
                )
            print(f"  Миграция {path.name}: уже применена")
            continue

        statements = split_sql(content)
        if not statements:
            raise RuntimeError(f"Миграция пуста: {path.name}")

        with connection.transaction():
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                """
                INSERT INTO cellgemma.schema_migrations
                    (version, filename, checksum_sha256)
                VALUES (%s, %s, %s)
                """,
                (version, path.name, checksum),
            )
        print(f"  Миграция {path.name}: применена")

    rows = connection.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = 'cellgemma'
          AND table_type = 'BASE TABLE'
        """
    ).fetchall()
    connection.commit()
    actual_tables = {row[0] for row in rows}
    missing_tables = sorted(EXPECTED_TABLES - actual_tables)
    if missing_tables:
        raise RuntimeError(
            "После миграции отсутствуют таблицы: " + ", ".join(missing_tables)
        )

    schema_version = connection.execute(
        "SELECT COALESCE(MAX(version), 0) FROM cellgemma.schema_migrations"
    ).fetchone()[0]
    connection.commit()
    print(
        f"  Проверка схемы: OK; таблиц {len(EXPECTED_TABLES)}, "
        f"версия миграции {schema_version}"
    )


def initialize_target(label: str, kwargs: dict[str, Any]) -> bool:
    print(f"\n=== {label} ===")
    connection: psycopg.Connection[Any] | None = None
    try:
        kwargs = {
            **kwargs,
            "connect_timeout": 20,
            "application_name": APP_NAME,
        }
        conninfo = kwargs.pop("conninfo", None)
        if conninfo:
            connection = psycopg.connect(conninfo, **kwargs)
        else:
            connection = psycopg.connect(**kwargs)
        identity = connection.execute(
            "SELECT current_database(), current_user"
        ).fetchone()
        connection.commit()
        print(f"  Подключение: OK (database={identity[0]}, user={identity[1]})")
        apply_migrations(connection)
        print(f"  {label}: ГОТОВО")
        return True
    except Exception as exc:
        if connection is not None:
            try:
                connection.rollback()
            except Exception:
                pass
        print(f"  {label}: ОШИБКА ({type(exc).__name__}): {exc}")
        return False
    finally:
        if connection is not None:
            connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Создать структуру CellGemma в локальном PostgreSQL и/или Supabase."
    )
    parser.add_argument(
        "--only",
        choices=("both", "local", "supabase"),
        default="local",
        help="Какую базу инициализировать (по умолчанию только локальную).",
    )
    args = parser.parse_args()

    load_settings()

    targets: list[tuple[str, dict[str, Any] | None]] = []
    if args.only in ("both", "local"):
        try:
            targets.append(("Локальный PostgreSQL", local_connection_kwargs()))
        except Exception as exc:
            print(f"Не удалось подготовить локальное подключение: {exc}")
            targets.append(("Локальный PostgreSQL", None))

    if args.only in ("both", "supabase"):
        try:
            targets.append(("Supabase (тестовая база)", supabase_connection_kwargs()))
        except Exception as exc:
            print(f"Не удалось подготовить подключение Supabase: {exc}")
            targets.append(("Supabase (тестовая база)", None))

    results: list[bool] = []
    for label, kwargs in targets:
        if kwargs is None:
            results.append(False)
        else:
            results.append(initialize_target(label, kwargs))

    if results and all(results):
        print("\nГотово: структура CellGemma создана и проверена во всех выбранных базах.")
        print("Исходные файлы и медицинские данные в базы не загружались.")
        return 0

    print("\nИнициализация завершилась с ошибками. Успешные базы не откатываются.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
