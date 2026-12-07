"""Plugin entry: Hermes loads this folder as a package and calls register(ctx)."""
from __future__ import annotations

# Package-relative imports only. Hermes loads this folder as a namespaced package; the plugin
# never edits sys.path, so nothing in it can shadow a Hermes or stdlib module.
from .hermes_loop_brake import __version__, register  # noqa: F401
