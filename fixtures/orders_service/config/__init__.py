"""Configuration resolution.

Each setting is resolved from, in order of precedence: the environment,
then the settings file, then the defaults.
"""
import os

from config.defaults import DEFAULTS
from config.file import load_settings_file


def get(name: str) -> str:
    if name in os.environ:
        return os.environ[name]
    from_file = load_settings_file()
    if name in from_file:
        return from_file[name]
    return DEFAULTS[name]
