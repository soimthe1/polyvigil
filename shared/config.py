"""
All configuration lives here. Two sources, never overlapping:

  config/config.yaml        every setting that is not a secret (AI profiles under `ai:`)
  config/config.prod.yaml   production differences, merged over config.yaml when APP_ENV=prod
  config/local/             your own values (git-ignored): local/config.yaml, then
                            local/config.prod.yaml when APP_ENV=prod, merged last
  environment               secrets only. Every *_env key in the YAML names the variable;
                            resolve_secret() reads it at call time. Development loads them
                            from the repo-root .env; production passes .env.prod through
                            compose `env_file:`.

Unknown keys and secret-looking keys in the YAML stop startup with an error naming the key.
LLM access goes through shared/ai_providers.py, configured here from `ai:`.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote_plus

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from shared import ai_providers

_REPO_ROOT = Path(__file__).resolve().parent.parent

# Config folder: <repo>/config locally, /app/config in the containers (mounted read-only).
CONFIG_DIR_CANDIDATES = (_REPO_ROOT / "config", Path("/app/config"))

# Development secrets. Never overrides a variable that is already set (compose env_file).
load_dotenv(_REPO_ROOT / ".env", override=False)

# Words that mark a secret: such keys belong in .env, never in YAML (*_env pointers are fine).
_SECRET_WORDS = ("password", "secret", "token", "api_key", "apikey")


class ConfigError(RuntimeError):
    pass


class _Strict(BaseModel):
    """Base for every config section: unknown keys are rejected at startup."""

    model_config = ConfigDict(extra="forbid")


def resolve_secret(env_var_name: Optional[str]) -> Optional[str]:
    if not env_var_name:
        return None
    value = os.environ.get(env_var_name)
    if value is None and os.environ.get(f"{env_var_name}_FILE"):
        # Docker-secrets style: the variable names a file holding the value.
        value = Path(os.environ[f"{env_var_name}_FILE"]).read_text(encoding="utf-8").strip()
    if value is None:
        raise RuntimeError(f"Required environment variable '{env_var_name}' is not set")
    return value


class SqlServerConfig(_Strict):
    name: str
    host: str
    port: int = 1433
    database: str = "master"  # login/default database only - doesn't affect what gets monitored
    databases_to_monitor: list[str] = []  # DBs to scan for fragmentation/stale stats; empty = just `database`
    type: Literal["standalone", "ag_listener"] = "standalone"
    auth: Literal["sql", "windows"] = "sql"
    username: Optional[str] = None
    password_env: Optional[str] = None
    driver: str = "ODBC Driver 18 for SQL Server"
    encrypt: bool = True
    trust_server_certificate: bool = True
    connection_timeout_seconds: int = 10
    # Set when the SQL Server node is managed in the console (shared/runtime_settings.py):
    # the decrypted password from the database, used instead of password_env.
    _password_override: Optional[str] = PrivateAttr(default=None)

    @property
    def password(self) -> Optional[str]:
        if self._password_override is not None:
            return self._password_override
        return resolve_secret(self.password_env)


class CollectionConfig(_Strict):
    current_state_interval_seconds: int = 60
    pain_points_interval_seconds: int = 300
    query_stats_interval_seconds: int = 300
    top_n_queries: int = 25


class AnalysisConfig(_Strict):
    rule_engine_interval_seconds: int = 900
    trend_engine_interval_seconds: int = 3600
    query_analyzer_interval_seconds: int = 1800
    trend_lookback_days: int = 14
    # query_analyzer.py's active_keys is built from a narrow, ROTATING top-N
    # sample of sys.dm_exec_query_stats (see engine/collectors/query_stats.py),
    # not an exhaustive scan - on a server with thousands of distinct
    # queries/procs, a flagged query_hash can rotate OUT of that sample
    # (plan cache eviction, a busier query taking its slot) without ever
    # being fixed. Resolving a finding the instant its key is absent from
    # ONE cycle's sample was silently wiping the whole query-analysis list
    # on almost any quiet cycle. This requires a finding to have gone
    # unseen for this many days (several consecutive analyzer cycles, not
    # just one) before it's auto-resolved. See engine/analyzers/common.py's
    # auto_resolve_stale().
    query_analysis_stale_after_days: int = 3

    # --- v2 "microscopic" query analysis knobs ---
    # Plan-based checks (engine/analyzers/plan_analysis.py): a scan/lookup
    # estimated below these row counts is normal and not worth flagging -
    # raise these if findings feel too noisy for genuinely small tables,
    # lower them for a stricter net. These are ESTIMATED rows from the
    # cached/compiled plan, never actual runtime row counts (see
    # plan_analysis.py's module docstring for why).
    plan_scan_row_threshold: int = 50_000
    plan_lookup_row_threshold: int = 10_000

    # Ad-hoc/non-parameterized query "storm" detection: how many distinct
    # query_hash values sharing the same LITERAL-STRIPPED shape, within one
    # analyzer cycle's window, before it's flagged as effectively one
    # unparameterized query pattern hiding behind many separate plan-cache
    # entries (each individually too small/rare to rank in a normal top-N
    # query list).
    adhoc_storm_min_distinct_hashes: int = 5

    # Plan/parameter-sniffing instability: how many days of QuerySample
    # history to compare per query_hash (capped by
    # maintenance.query_samples_retention_days, since rows older than that
    # are already gone), and how large a max/min avg_duration_ms ratio
    # across that history counts as "unstable" rather than normal variance.
    plan_instability_lookback_days: int = 7
    plan_instability_ratio_threshold: float = 8.0


class PostgresConfig(_Strict):
    host: str
    port: int = 5432
    db: str
    user: str
    password_env: str

    @property
    def password(self) -> str:
        return resolve_secret(self.password_env)

    @property
    def sqlalchemy_url(self) -> str:
        user = quote_plus(self.user)
        password = quote_plus(self.password)
        return f"postgresql+psycopg2://{user}:{password}@{self.host}:{self.port}/{self.db}"


class InfluxConfig(_Strict):
    url: str
    token_env: str
    org: str
    bucket: str

    @property
    def token(self) -> str:
        return resolve_secret(self.token_env)


class QdrantConfig(_Strict):
    enabled: bool = True
    url: str
    collection: str = "sql_antipatterns"


class StorageConfig(_Strict):
    postgres: PostgresConfig
    influxdb: InfluxConfig
    qdrant: QdrantConfig


class LlmConfig(_Strict):
    """Narrative behaviour. Provider, endpoint, model, timeout and thinking control are the
    `ai.default` profile (shared/ai_providers.py); `ai.default.enabled: false` switches every
    LLM feature off and findings use their deterministic templates."""

    fallback_to_template_on_error: bool = True

    @property
    def enabled(self) -> bool:
        from shared import runtime_settings  # lazy: runtime_settings imports the DB layer

        runtime_settings.refresh_ai()
        return ai_providers.enabled("default")


class ThresholdsConfig(_Strict):
    disk_free_warning_pct: float = 15
    disk_free_critical_pct: float = 5
    blocking_duration_seconds: int = 30
    fragmentation_warning_pct: float = 30
    fragmentation_critical_pct: float = 50
    stats_stale_days: int = 7
    tempdb_contention_wait_ms: int = 5000
    cpu_high_pct: float = 85
    page_life_expectancy_min_seconds: int = 300

    # --- added for Tier 1/2 checks ---
    long_running_transaction_warning_seconds: int = 300
    long_running_transaction_critical_seconds: int = 1800
    io_latency_warning_ms: float = 20
    io_latency_critical_ms: float = 100
    vlf_count_warning: int = 500
    vlf_count_critical: int = 1000
    log_used_pct_warning: float = 80
    log_used_pct_critical: float = 95
    deadlock_lookback_minutes: int = 60
    backup_full_stale_days: int = 2
    backup_log_stale_hours: int = 24  # only applies to FULL/BULK_LOGGED recovery model databases


class LanguageConfig(_Strict):
    default: Literal["en", "ar"] = "en"
    available: list[str] = ["en", "ar"]


class ApiConfig(_Strict):
    cors_origins: list[str] = []


class AgentToolsConfig(_Strict):
    """Read-only, on-demand endpoints under /api/agent-tools (see
    api/routers/agent_tools.py) meant to be called by an EXTERNAL agent-
    orchestration platform as tools inside a genuine multi-step tool-calling
    loop - the "Query Investigator" agentic pilot. NOT used by this app's own
    frontend, which never needs a live SQL Server round trip (see
    api/routers/queries.py etc. - everything there reads Postgres only).

    Off by default: turning this on is what pulls pyodbc + the ODBC driver
    into the api image (see api/Dockerfile) and opens a live DMV-query path
    reachable over HTTP, so it's an explicit opt-in, not a side effect of
    upgrading. When enabled, api_key_env SHOULD also be set - without it,
    any caller that can reach the api container's port can run these
    queries against the live SQL Server target.

    n8n itself is deliberately NOT part of this repo or this config's
    concern - it's a standalone, org-shared platform (its own compose stack,
    its own folder, potentially other apps' agents too), which is exactly
    why this section only exposes a plain pointer to it (n8n_webhook_url)
    rather than anything about how n8n is deployed. This app is a n8n
    CONSUMER (something else's agent calls back into /api/agent-tools/*)
    and, once wired up, a n8n CALLER (this field) - never n8n's owner."""
    enabled: bool = False
    api_key_env: Optional[str] = None
    # Where this app would POST to trigger the separately-run n8n "Query
    # Investigator" webhook, once something in api/ or web/ actually calls
    # out to it (not wired up yet - see n8n's own README, "Not wired up
    # yet" section). Just a forward-pointing config value today; empty/unset
    # is a safe no-op. Never a secret, so it's a plain field here, not an
    # *_env indirection - same treatment as ai.default.base_url etc.
    n8n_webhook_url: Optional[str] = None

    @property
    def api_key(self) -> Optional[str]:
        return resolve_secret(self.api_key_env)


MAX_RETENTION_DAYS = 30  # policy: nothing older than 30 days is kept anywhere


class MaintenanceConfig(_Strict):
    interval_seconds: int = 21600  # 6 hours - this is housekeeping, doesn't need to run often
    resolved_findings_retention_days: int = Field(30, ge=1, le=MAX_RETENTION_DAYS)
    query_samples_retention_days: int = Field(14, ge=1, le=MAX_RETENTION_DAYS)
    node_samples_retention_hours: int = Field(72, ge=1, le=MAX_RETENTION_DAYS * 24)  # history behind the fleet charts


class SmtpConfig(_Strict):
    """Outbound mail server settings. Kept generic (not alert-specific) so
    any future feature can reuse the exact same configured mailbox instead
    of wiring a second email client - see shared/notifications/email_client.py."""

    host: str
    port: int = 587
    use_tls: bool = True   # STARTTLS on a plaintext connection (typical for port 587)
    use_ssl: bool = False  # implicit TLS from connect (typical for port 465) - mutually exclusive with use_tls
    username: Optional[str] = None
    password_env: Optional[str] = None
    from_address: str
    from_name: str = "PolyVigil"
    timeout_seconds: int = 10

    @property
    def password(self) -> Optional[str]:
        return resolve_secret(self.password_env)


class Pop3Config(_Strict):
    """Inbound mailbox settings - NOT used by anything in this app today
    (alerts are send-only), wired up purely so a future feature (or another
    app sharing this same mailbox) can read mail through the identical
    config section rather than duplicating connection settings."""

    enabled: bool = False
    host: str = ""
    port: int = 995
    use_ssl: bool = True
    username: Optional[str] = None
    password_env: Optional[str] = None
    timeout_seconds: int = 10

    @property
    def password(self) -> Optional[str]:
        return resolve_secret(self.password_env)


class EmailConfig(_Strict):
    """Generic email service - SMTP (send) + optional POP3 (receive).
    Deliberately not alert-specific: this section and
    shared/notifications/email_client.py know nothing about "findings" -
    they're a plain, reusable mail client, the same way engine/connectors
    wraps SQL Server/InfluxDB/Qdrant. The finding-alert feature (below, in
    AlertsConfig) is just one caller of it."""

    enabled: bool = False
    smtp: Optional[SmtpConfig] = None
    pop3: Pop3Config = Pop3Config()


class AlertChannelsConfig(_Strict):
    email: bool = True
    in_app: bool = True


class AlertsConfig(_Strict):
    """Feature-level toggle for finding alerts, built on top of EmailConfig
    but independently switchable - e.g. email can be configured and
    reachable while alerts.enabled stays false, or in_app alerts can run
    with email off entirely."""

    enabled: bool = False
    channels: AlertChannelsConfig = AlertChannelsConfig()
    min_severity: Literal["critical", "warning", "info"] = "critical"
    recipients: list[str] = []  # one or many email addresses
    check_interval_seconds: int = 300
    cooldown_minutes: int = 0  # 0 = alert once per finding while it stays open, never repeat


class LdapConfig(_Strict):
    url: str = ""
    user_dn_template: str = "{username}"
    start_tls: bool = False
    timeout_seconds: int = 5


class AuthConfig(_Strict):
    """Sign-in. Off: the console opens without a login. On: LDAP bind against ldap.url."""

    enabled: bool = False
    session_hours: int = 12
    secret_env: str = "POLYVIGIL_AUTH_SECRET"
    ldap: LdapConfig = LdapConfig()
    # Admins (full rights) when sign-in is on; every other directory user who signs in is a viewer.
    admin_users: list[str] = []
    # Session cookie HTTPS-only. None: follow the request (https -> Secure). Set true behind a TLS proxy.
    cookie_secure: bool | None = None


class ReportsConfig(_Strict):
    """Estate report (shared/report.py). Always available on the Report page; the weekly e-mail is
    optional and goes through the internal SMTP relay configured under `email:`."""

    email_enabled: bool = False
    recipients: list[str] = []
    weekday: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"] = "mon"
    hour: int = Field(7, ge=0, le=23)          # server time
    days: int = Field(7, ge=1, le=30)          # period the report covers
    console_url: str = ""                      # e.g. https://polyvigil.example.com: adds a link to the full report


class AppConfig(_Strict):
    ai: dict  # validated by ai_providers.configure()
    sql_server: SqlServerConfig
    collection: CollectionConfig
    analysis: AnalysisConfig
    storage: StorageConfig
    llm: LlmConfig = LlmConfig()
    thresholds: ThresholdsConfig
    language: LanguageConfig
    api: ApiConfig
    maintenance: MaintenanceConfig = MaintenanceConfig()
    email: EmailConfig = EmailConfig()
    alerts: AlertsConfig = AlertsConfig()
    agent_tools: AgentToolsConfig = AgentToolsConfig()
    auth: AuthConfig = AuthConfig()
    reports: ReportsConfig = ReportsConfig()


def _merge(base: dict, overlay: dict) -> dict:
    out = dict(base)
    for key, value in overlay.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _reject_secrets(node, path: str = "") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            lowered = str(key).lower()
            if any(word in lowered for word in _SECRET_WORDS) and not lowered.endswith("_env"):
                raise ConfigError(f"{path}{key}: secrets belong in .env / .env.prod, not in config YAML")
            _reject_secrets(value, f"{path}{key}.")


def config_dir() -> Path:
    for candidate in CONFIG_DIR_CANDIDATES:
        if (candidate / "config.yaml").is_file():
            return candidate
    searched = ", ".join(str(p / "config.yaml") for p in CONFIG_DIR_CANDIDATES)
    raise ConfigError(f"config.yaml not found. Searched: {searched}")


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def read_yaml(app_env: str) -> dict:
    """config.yaml -> config.prod.yaml (prod) -> local/config.yaml -> local/config.prod.yaml (prod)."""
    folder = config_dir()
    if app_env == "prod" and not (folder / "config.prod.yaml").is_file():
        raise ConfigError(f"APP_ENV=prod but {folder / 'config.prod.yaml'} is missing")
    raw: dict = {}
    for path in (folder / "config.yaml", folder / "config.prod.yaml",
                 folder / "local" / "config.yaml", folder / "local" / "config.prod.yaml"):
        if path.name == "config.prod.yaml" and app_env != "prod":
            continue
        if path.is_file():
            raw = _merge(raw, _load(path))
    return raw


def validate(raw: dict) -> AppConfig:
    """Check a merged config dict and install its `ai:` profiles. Raises on unknown or
    secret-looking keys."""
    _reject_secrets(raw)
    cfg = AppConfig(**raw)
    ai_providers.configure(cfg.ai, base_dir=config_dir().parent)
    from shared import runtime_settings

    runtime_settings.set_file_ai(cfg.ai, base_dir=config_dir().parent)
    return cfg


@lru_cache(maxsize=1)
def load_config() -> AppConfig:
    app_env = os.environ.get("APP_ENV", "dev").strip().lower()
    return validate(read_yaml(app_env))
