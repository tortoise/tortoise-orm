from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import ModuleType
from typing import TYPE_CHECKING, Any

from tortoise.backends.base.config_generator import generate_config
from tortoise.exceptions import ConfigurationError

if TYPE_CHECKING:
    import sys
    from collections.abc import Iterable
    from pathlib import Path

    if sys.version_info >= (3, 11):
        from typing import Self
    else:
        from typing_extensions import Self


@dataclass(frozen=True)
class DBUrlConfig:
    url: str

    def __post_init__(self) -> None:
        if not isinstance(self.url, str) or not self.url:
            raise ConfigurationError("DBUrlConfig.url must be a non-empty string")

    def to_config(self) -> str:
        return self.url


@dataclass(frozen=True)
class ConnectionConfig:
    engine: str | None = None
    credentials: dict[str, Any] = field(default_factory=dict)
    db_url: str | None = None

    def __post_init__(self) -> None:
        if self.db_url is not None:
            if self.engine is not None or self.credentials:
                raise ConfigurationError(
                    "ConnectionConfig cannot set db_url together with engine/credentials"
                )
            if not isinstance(self.db_url, str) or not self.db_url:
                raise ConfigurationError("ConnectionConfig.db_url must be a non-empty string")
            return

        if self.engine is None or not isinstance(self.engine, str) or not self.engine:
            raise ConfigurationError("ConnectionConfig.engine must be a non-empty string")
        if not isinstance(self.credentials, dict):
            raise ConfigurationError("ConnectionConfig.credentials must be a dict")

    def to_config(self) -> str | dict[str, Any]:
        if self.db_url is not None:
            return self.db_url
        return {"engine": self.engine, "credentials": self.credentials}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise ConfigurationError("ConnectionConfig must be created from a mapping")
        credentials = data.get("credentials", {})
        if not isinstance(credentials, Mapping):
            raise ConfigurationError("ConnectionConfig.credentials must be a dict")
        return cls(
            engine=data.get("engine"),
            credentials=dict(credentials),
            db_url=data.get("db_url"),
        )


@dataclass(frozen=True)
class AppConfig:
    models: list[str | ModuleType]
    default_connection: str | None = None
    migrations: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.models, list) or not self.models:
            raise ConfigurationError(
                "AppConfig.models must be a non-empty list of strings or modules"
            )
        for model in self.models:
            if not isinstance(model, (str, ModuleType)) or not model:
                raise ConfigurationError(
                    "AppConfig.models must contain non-empty strings or modules"
                )
        if self.default_connection is not None and not isinstance(self.default_connection, str):
            raise ConfigurationError("AppConfig.default_connection must be a string or None")
        if self.migrations is not None and not isinstance(self.migrations, str):
            raise ConfigurationError("AppConfig.migrations must be a string or None")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"models": self.models}
        if self.default_connection is not None:
            data["default_connection"] = self.default_connection
        if self.migrations is not None:
            data["migrations"] = self.migrations
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise ConfigurationError("AppConfig must be created from a mapping")
        if "models" not in data:
            raise ConfigurationError('AppConfig requires "models"')
        if not isinstance(data["models"], list):
            raise ConfigurationError("AppConfig.models must be a list of strings or modules")
        return cls(
            models=list(data["models"]),
            default_connection=data.get("default_connection"),
            migrations=data.get("migrations"),
        )


