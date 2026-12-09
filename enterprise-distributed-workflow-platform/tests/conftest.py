import os
from pathlib import Path

# Isolated SQLite database for repeatable tests; no PostgreSQL or Redis server required.
_test_db = Path('/tmp/flowops_platform_tests.db')
if _test_db.exists():
    _test_db.unlink()
os.environ['DATABASE_URL'] = f'sqlite:///{_test_db}'
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/15')
os.environ.setdefault('APP_SECRET_KEY', 'pytest-secret-key-that-is-long-enough-for-tests')
os.environ.setdefault('ADMIN_USERNAME', 'admin')
os.environ.setdefault('ADMIN_PASSWORD', 'ChangeMe123!')
