"""Observe tab removal immediately, including QObject deletion outside a workspace."""
from PySide6.QtCore import QObject


def watch_disposal(tab, callback):
    connections = [tab.destroyed.connect(callback)]
    if hasattr(tab, 'disposing'):
        connections.append(tab.disposing.connect(callback))
    return connections


def disconnect_disposal(connections):
    for connection in connections:
        QObject.disconnect(connection)
    connections.clear()
