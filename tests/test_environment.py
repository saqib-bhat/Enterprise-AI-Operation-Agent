import pytest
from pydantic import ValidationError

from app.config import Settings


def test_python_version():
    import sys

    assert sys.version_info >= (3, 12), "Python 3.12 or newer is required"



@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_postgres_addresses_from_any_host_are_accepted(scheme):
    assert Settings(database_url=f"{scheme}://u:p@db/ops").database_url == "postgresql+psycopg://u:p@db/ops"


def test_an_old_sqlite_address_stops_the_app_with_a_clear_message():
    with pytest.raises(ValidationError, match="must be a postgresql:// address"):
        Settings(database_url="sqlite:///./data/operations.db")


def test_removed_settings_in_env_file_are_ignored(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("MLFLOW_ENABLED=false\nSQL_MAX_ROWS=7\n", encoding="utf-8")

    assert Settings(_env_file=env_file).sql_max_rows == 7
