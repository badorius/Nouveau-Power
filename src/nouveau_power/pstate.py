"""Parse the Nouveau debugfs pstate table."""

import re
from dataclasses import dataclass

STATE = re.compile(r"[0-9a-fA-F]{2}")
CLOCK = re.compile(r"([a-zA-Z][a-zA-Z0-9_]*)\s+([0-9]{1,10})(?:-([0-9]{1,10}))?\s+MHz\b")
MARKERS = re.compile(r"(?:\s+(?:AC|DC|\*))*\s*")
MAX_BYTES = 65536


@dataclass(frozen=True)
class Performance:
    states: dict[str, dict[str, tuple[int, int]]]
    active: str | None
    selected: dict[str, str]
    power: str
    actual: dict[str, int]


def parse(data: str) -> Performance:
    states = {}
    selected = {}
    active = None
    power = None
    actual = {}
    for line in data.splitlines():
        if not line.strip():
            continue
        heading, separator, body = line.strip().partition(":")
        if not separator:
            raise ValueError("unrecognized pstate row")
        clocks = {}
        while match := CLOCK.match(body.lstrip()):
            body = body.lstrip()[match.end():]
            name, minimum, maximum = match.groups()
            low, high = int(minimum), int(maximum or minimum)
            if name in clocks or low > high:
                raise ValueError("invalid pstate clock data")
            clocks[name] = (low, high)
        if not clocks or not MARKERS.fullmatch(body):
            raise ValueError("unrecognized pstate clock data")
        markers = body.split()
        if len(set(markers)) != len(markers):
            raise ValueError("duplicate pstate markers")
        # Uppercase AC and DC label the current row. State IDs are hexadecimal.
        if STATE.fullmatch(heading) and heading not in ("AC", "DC") and power is None:
            state = heading.lower()
            if state in states:
                raise ValueError("duplicate pstate identifier")
            states[state] = clocks
            if "*" in markers:
                if active is not None:
                    raise ValueError("multiple active pstates")
                active = state
            for source in ("AC", "DC"):
                if source in markers:
                    if source in selected:
                        raise ValueError("multiple selected pstates for the same power source")
                    selected[source] = state
        elif heading in ("AC", "DC", "--") and power is None:
            if "*" in markers or any(low != high for low, high in clocks.values()):
                raise ValueError("invalid current pstate row")
            power = heading
            actual = {name: low for name, (low, _) in clocks.items()}
            for source in markers:
                if source in selected:
                    raise ValueError("multiple selected pstates for the same power source")
                selected[source] = "auto"
        else:
            raise ValueError("unrecognized pstate row order or heading")
    if power is None:
        raise ValueError("missing current pstate row")
    return Performance(states, active, selected, power, actual)


def read_table(fd: int) -> Performance:
    with open(fd, "rb", closefd=False) as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("pstate table exceeds size limit")
    if not data.endswith(b"\n"):
        raise ValueError("pstate table is missing its final newline")
    if re.search(rb"[^ -~\t\n]", data):
        raise ValueError("pstate table contains unexpected bytes")
    return parse(data.decode("ascii"))
