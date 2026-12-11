"""Configuration, with environment taking precedence over the local .env."""
import os
from pathlib import Path
from dataclasses import dataclass
ROOT = Path(__file__).resolve().parents[2]

def load_env():
    path = ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if line.strip() and not line.lstrip().startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

@dataclass(frozen=True)
class Settings:
    db_path: Path
    ai_mode: str = 'local'
    ai_base_url: str = 'https://api.openai.com/v1'
    ai_model: str = 'gpt-4o-mini'
    ai_api_key: str = ''
    ai_timeout: float = 4.0
    cookie_secure: bool = False
    database_url: str = ""
    qdrant_url: str = ""
    redis_url: str = ""
    operator_password: str = ""
    knowledge_release_path: str = ""
    ranking_strategy: str = "adaptive"

    def __post_init__(self):
        if self.ranking_strategy not in {"adaptive", "rrf"}:
            raise ValueError("RAG_RANKING_STRATEGY must be adaptive or rrf")

    @classmethod
    def from_env(cls):
        load_env()
        path = Path(os.getenv('DATA_PATH', str(ROOT / 'data' / 'servicing.db')))
        if not path.is_absolute(): path = ROOT / path
        return cls(path, os.getenv('AI_MODE','local'), os.getenv('AI_BASE_URL','https://api.openai.com/v1'),
                   os.getenv('AI_MODEL','gpt-4o-mini'), os.getenv('AI_API_KEY',''),
                   float(os.getenv('AI_TIMEOUT_SECONDS','4')), os.getenv('COOKIE_SECURE','false').lower()=='true',
                   os.getenv('DATABASE_URL',''), os.getenv('QDRANT_URL',''), os.getenv('REDIS_URL',''), os.getenv('OPS_PASSWORD',''), os.getenv('KNOWLEDGE_RELEASE_PATH',''),
                   os.getenv('RAG_RANKING_STRATEGY','adaptive').strip().lower())
