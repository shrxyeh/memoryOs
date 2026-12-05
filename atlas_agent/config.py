"""Local configuration; dotenv values are data, never shell commands."""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import re


class ConfigError(ValueError):
    pass


def load_env(path: Path = Path('.env')) -> None:
    if not path.exists():
        return
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, sep, value = line.partition('=')
        name, value = name.strip(), value.strip()
        if not sep or not re.fullmatch(r'[A-Z][A-Z0-9_]*', name):
            raise ConfigError(f'Invalid .env assignment on line {line_number}.')
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                raise ConfigError(f'Unclosed .env quote on line {line_number}.')
            value = value[1:-1]
        os.environ.setdefault(name, value)


def positive_seconds(name: str, default: str) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        raise ConfigError(f'{name} must be a positive number.') from None
    if not math.isfinite(value) or value <= 0:
        raise ConfigError(f'{name} must be a positive finite number.')
    return value


@dataclass(frozen=True)
class Config:
    api_key: str
    api_url: str
    owner: str
    run_id: str
    request_timeout: float
    job_timeout: float

    @classmethod
    def from_env(cls) -> 'Config':
        load_env()
        key = os.environ.get('MEMORYOS_API_KEY', '').strip()
        if not key:
            raise ConfigError('Set MEMORYOS_API_KEY in your local .env file.')
        owner = os.environ.get('MEMORYOS_TEST_OWNER', 'atlas_test_user_01')
        run_id = os.environ.get('MEMORYOS_RUN_ID', 'atlas-assignment-01')
        for name, value in [('MEMORYOS_TEST_OWNER', owner), ('MEMORYOS_RUN_ID', run_id)]:
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value):
                raise ConfigError(f'{name} must use 1–100 letters, numbers, underscores or hyphens.')
        return cls(key, os.environ.get('MEMORYOS_API_URL', 'https://api.memoryo.dev'),
                   owner, run_id, positive_seconds('MEMORYOS_REQUEST_TIMEOUT', '5'),
                   positive_seconds('MEMORYOS_JOB_TIMEOUT', '120'))
