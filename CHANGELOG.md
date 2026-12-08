# Changelog

## 0.1.0

- Discover Nouveau PCI GPUs and their PCI-addressed or DRM-indexed debugfs interfaces.
- List advertised P-States and show the active state, AC and DC selections, reported clocks and hwmon temperatures.
- Provide validated manual state requests, a read-only dry run and explicit GPU selection for multi-GPU systems.
- Verify the identity of numbered DRM directories, reject symbolic links in debugfs paths and pin the descriptor used for validation and writing.
- Add standard-library fixture tests and record the reference machine’s manual enumeration, status and dry-run results.
