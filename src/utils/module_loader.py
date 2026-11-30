"""Load an optional feature module by name (a tool type, an orchestration mode).

Features are loaded on demand instead of imported at the top of a file, because the scaffolder
deletes the modules a payload doesn't use. A missing module only fails when it is asked for.
"""

from __future__ import annotations

import importlib
import re
from types import ModuleType

_SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")  # the name becomes part of a module path


def load_feature_module(
    module_template: str, name: str, what: str, error: type[ValueError] = ValueError
) -> ModuleType:
    """Import ``module_template.format(name)``, e.g. ``"src.root_agent.tools.{}_tools"``.

    Raises *error* if *name* is not a safe identifier or the module is not in this repository.
    A missing dependency *inside* the module is re-raised unchanged so it isn't mistaken for that.
    """
    if not _SAFE_NAME.fullmatch(str(name)):
        raise error(f"Unknown {what}: {name!r}.")
    module_name = module_template.format(name)
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
        raise error(
            f"Unknown {what}: {name!r} — not supported or not included in this repository."
        ) from exc
