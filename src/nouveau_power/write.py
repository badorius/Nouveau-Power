"""The only module that requests write access or writes to debugfs."""

import os
from pathlib import Path

from .hardware import open_pstate
from .pstate import STATE, read_table


def set_pstate(device: Path, debug_dri: Path, state: str) -> None:
    if not STATE.fullmatch(state):
        raise ValueError("expected a two-digit hexadecimal pstate")
    state = state.lower()
    with open_pstate(device, debug_dri, access=os.O_RDWR) as (fd, _):
        if state not in read_table(fd).states:
            raise ValueError(f"pstate {state} is not advertised by this GPU")
        # Nouveau ignores the write offset and the debugfs file may not support seeking.
        payload = f"{state}\n".encode("ascii")
        if os.write(fd, payload) != len(payload):
            raise OSError("short pstate write")
