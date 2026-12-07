"""Value-only messages can cross worker boundaries without fixing the UI language."""
from functools import lru_cache
from importlib.resources import files
import json
from string import Formatter

_LOCALES_PROVIDER = None
_BUILTIN_PROVIDER = None


def register_catalog_provider(locales_fn, builtin_fn):
    """Allow a host application (such as VoxPlane) to supply full translation catalogs."""
    global _LOCALES_PROVIDER, _BUILTIN_PROVIDER
    _LOCALES_PROVIDER = locales_fn
    _BUILTIN_PROVIDER = builtin_fn
    bundled_locales.cache_clear()
    builtin.cache_clear()


@lru_cache(maxsize=1)
def bundled_locales():
    if _LOCALES_PROVIDER is not None:
        return tuple(_LOCALES_PROVIDER())
    return ('zh-CN', 'en-US')


def _load_default_builtin(locale='zh-CN'):
    filename = 'messages_en_us.json' if locale == 'en-US' else 'messages_zh_cn.json'
    resource = files('radforge_core').joinpath('data', filename)
    if not resource.is_file():
        return {'messages': {}}
    return json.loads(resource.read_text(encoding='utf-8'))


@lru_cache(maxsize=16)
def builtin(locale='zh-CN'):
    if _BUILTIN_PROVIDER is not None:
        return _BUILTIN_PROVIDER(locale)
    return _load_default_builtin(locale)


def parameters(text):
    result = set()
    for _, field, spec, conversion in Formatter().parse(text):
        if field is not None:
            if not field.isidentifier() and not field.isdecimal() and field != '':
                raise ValueError('Invalid message parameter')
            if '{' in spec or conversion:
                raise ValueError('Invalid message format')
            result.add((field, spec))
    return result


class Message(str):
    """Canonical Chinese value for existing domain logic, plus a durable message ID.

    Display boundaries explicitly localize this value. JSON/domain comparisons
    therefore never change when users switch languages or edit a translation.
    """

    def __new__(cls, key, *args, **values):
        messages_map = builtin().get('messages', {})
        source = messages_map.get(key, key)
        try:
            canonical = source.format(*args, **values) if args or values else source
        except (KeyError, IndexError, ValueError):
            canonical = source
        obj = super().__new__(cls, canonical)
        obj.key, obj.args, obj.values = key, args, values
        return obj

    def format(self, *args, **kwargs):
        return Message(self.key, *args, **kwargs)

    def __add__(self, other):
        return JoinedMessage((self, other))

    def __radd__(self, other):
        return JoinedMessage((other, self))

    def join(self, items):
        parts = []
        for index, item in enumerate(items):
            if index:
                parts.append(self)
            parts.append(item)
        return JoinedMessage(parts)

    def __reduce__(self):
        return (_restore, (self.key, self.args, self.values))


def _restore(key, args, values):
    return Message(key, *args, **values)


class JoinedMessage(str):
    def __new__(cls, parts):
        obj = super().__new__(cls, ''.join(str(p) for p in parts))
        obj.parts = tuple(parts)
        return obj

    def __add__(self, other):
        return JoinedMessage((self, other))

    def __radd__(self, other):
        return JoinedMessage((other, self))

    def __reduce__(self):
        return (JoinedMessage, (self.parts,))


message = Message
_active = None


def snapshot():
    return dict(_active.messages if _active is not None else builtin().get('messages', {}))


def localize(value, translations=None):
    if translations is None:
        translations = _active.messages if _active is not None else builtin().get('messages', {})
    if isinstance(value, BaseException):
        value = error_message(value)
    if isinstance(value, Message):
        fallback = builtin('en-US').get('messages', {}).get(value.key, str(value))
        template = translations.get(value.key, fallback)
        if value.args or value.values:
            try:
                return template.format(
                    *(localize(v, translations) for v in value.args),
                    **{k: localize(v, translations) for k, v in value.values.items()},
                )
            except (KeyError, IndexError, ValueError):
                return str(value)
        return template
    if isinstance(value, JoinedMessage):
        return ''.join(str(localize(v, translations)) for v in value.parts)
    if isinstance(value, dict):
        return {k: localize(v, translations) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [localize(v, translations) for v in value]
    return value


def error_message(error):
    if not isinstance(error, BaseException):
        return error
    if isinstance(error, MemoryError):
        return Message('errors.outOfMemory')
    value = error.args[0] if len(error.args) == 1 and isinstance(error.args[0], (Message, JoinedMessage)) else str(error)
    return value or Message('errors.operationFailed')
