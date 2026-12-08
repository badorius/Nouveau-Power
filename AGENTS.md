# Repository instructions

- Keep source code, comments and documentation in English.
- Use Python 3 and favor the standard library. Keep the implementation small and auditable.
- Run the fixture tests with `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
- Use temporary filesystem fixtures for automated tests. Keep development hardware checks read-only.
- Keep writes isolated in `src/nouveau_power/write.py`. Validate the advertised state and write through the same file descriptor. Preserve read-only access for list, status and dry-run.
- Obtain explicit approval before changing GPU frequencies, modifying the kernel, installing system-wide components, committing or pushing.
