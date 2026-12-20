"""Display resources for the selected Qt Quick scene graph."""
from PySide6.QtQuick import QQuickWindow

from voxplane.core.scalar_display import ScalarDisplayFrame


class SoftwareScalarFrame(ScalarDisplayFrame):
    """Only the original samples are needed for interpolation in software."""
    __slots__ = ()


def software_scene_graph() -> bool:
    # graphicsApi() can still report the platform RHI (Metal or D3D) when
    # Qt Quick uses software. Before initialization the backend may be empty.
    return QQuickWindow.sceneGraphBackend() == "software"
