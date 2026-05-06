#!/usr/bin/env python3
"""Tiny local test runner for this project.

The box intentionally does not require pytest. This runner supports the small
subset our tests use: unittest.TestCase, top-level test_* functions,
monkeypatch.setattr, and tmp_path.
"""
from __future__ import annotations

import importlib.util
import inspect
import sys
import tempfile
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
sys.path.insert(0, str(ROOT))


class MonkeyPatch:
    def __init__(self) -> None:
        self._undos: list[tuple[object, str, object, bool]] = []

    def setattr(self, obj: object, name: str, value: object) -> None:
        had = hasattr(obj, name)
        old = getattr(obj, name, None)
        self._undos.append((obj, name, old, had))
        setattr(obj, name, value)

    def undo(self) -> None:
        for obj, name, old, had in reversed(self._undos):
            if had:
                setattr(obj, name, old)
            else:
                delattr(obj, name)


def load_module(path: Path):
    name = f"_msa_test_{path.stem}_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def call_function(fn) -> None:
    sig = inspect.signature(fn)
    kwargs = {}
    tmp_ctx = None
    mp = None
    try:
        for name in sig.parameters:
            if name == "tmp_path":
                tmp_ctx = tempfile.TemporaryDirectory()
                kwargs[name] = Path(tmp_ctx.name)
            elif name == "monkeypatch":
                mp = MonkeyPatch()
                kwargs[name] = mp
            else:
                raise TypeError(f"unsupported fixture {name} for {fn.__name__}")
        fn(**kwargs)
    finally:
        if mp:
            mp.undo()
        if tmp_ctx:
            tmp_ctx.cleanup()


def main() -> int:
    failures: list[str] = []
    ran = 0
    for path in sorted(TESTS.glob("test_*.py")):
        try:
            mod = load_module(path)
        except Exception:
            failures.append(f"IMPORT {path}\n{traceback.format_exc()}")
            continue

        suite = unittest.defaultTestLoader.loadTestsFromModule(mod)
        if suite.countTestCases():
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            ran += result.testsRun
            if result.failures or result.errors:
                failures.append(f"UNITTEST {path}: failures={len(result.failures)} errors={len(result.errors)}")

        for name, obj in sorted(vars(mod).items()):
            if name.startswith("test_") and inspect.isfunction(obj):
                try:
                    call_function(obj)
                    ran += 1
                    print(f"ok {path.name}::{name}")
                except Exception:
                    failures.append(f"FUNC {path.name}::{name}\n{traceback.format_exc()}")

    print(f"ran={ran} failures={len(failures)}")
    if failures:
        print("\n\n".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
