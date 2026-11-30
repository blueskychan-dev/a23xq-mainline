"""Registry of the distro recipes (see base.py for the interface)."""

from .arch import ArchLinuxARM
from .base import SHELL_NAMES, Distro, RootfsSource  # noqa: F401
from .generic import GenericTarball
from .stubs import Manjaro, NixOS, PostmarketOS, Void

DISTROS: dict[str, Distro] = {d.id: d for d in (
    ArchLinuxARM(), GenericTarball(), PostmarketOS(), NixOS(), Void(), Manjaro())}


def get(distro_id: str) -> Distro:
    try:
        return DISTROS[distro_id]
    except KeyError:
        raise SystemExit(f"unknown distro '{distro_id}', choose from: {', '.join(DISTROS)}")
