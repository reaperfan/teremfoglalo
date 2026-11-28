import pytest

from backend.database import make_engine


@pytest.mark.parametrize("prefix", ["postgres://", "postgresql://"])
def test_postgresql_urls_use_installed_psycopg2_driver(prefix):
    engine = make_engine(f"{prefix}test:test@localhost/teremfoglalo_test")
    try:
        assert engine.url.drivername == "postgresql+psycopg2"
    finally:
        engine.dispose()
