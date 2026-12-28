"""The gate's extras-blind Python (scripts/pr_gate.sh puts this folder first on
PYTHONPATH for pytest): every interpreter it starts, pytest and the processes
the tests run, sees the modules CI's runner lacks as missing —
``XLII_GATE_HIDE_MODULES`` (scripts/gate_extras.py). A module set to ``None``
in ``sys.modules`` is Python's own "not here": an import raises
ModuleNotFoundError and ``importlib.util.find_spec`` answers None, as in CI.
Then the next ``sitecustomize`` on the path runs, as it would have."""

import os
import sys

for _name in os.environ.get("XLII_GATE_HIDE_MODULES", "").split(","):
    if _name and _name not in sys.modules:
        sys.modules[_name] = None


def _chain() -> None:
    import importlib.util

    here = os.path.dirname(os.path.abspath(__file__))
    for entry in sys.path:
        if not entry or os.path.abspath(entry) == here:
            continue
        path = os.path.join(entry, "sitecustomize.py")
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("_next_sitecustomize", path)
            if spec and spec.loader:
                try:
                    spec.loader.exec_module(importlib.util.module_from_spec(spec))
                except Exception:  # noqa: BLE001 — a broken hook never stops the interpreter
                    pass
            return


_chain()
