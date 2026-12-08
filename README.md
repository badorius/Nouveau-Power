# Nouveau Power

GPU power states. Simplified.

Nouveau Power is a desktop-independent Python CLI for inspecting and manually selecting GPU performance states through the Linux Nouveau driver's debugfs interface. Version 0.1.0 provides hardware discovery and the CLI. It has no third-party runtime dependencies.

## Run from the checkout

Use Python 3.10 or later on Linux.

```sh
PYTHONPATH=src python3 -m nouveau_power --help
PYTHONPATH=src python3 -m nouveau_power --version
PYTHONPATH=src python3 -m nouveau_power list
PYTHONPATH=src python3 -m nouveau_power status
```

For the `nouveau-power` console command, install the project into a virtual environment using `python -m pip install .` inside that environment. Building the package requires setuptools 77 or later.

## Commands

| Command | Behavior |
| --- | --- |
| `nouveau-power list` | List Nouveau PCI GPUs and their advertised P-States with clock ranges. |
| `nouveau-power status` | Show the active state, reported AC and DC selections, live clocks and available GPU temperatures. |
| `nouveau-power set STATE --dry-run` | Verify that the GPU advertises the two-digit hexadecimal state using read-only access. |
| `nouveau-power set STATE` | Explicitly request an advertised state through debugfs. |
| `nouveau-power --help` | Show command usage. |
| `nouveau-power --version` | Print the CLI version. |

Use `--gpu PCI_ADDRESS` to select a GPU by its full PCI address. `list` and `status` default to all Nouveau GPUs. `set` requires a GPU selector when more than one is present.

A GPU can appear in the results even when its debugfs interface is inaccessible to the caller. Temperature readings can still be available through hwmon. Reclocking can destabilize a GPU. The CLI provides explicit requests only, and the Nouveau driver manages and reports the resulting clocks.

Nouveau Power itself contains no proprietary components and requires no kernel or Mesa changes. See the [validation guide](docs/validation.md) for reference hardware results, permissions, exit codes and the live validation procedure.

## Tests

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The tests use temporary filesystem fixtures and require neither NVIDIA hardware nor administrator privileges.

Licensed under the [GNU General Public License version 3](LICENSE).
