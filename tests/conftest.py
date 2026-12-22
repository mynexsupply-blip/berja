import os
import pytest
from tests.safety import require_empty_test_db


@pytest.fixture(scope="session", autouse=True)
def isolated_test_environment(tmp_path_factory):
    with pytest.MonkeyPatch.context() as env:
        env.setenv("BERJA_SETTINGS_DIR", str(tmp_path_factory.mktemp("settings")))
        env.setenv("GEMINI_API_KEY", "")
        env.setenv("GEMINI_PUBLIC_WEB_ENABLED", "0")
        if os.getenv("BERJA_TEST_DB") == "1":
            require_empty_test_db()
        yield
