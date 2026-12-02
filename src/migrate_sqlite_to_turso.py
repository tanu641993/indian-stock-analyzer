import argparse
import sqlite3

from db_connection import DB_PATH, connect, uses_remote_database


BATCH_SIZE = 500


def quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def migrate(source_path=DB_PATH):
    if not uses_remote_database(DB_PATH):
        raise RuntimeError(
            "Set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN before migrating."
        )

    source = sqlite3.connect(source_path)
    try:
        target = connect(DB_PATH)
        try:
            existing_tables = target.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                """
            ).fetchall()
            if existing_tables:
                names = ", ".join(row[0] for row in existing_tables)
                raise RuntimeError(
                    "The Turso database is not empty "
                    f"({names}). Migration stopped without changing it."
                )

            schema = source.execute(
                """
                SELECT type, name, sql
                FROM sqlite_master
                WHERE sql IS NOT NULL
                  AND name NOT LIKE 'sqlite_%'
                  AND type IN ('table', 'view', 'index', 'trigger')
                ORDER BY CASE type
                    WHEN 'table' THEN 0
                    WHEN 'view' THEN 1
                    WHEN 'index' THEN 2
                    WHEN 'trigger' THEN 3
                END, name
                """
            ).fetchall()
            table_names = [
                row[0]
                for row in source.execute(
                    """
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                    ORDER BY name
                    """
                ).fetchall()
            ]

            for object_type, _name, statement in schema:
                if object_type == "table":
                    target.execute(statement)

            for table_name in table_names:
                quoted_table = quote_identifier(table_name)
                columns = [
                    row[1]
                    for row in source.execute(
                        f"PRAGMA table_info({quoted_table})"
                    ).fetchall()
                ]
                if not columns:
                    raise RuntimeError(
                        f"Cannot determine columns for table {table_name}."
                    )
                quoted_columns = ", ".join(
                    quote_identifier(column) for column in columns
                )
                insert_sql = (
                    f"INSERT INTO {quoted_table} ({quoted_columns}) VALUES "
                )
                cursor = source.execute(
                    f"SELECT {quoted_columns} FROM {quoted_table}"
                )
                copied = 0
                while True:
                    rows = cursor.fetchmany(BATCH_SIZE)
                    if not rows:
                        break
                    row_values = "(" + ", ".join("?" for _ in columns) + ")"
                    target.execute(
                        insert_sql
                        + ", ".join(row_values for _ in rows),
                        tuple(value for row in rows for value in row),
                    )
                    copied += len(rows)
                target.commit()
                remote_count = target.execute(
                    f"SELECT COUNT(*) FROM {quoted_table}"
                ).fetchone()[0]
                if remote_count != copied:
                    raise RuntimeError(
                        f"Row-count mismatch for {table_name}: "
                        f"copied {copied}, found {remote_count} in Turso."
                    )
                print(f"Migrated {copied:,} rows from {table_name}.")

            for object_type, _name, statement in schema:
                if object_type != "table":
                    target.execute(statement)
            target.commit()
            print(f"Migration complete: {len(table_names)} tables copied.")
        finally:
            target.close()
    finally:
        source.close()


def main():
    parser = argparse.ArgumentParser(
        description="Copy the local SQLite database into an empty Turso database."
    )
    parser.add_argument("--source", default=DB_PATH, help="Local SQLite database path")
    args = parser.parse_args()
    migrate(args.source)


if __name__ == "__main__":
    main()
