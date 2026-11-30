"""Explicit local/deployment configuration; no authentication bypass."""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

@dataclass
class Settings:
    root: Path = ROOT
    database: Path = field(default_factory=lambda: Path(os.environ.get('SUPPORT_DATABASE', str(ROOT / '.runtime/support.sqlite3'))))
    base_url: str = field(default_factory=lambda: os.environ.get('APP_BASE_URL', 'http://localhost:8000').rstrip('/'))
    issuer: str = field(default_factory=lambda: os.environ.get('OIDC_ISSUER', 'http://localhost:18080/realms/support').rstrip('/'))
    internal_issuer: str = field(default_factory=lambda: os.environ.get('OIDC_INTERNAL_ISSUER', 'http://localhost:18080/realms/support').rstrip('/'))
    client_id: str = 'support-web'
    client_secret: str = field(default_factory=lambda: os.environ.get('OIDC_CLIENT_SECRET', 'local-development-client-secret'))
    model: str = field(default_factory=lambda: os.environ.get('SUPPORT_LLM_MODEL', '').strip())
    mode: str = 'auto'

    @property
    def secure(self):
        return self.base_url.startswith('https://')
