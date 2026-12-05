from __future__ import annotations

from typing import Callable, Protocol


class ContractHook(Protocol):
    name: str

    def run(self) -> None: ...


_hooks: list[ContractHook] = []


def register_hook(hook: ContractHook) -> None:
    _hooks.append(hook)


def clear_hooks() -> None:
    _hooks.clear()


def run_contract_tests() -> None:
    for hook in _hooks:
        hook.run()


def register_callable(name: str, fn: Callable[[], None]) -> None:
    class _Hook:
        def __init__(self, label: str, impl: Callable[[], None]) -> None:
            self.name = label
            self._impl = impl

        def run(self) -> None:
            self._impl()

    register_hook(_Hook(name, fn))