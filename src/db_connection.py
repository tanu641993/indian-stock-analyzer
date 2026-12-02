import os
import sqlite3


DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "database", "stocks.db")
)


def _is_primary_database(db_path):
    return os.path.normcase(os.path.abspath(os.fspath(db_path))) == os.path.normcase(
        DB_PATH
    )


def _turso_credentials():
    url = os.environ.get("TURSO_DATABASE_URL")
    token = os.environ.get("TURSO_AUTH_TOKEN")
    if bool(url) != bool(token):
        raise RuntimeError(
            "Both TURSO_DATABASE_URL and TURSO_AUTH_TOKEN must be configured."
        )
    return url, token


def uses_remote_database(db_path=DB_PATH):
    if not _is_primary_database(db_path):
        return False
    url, token = _turso_credentials()
    return bool(url and token)


def connect(db_path=DB_PATH):
    if not _is_primary_database(db_path):
        return sqlite3.connect(db_path)

    url, token = _turso_credentials()
    if not url:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            raise RuntimeError(
                "Configure TURSO_DATABASE_URL and TURSO_AUTH_TOKEN "
                "in the GitHub Actions secrets."
            )
        return sqlite3.connect(db_path)

    import turso_serverless

    return turso_serverless.connect(url, auth_token=token)
