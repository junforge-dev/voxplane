__version__ = "2.10.0"

# Ensure VoxPlane's full language catalogs are registered whenever any
# voxplane.* module (including core/model/pacs/ai shims) is imported.
from .i18n import messages as _messages  # noqa: E402,F401
