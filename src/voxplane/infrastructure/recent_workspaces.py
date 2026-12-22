"""Small local history of successful workspace opens/saves, separate from documents."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path

from voxplane.core.workspace_state import atomic_write

logger = logging.getLogger(__name__)
LIMIT = 5


class RecentWorkspaces:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self._items = []
        self._missing = set()
        if self.path is None:
            return
        try:
            if self.path.stat().st_size > 65536:
                return
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('items'), list):
                return
            seen = set()
            for item in data['items'][:100]:
                if not isinstance(item, dict):
                    continue
                name, stamp = item.get('path'), item.get('lastUsed')
                if not isinstance(name, str) or not name or '\x00' in name or not Path(name).is_absolute():
                    continue
                if not isinstance(stamp, str):
                    continue
                try:
                    datetime.fromisoformat(stamp).astimezone()
                except (ValueError, OverflowError, OSError):
                    continue
                name = os.path.abspath(name)
                key = os.path.normcase(name)
                if key in seen:
                    continue
                seen.add(key)
                self._items.append({'path': name, 'lastUsed': stamp})
                if len(self._items) == LIMIT:
                    break
        except (OSError, ValueError):
            pass

    @property
    def paths(self):
        return tuple(item['path'] for item in self._items)

    def set_availability(self, path, available):
        """Apply a check on the owner thread. Never persist drive availability."""
        if path not in self.paths or available == (path not in self._missing):
            return False
        if available:
            self._missing.discard(path)
        else:
            self._missing.add(path)
        return True

    @property
    def items(self):
        # QML reads this property during startup and from privacy settings.
        # Even a single stat() on a disconnected drive can block the GUI.
        return [dict(item, name=Path(item['path']).stem,
                     date=datetime.fromisoformat(item['lastUsed']).astimezone().strftime('%Y-%m-%d'),
                     missing=item['path'] in self._missing) for item in self._items]

    def remember(self, path):
        path = os.path.abspath(path)
        self._items = [item for item in self._items if os.path.normcase(item['path']) != os.path.normcase(path)]
        self._items.insert(0, {'path': path, 'lastUsed': datetime.now(timezone.utc).isoformat()})
        del self._items[LIMIT:]
        self._missing.intersection_update(self.paths[1:])
        try:
            self._save(self._items)
        except (OSError, ValueError):
            # A failed history update does not invalidate a saved workspace.
            logger.warning('Could not save recent workspace history')

    def remove(self, path):
        remaining = [item for item in self._items if item['path'] != path]
        if len(remaining) == len(self._items):
            return False
        # A removal is a privacy action. Keep the visible entry until its
        # absence has been committed, so the user can retry a failed write.
        self._save(remaining)
        self._items = remaining
        self._missing.discard(path)
        return True

    def clear(self):
        self._save([])
        self._items = []
        self._missing.clear()

    def _save(self, items):
        if self.path is not None:
            atomic_write(self.path, json.dumps({'version': 1, 'items': items}, ensure_ascii=False).encode('utf-8'))
