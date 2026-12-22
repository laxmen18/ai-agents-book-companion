"""Reads settings.ini from the working directory, if present."""
import configparser
import pathlib


def load_settings_file(path: str = "settings.ini") -> dict[str, str]:
    p = pathlib.Path(path)
    if not p.exists():
        return {}
    cp = configparser.ConfigParser()
    cp.optionxform = str
    cp.read(p)
    return dict(cp["service"]) if "service" in cp else {}
