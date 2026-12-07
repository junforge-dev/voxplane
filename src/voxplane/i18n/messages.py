"""Register VoxPlane's full UI localization catalog onto radforge_core.messages."""
import json
import sys

import radforge_core.messages as _core_messages


def _bundled_locales():
    directory = _core_messages.files('voxplane').joinpath('qml/assets/languages')
    locales = {entry.name[:-5] for entry in directory.iterdir() if entry.name.endswith('.json')}
    # Keep the original language and English first; additional JSON packs are data.
    return tuple(locale for locale in ('zh-CN', 'en-US') if locale in locales) + tuple(
        sorted(locales - {'zh-CN', 'en-US'}))


def _builtin(locale='zh-CN'):
    return json.loads(_core_messages.files('voxplane').joinpath('qml/assets/languages', locale + '.json').read_text(encoding='utf-8'))


_core_messages.register_catalog_provider(_bundled_locales, _builtin)
sys.modules[__name__] = _core_messages