@dataclass(frozen=True)
class TortoiseConfig:
    connections: dict[str, ConnectionConfig | DBUrlConfig]
    apps: dict[str, AppConfig]
    routers: list[str | type] | None = None
    use_tz: bool | None = None
    timezone: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.connections, dict) or not self.connections:
            raise ConfigurationError("TortoiseConfig.connections must be a non-empty dict")
        for name, conn in self.connections.items():
            if not isinstance(name, str) or not name:
                raise ConfigurationError("Connection names must be non-empty strings")
            if not isinstance(conn, (ConnectionConfig, DBUrlConfig)):
                raise ConfigurationError(
                    "Connection values must be ConnectionConfig or DBUrlConfig"
                )

        if not isinstance(self.apps, dict) or not self.apps:
            raise ConfigurationError("TortoiseConfig.apps must be a non-empty dict")
        for name, app in self.apps.items():
            if not isinstance(name, str) or not name:
                raise ConfigurationError("App names must be non-empty strings")
            if not isinstance(app, AppConfig):
                raise ConfigurationError("App values must be AppConfig")
            if app.default_connection and app.default_connection not in self.connections:
                raise ConfigurationError(
                    f'App "{name}" refers to unknown connection "{app.default_connection}"'
                )

        if self.routers is not None:
            if not isinstance(self.routers, list):
                raise ConfigurationError("TortoiseConfig.routers must be a list or None")
            for router in self.routers:
                if not isinstance(router, (str, type)):
                    raise ConfigurationError("Routers must be str or type")

        if self.use_tz is not None and not isinstance(self.use_tz, bool):
            raise ConfigurationError("TortoiseConfig.use_tz must be a bool or None")

        if self.timezone is not None and not isinstance(self.timezone, str):
            raise ConfigurationError("TortoiseConfig.timezone must be a string or None")

    def to_dict(self) -> dict[str, Any]:
        connections = {name: conn.to_config() for name, conn in self.connections.items()}
        apps = {name: app.to_dict() for name, app in self.apps.items()}
        config: dict[str, Any] = {
            "connections": connections,
            "apps": apps,
        }
        if self.routers is not None:
            config["routers"] = self.routers
        if self.use_tz is not None:
            config["use_tz"] = self.use_tz
        if self.timezone is not None:
            config["timezone"] = self.timezone
        return config

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise ConfigurationError("TortoiseConfig must be created from a mapping")

        if "connections" not in data:
            raise ConfigurationError('Config must define "connections" section')
        if "apps" not in data:
            raise ConfigurationError('Config must define "apps" section')

        raw_connections = data["connections"]
        if not isinstance(raw_connections, Mapping):
            raise ConfigurationError('Config "connections" must be a mapping')
        connections: dict[str, ConnectionConfig | DBUrlConfig] = {}
        for name, conn in raw_connections.items():
            if isinstance(conn, str):
                connections[name] = DBUrlConfig(conn)
            elif isinstance(conn, Mapping):
                connections[name] = ConnectionConfig.from_dict(conn)
            else:
                raise ConfigurationError("Connection values must be mapping or string")

        raw_apps = data["apps"]
        if not isinstance(raw_apps, Mapping):
            raise ConfigurationError('Config "apps" must be a mapping')
        apps: dict[str, AppConfig] = {}
        for name, app in raw_apps.items():
            if not isinstance(app, Mapping):
                raise ConfigurationError("App values must be mappings")
            apps[name] = AppConfig.from_dict(app)

        routers = data.get("routers")
        if routers is not None and not isinstance(routers, list):
            if isinstance(routers, str):
                raise ConfigurationError("TortoiseConfig.routers must be a list or None")
            routers = list(routers)

        return cls(
            connections=connections,
            apps=apps,
            routers=routers,
            use_tz=data.get("use_tz"),
            timezone=data.get("timezone"),
        )

    @classmethod
    def from_config_file(cls, config_file: Path | str) -> Self:
        """
        Load configuration from a YAML or JSON file.

        Args:
            config_file: Path to the configuration file. Supported extensions: .yml, .yaml, .json.

        Returns:
            Self: The constructed TortoiseConfig.

        Raises:
            ConfigurationError: If the file is missing, unsupported, or contents are invalid.
        """
        _, extension = os.path.splitext(config_file)
        if extension in (".yml", ".yaml"):
            import yaml  # pylint: disable=C0415

            with open(config_file) as f:
                config = yaml.safe_load(f)
        elif extension == ".json":
            with open(config_file) as f:
                config = json.load(f)
        else:
            raise ConfigurationError(
                f"Unknown config extension {extension}, only .yml and .json are supported"
            )
        return cls.from_dict(config)

    @classmethod
    def from_db_url_and_modules(
        cls, db_url: str, modules: dict[str, Iterable[str | ModuleType]]
    ) -> Self:
        """
        Create a TortoiseConfig instance using a database URL and app modules mapping.

        This factory method builds a configuration dictionary using the provided database URL and modules,
        and returns a TortoiseConfig instance based on that configuration.

        Args:
            db_url: Database connection URL as a string.
            modules:
                A mapping where keys are app names, and values are iterables of Python module names
                (as strings or Python module types) containing ORM models.

        Returns:
            Self: The constructed TortoiseConfig instance.

        Raises:
            ConfigurationError: If the generated config is invalid.
        """
        # A plain string is left as is, so that from_dict() rejects it
        app_modules: dict[str, Iterable[str | ModuleType]] = {
            label: paths if isinstance(paths, str) else list(paths)
            for label, paths in modules.items()
        }
        config_dict = generate_config(db_url, app_modules=app_modules)
        return cls.from_dict(config_dict)

    @classmethod
    def resolve_args(
        cls,
        config: dict[str, Any] | Self | None = None,
        config_file: Path | str | None = None,
        db_url: str | None = None,
        modules: dict[str, Iterable[str | ModuleType]] | None = None,
    ) -> Self:
        """
        Parse and resolve multiple configuration argument sources into a unified TortoiseConfig instance.

        Accepts (in order of priority):
            - `config` dict or TortoiseConfig instance,
            - `config_file` path,
            - or both `db_url` and `modules`.

        Args:
            config: A configuration dict or TortoiseConfig instance.
            config_file: Path to a config YAML or JSON file.
            db_url: Database URL for config generation.
            modules: App modules for config generation.

        Returns:
            TortoiseConfig instance with resolved configuration.

        Raises:
            ConfigurationError: If arguments are invalid or conflicting.
        """
        if config is not None:
            if config_file is not None:
                raise ConfigurationError("Cannot specify both 'config' and 'config_file'")
            return cls.from_dict(config) if isinstance(config, dict) else config
        elif config_file is not None:
            return cls.from_config_file(config_file)
        elif db_url is not None and modules is not None:
            return cls.from_db_url_and_modules(db_url, modules)
        raise ConfigurationError(
            "Must provide either 'config', 'config_file', or both 'db_url' and 'modules'"
        )
