from collections.abc import Iterable, Iterator
from pathlib import Path

from app.core.errors import NotFoundError
from app.packs.loader import Pack, PackLoadError, discover_pack_dirs, load_pack


class PackRegistry:
    def __init__(self, packs: Iterable[Pack]) -> None:
        self._packs: dict[str, Pack] = {}
        for pack in packs:
            if pack.name in self._packs:
                raise PackLoadError(
                    f"pack name {pack.name!r} is defined twice: "
                    f"{self._packs[pack.name].root} and {pack.root}"
                )
            self._packs[pack.name] = pack

    @classmethod
    def discover(
        cls, search_paths: Iterable[Path], reserved_tool_names: frozenset[str] = frozenset()
    ) -> "PackRegistry":
        return cls(load_pack(d, reserved_tool_names) for d in discover_pack_dirs(search_paths))

    def get(self, name: str) -> Pack:
        try:
            return self._packs[name]
        except KeyError:
            raise NotFoundError(f"unknown pack {name!r}") from None

    def names(self) -> list[str]:
        return sorted(self._packs)

    def __iter__(self) -> Iterator[Pack]:
        return iter(self._packs[name] for name in self.names())

    def __len__(self) -> int:
        return len(self._packs)
