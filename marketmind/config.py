from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    project_root: Path
    database_path: Path
    eodhd_api_token: str | None
    exchanges: tuple[str, ...]
    api_host: str
    api_port: int
    auto_update: bool
    update_interval_hours: int
    max_symbols_per_cycle: int
    daily_api_credit_budget: int
    ipoguru_api_key: str | None = None
    ipoguru_daily_request_budget: int = 10
    public_updates: bool = False
    benchmark_symbols: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_env(cls, project_root: Path = PROJECT_ROOT) -> "Settings":
        _load_dotenv(project_root / ".env")

        raw_path = Path(os.getenv("MARKETMIND_DB_PATH", "data/marketmind.sqlite3"))
        database_path = raw_path if raw_path.is_absolute() else project_root / raw_path
        exchanges = tuple(
            item.strip().upper()
            for item in os.getenv("MARKETMIND_EXCHANGES", "NSE,BSE").split(",")
            if item.strip()
        )
        benchmarks = []
        for item in os.getenv("MARKETMIND_BENCHMARK_SYMBOLS", "").split(","):
            if not item.strip():
                continue
            if "=" not in item:
                raise ValueError(
                    "MARKETMIND_BENCHMARK_SYMBOLS entries must use EXCHANGE=TICKER.INDX."
                )
            exchange_code, ticker = (
                value.strip().upper() for value in item.split("=", 1)
            )
            if (
                exchange_code not in exchanges
                or not ticker.endswith(".INDX")
                or not ticker.split(".", 1)[0]
            ):
                raise ValueError(
                    "Each benchmark must map a configured exchange to an EODHD .INDX ticker."
                )
            benchmarks.append((exchange_code, ticker))
        token = os.getenv("EODHD_API_TOKEN", "").strip() or None
        ipo_key = os.getenv("IPOGURU_API_KEY", "").strip() or None
        default_auto_update = token is not None or ipo_key is not None
        raw_auto_update = os.getenv("MARKETMIND_AUTO_UPDATE")
        auto_update = (
            raw_auto_update.strip().lower() in {"1", "true", "yes", "on"}
            if raw_auto_update is not None
            else default_auto_update
        )

        return cls(
            project_root=project_root,
            database_path=database_path,
            eodhd_api_token=token,
            exchanges=exchanges or ("NSE", "BSE"),
            api_host=os.getenv("MARKETMIND_API_HOST", "127.0.0.1"),
            api_port=int(os.getenv("MARKETMIND_API_PORT", "8000")),
            public_updates=os.getenv("MARKETMIND_PUBLIC_UPDATES", raw_auto_update or "true").lower() in {"1", "true", "yes", "on"},
            auto_update=auto_update and (token is not None or ipo_key is not None),
            update_interval_hours=max(
                1, int(os.getenv("MARKETMIND_UPDATE_INTERVAL_HOURS", "24"))
            ),
            max_symbols_per_cycle=max(
                1, int(os.getenv("MARKETMIND_MAX_SYMBOLS_PER_CYCLE", "1"))
            ),
            daily_api_credit_budget=max(
                1,
                int(
                    os.getenv(
                        "EODHD_DAILY_API_CREDIT_BUDGET",
                        os.getenv("EODHD_DAILY_API_CALL_BUDGET", "19"),
                    )
                ),
            ),
            ipoguru_api_key=ipo_key,
            ipoguru_daily_request_budget=max(
                1, int(os.getenv("IPOGURU_DAILY_REQUEST_BUDGET", "10"))
            ),
            benchmark_symbols=tuple(benchmarks),
        )
