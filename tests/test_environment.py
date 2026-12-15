def test_python_version():
    import sys

    assert sys.version_info >= (3, 12), "Python 3.12 or newer is required"


def test_removed_settings_in_env_file_are_ignored(tmp_path):
    from app.config import Settings

    env_file = tmp_path / ".env"
    env_file.write_text("MLFLOW_ENABLED=false\nSQL_MAX_ROWS=7\n", encoding="utf-8")

    assert Settings(_env_file=env_file).sql_max_rows == 7
