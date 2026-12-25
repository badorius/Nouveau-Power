"""The only module that requests write access or writes to debugfs."""

import errno
import logging
import os
from pathlib import Path

from .hardware import _is_nouveau, open_pstate
from .pstate import STATE, read_table


class StateNotAdvertised(ValueError):
    pass


class CallerGone(Exception):
    pass


def set_pstate(device: Path, debug_dri: Path, state: str, *, caller_present=None):
    if not STATE.fullmatch(state):
        raise ValueError("expected a two-digit hexadecimal pstate")
    state = state.lower()
    # Protect the authorized request against replacement of its sysfs device.
    identity = device.stat() if caller_present is not None else None
    if caller_present is not None:
        logging.info("event=write_open_attempt gpu=%s state=%s", device.name, state)
    with open_pstate(device, debug_dri, access=os.O_RDWR) as (fd, _):
        if state not in read_table(fd).states:
            raise StateNotAdvertised(f"pstate {state} is not advertised by this GPU")
        if caller_present is not None:
            if not caller_present():
                raise CallerGone
            if not os.path.samestat(identity, device.stat()) or not _is_nouveau(device):
                raise ValueError("the selected Nouveau device changed before writing")
        # Nouveau ignores the write offset and the debugfs file may not support seeking.
        payload = f"{state}\n".encode("ascii")
        if caller_present is not None:
            logging.info("event=hardware_write_attempt gpu=%s state=%s", device.name, state)
        written_bytes = os.write(fd, payload)
        if written_bytes != len(payload):
            raise OSError(errno.EIO, "short pstate write")
        if caller_present is not None:
            logging.info("event=hardware_write_result gpu=%s state=%s result=accepted bytes=%d",
                         device.name, state, written_bytes)

        if caller_present is not None:
            # Read a fresh debugfs stream and reject a replaced interface.
            try:
                written = os.fstat(fd)
                with open_pstate(device, debug_dri) as (read_fd, _):
                    if (os.path.samestat(written, os.fstat(read_fd))
                            and os.path.samestat(identity, device.stat())):
                        return read_table(read_fd)
            except (OSError, ValueError) as error:
                number = getattr(error, "errno", None)
                logging.warning("event=write_readback_failed gpu=%s state=%s exception=%s errno=%s",
                                device.name, state, type(error).__name__, errno.errorcode.get(number, number))
