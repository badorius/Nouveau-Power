"""Privileged Arch launcher installed at /usr/lib/nouveau-power/status-service.py."""

import os
import sys

if not (sys.flags.isolated and sys.flags.no_site) or os.geteuid() != 0:
    raise SystemExit("Nouveau status service requires isolated system execution")

# Arch's system site directory, without importing site or processing its .pth files.
sys.path.append(f"/usr/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")

from nouveau_power.privileged_service import main

raise SystemExit(main())
