import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ.update({
    "SERVICE_API_KEY": "test-key",
    "OLLAMA_API_KEYS": "k1,k2,k3",
    "SENIORS_URL": "http://dbapi.test/save",
    "DUPLICATE_CHECK_API_URL": "http://dbapi.test/exists",
    "DB_PATH": os.path.join(_tmp, "jobs.db"),
    "LOG_DIR": os.path.join(_tmp, "logs"),
    "WORKERS": "2",
    # local .env ki tuning/bulk settings tests ko na badlein (dotenv existing env var override nahi karta)
    "BULK_SAVE_URL": "", "BULK_API_KEY": "", "BULK_SIZE": "30", "BULK_MAX_WAIT": "5",
    "WORKER_API_CHECK": "always", "SUBMIT_API_CHECK": "0", "MAX_BATCH": "200",
    "API_MAX_CONCURRENCY": "8", "API_MIN_INTERVAL": "0.08", "DUPLICATE_CHECK_TIMEOUT": "30",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SAMPLES = Path(__file__).parent / "samples"


def sample(name: str) -> str:
    return (SAMPLES / name).read_text(encoding="utf-8")
