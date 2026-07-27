"""Fail-closed authority boundary for divergent legacy mechanics engines."""

from typing import NoReturn

LEGACY_ENGINE_MESSAGE = (
    "Legacy mechanics engines are unsupported; GameEngineAsync is the sole "
    "executable mechanics authority."
)


class UnsupportedLegacyEngineError(RuntimeError):
    """Raised before a divergent legacy engine can initialize or mutate state."""

    def __init__(self) -> None:
        super().__init__(LEGACY_ENGINE_MESSAGE)


class DisabledLegacyEngineMeta(type):
    """Block legacy engine construction before ``__new__`` or ``__init__``."""

    def __call__(cls, *args: object, **kwargs: object) -> NoReturn:
        raise UnsupportedLegacyEngineError()
