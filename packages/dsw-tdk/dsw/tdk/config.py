from __future__ import annotations

import configparser
import dataclasses
import io
import os
import pathlib

import dotenv

from . import consts


def _rectify_api_url(api_url: str | None) -> str:
    if not api_url or not isinstance(api_url, str):
        return ''
    return api_url.rstrip('/')


def _rectify_api_key(api_key: str | None) -> str:
    if not api_key or not isinstance(api_key, str):
        return ''
    return api_key.strip()


def write_private(path: pathlib.Path, content: bytes):
    """Write a file that may have an API key, so that only the user can read it."""
    with open(path, mode='wb',
              opener=lambda name, flags: os.open(name, flags, mode=0o600)) as file:
        path.chmod(0o600)  # an existing file keeps its mode
        file.write(content)


@dataclasses.dataclass
class TDKWizardEnv:
    api_url: str
    api_key: str

    def rectify(self):
        self.api_url = _rectify_api_url(self.api_url)
        self.api_key = _rectify_api_key(self.api_key)


#: the only variables read from a .env file, which often comes with a template project
DOT_ENV_NAMES = frozenset({'DSW_API_URL', 'DSW_API_KEY', 'DSW_WORKSPACE'})
DOT_ENV_PREFIX = 'DOCUMENT_CONTEXT_'


class TDKConfig:
    LOCAL_CONFIG = '_local'
    HOME_CONFIG = pathlib.Path.home() / '.dsw-tdk' / 'config.cfg'

    def __init__(self):
        self.shared_envs: dict[str, TDKWizardEnv] = {}
        self.dot_env: dict[str, str] = {}
        self.insecure = False
        self.max_unpacked_files = consts.MAX_UNPACKED_FILES
        self.max_unpacked_size = consts.MAX_UNPACKED_SIZE
        self.local_env = TDKWizardEnv(
            api_url='',
            api_key='',
        )
        self.current_env_name = self.LOCAL_CONFIG
        self.default_env_name: str | None = None

    def load_dotenv(self, path: pathlib.Path):
        self.dot_env = {
            name: value for name, value in dotenv.dotenv_values(path, interpolate=False).items()
            if value and (name in DOT_ENV_NAMES or name.startswith(DOT_ENV_PREFIX))
        }
        self.local_env = TDKWizardEnv(
            api_url=self.dot_env.get('DSW_API_URL', ''),
            api_key=self.dot_env.get('DSW_API_KEY', ''),
        )
        self.local_env.rectify()
        if self.local_env.api_url:
            self.current_env_name = self.LOCAL_CONFIG

    def load_home_config(self):
        config_path = self.HOME_CONFIG
        if not config_path.exists():
            return

        config = configparser.ConfigParser()
        config.read(config_path)
        for section in config.sections():
            if section == 'default':
                self.default_env_name = config.get(section, 'env', fallback=None)
            elif section.startswith('env:'):
                env_name = section[4:]
                if env_name not in self.shared_envs:
                    self.shared_envs[env_name] = TDKWizardEnv(
                        api_url=config.get(section, 'api_url', fallback=''),
                        api_key=config.get(section, 'api_key', fallback=''),
                    )
                    self.shared_envs[env_name].rectify()
        if self.default_env_name is not None:
            self.current_env_name = self.default_env_name

    @property
    def env(self) -> TDKWizardEnv:
        if self.current_env_name == self.LOCAL_CONFIG:
            return self.local_env
        return self.shared_envs[self.current_env_name]

    @property
    def has_api_url(self) -> bool:
        return self.env.api_url != ''

    def set_api_url(self, api_url: str):
        self.env.api_url = _rectify_api_url(api_url)

    @property
    def has_api_key(self) -> bool:
        return self.env.api_key != ''

    def set_api_key(self, api_key: str):
        self.env.api_key = _rectify_api_key(api_key)

    def use_local_env(self):
        self.current_env_name = self.LOCAL_CONFIG

    def switch_current_env(self, env_name: str | None):
        if env_name not in self.shared_envs:
            raise ValueError(f'Environment "{env_name}" does not exist')
        self.current_env_name = env_name

    @property
    def is_default_env(self) -> bool:
        return self.current_env_name == self.default_env_name

    @property
    def env_names(self) -> list[str]:
        return sorted(env_name for env_name in self.shared_envs)

    def add_shared_env(self, name: str, api_url: str, api_key: str):
        if name == self.LOCAL_CONFIG:
            raise ValueError(f'Environment name "{self.LOCAL_CONFIG}" is reserved')
        if name in self.shared_envs:
            raise ValueError(f'Environment "{name}" already exists')
        self.shared_envs[name] = TDKWizardEnv(
            api_url=api_url,
            api_key=api_key,
        )

    def persist(self, force: bool):
        output = self.HOME_CONFIG
        if output.exists() and not force:
            raise FileExistsError(f'File {output.as_posix()} already exists (not forced)')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.parent.chmod(0o700)

        config = configparser.ConfigParser()
        config.add_section('default')
        if self.default_env_name:
            config.set('default', 'env', self.default_env_name)

        for env_name, env in self.shared_envs.items():
            section_name = f'env:{env_name}'
            config.add_section(section_name)
            config.set(section_name, 'api_url', env.api_url)
            config.set(section_name, 'api_key', env.api_key)

        content = io.StringIO()
        config.write(content)
        write_private(output, content.getvalue().encode(consts.DEFAULT_ENCODING))


CONFIG = TDKConfig()
