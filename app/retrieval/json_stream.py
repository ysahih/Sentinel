import json
import re


class JsonStringFieldStream:
    """Incrementally decodes one top-level string field from a JSON object being streamed."""

    def __init__(self, field: str) -> None:
        self._start = re.compile(rf'"{re.escape(field)}"\s*:\s*"')
        self._buffer = ""
        self._cursor: int | None = None
        self.done = False

    def feed(self, piece: str) -> str:
        self._buffer += piece
        if self.done:
            return ""
        if self._cursor is None:
            match = self._start.search(self._buffer)
            if match is None:
                return ""
            self._cursor = match.end()
        out: list[str] = []
        i = self._cursor
        while i < len(self._buffer):
            char = self._buffer[i]
            if char == '"':
                self.done = True
                i += 1
                break
            if char == "\\":
                if i + 1 >= len(self._buffer):
                    break
                if self._buffer[i + 1] == "u":
                    if i + 6 > len(self._buffer):
                        break
                    escape = self._buffer[i : i + 6]
                    i += 6
                else:
                    escape = self._buffer[i : i + 2]
                    i += 2
                out.append(json.loads(f'"{escape}"'))
                continue
            out.append(char)
            i += 1
        self._cursor = i
        return "".join(out)
