from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("slicevm")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without installing
    __version__ = "0.0.0"
