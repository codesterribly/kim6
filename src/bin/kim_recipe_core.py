"""Declarative recipes, storage, planning and create-only batch publication."""

from kim_settings_file import execution_trace_origin
_kimng_gui_trace_started = execution_trace_origin()

from kim_psd_source import source_session, parse_header as psd_header, PSDError
from kim_process import source_token
import argparse
import contextlib
import copy
import json
import os
from pathlib import Path
import re
import stat
import string
import sys
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass, field


if __name__ == '__main__':
    sys.modules['kim_recipe_core'] = sys.modules[__name__]


RECIPE_SCHEMA = 4
LIBRARY_SCHEMA = 5
REMEMBERED_SCHEMA = 1
REMEMBERED_LIMIT = 256 * 1024


def _validate_persisted_recipe(recipe):
    """Validate one persisted authored Recipe definition (fixed or parameterized)."""
    from kim_recipe_params import validate_authored
    return validate_authored(recipe)


class RecipeError(ValueError):
    pass


class OutputFormatRequired(RecipeError):
    # A planner diagnosis, not a guess based on a filename or message text.
    repair = 'add_convert_format'


def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise RecipeError('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    try:
        return json.loads(text, object_pairs_hook=pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(RecipeError('Invalid number')))
    except (ValueError, TypeError) as exc:
        raise RecipeError(str(exc)) from exc


def keys(value, required, optional=()):
    if not isinstance(value, dict) or set(value) - set(required) - set(optional) or set(required) - set(value):
        raise RecipeError('Unexpected or missing fields: ' + str(required))


def text(value, limit=500):
    from kim_process import validate_workflow_text

    return validate_workflow_text(
        value, limit, error_type=RecipeError
    )


def component(value):
    from kim_process import validate_workflow_component

    return validate_workflow_component(
        value, error_type=RecipeError
    )


SUBFOLDER_DATE_TOKENS = ('year', 'capture_date')


def subfolder_parts(value, *, allow_date_tokens=False):
    """Validate a relative single- or multi-component subfolder path."""
    text(value, 500)
    if not value or value.startswith('/') or value.endswith('/') or '\\' in value:
        raise RecipeError('Expected a safe relative subfolder path')
    parts = value.split('/')
    if not 1 <= len(parts) <= 8:
        raise RecipeError('Subfolder path must have 1 to 8 directory levels')
    for part in parts:
        if not part or part in ('.', '..'):
            raise RecipeError('Expected a safe relative subfolder path')
        if allow_date_tokens and ('{year}' in part or '{capture_date}' in part):
            sample = part.replace('{year}', '2026').replace('{capture_date}', '2026-11-20')
            component(sample)
        else:
            component(part)
    return tuple(parts)


def pattern(value):
    text(value, 180)
    try:
        for _, name, spec, conversion in string.Formatter().parse(value):
            if name is not None and (name not in ('filename', 'stem', 'date', 'index') or spec or conversion):
                raise RecipeError('Naming allows only {filename}, {date}, {index}')
        component(format_output_pattern(value,'vacation','20000101_120000',1))
    except (ValueError, KeyError) as exc:
        raise RecipeError('Invalid output template') from exc


def format_output_pattern(value, filename, date='', index=1):
    # {stem} remains a storage-compatible alias. Both names mean the original
    # filename without its extension, including during pinned-source execution.
    return value.format(filename=filename,stem=filename,date=date,index=index)


def display_output_pattern(value):
    """Show the approved token without rewriting a saved legacy definition.

    Re-escape literal braces so a literal {{stem}} is never changed into a
    token or a different literal filename when the user edits the field.
    """
    try:
        parts=[]
        for literal,name,spec,conversion in string.Formatter().parse(value):
            parts.append(literal.replace('{','{{').replace('}','}}'))
            if name is not None:
                parts.append('{'+('filename' if name=='stem' else name)+
                             ('!'+conversion if conversion else '')+(':'+spec if spec else '')+'}')
        return ''.join(parts)
    except ValueError:
        return value


def handler(media):
    if isinstance(media, str) and media == 'image':
        from kim_recipe_image import ImageHandler
        return ImageHandler()
    raise RecipeError('Unsupported media handler: ' + str(media))


def enabled_steps(steps):
    return [step for step in steps if step.get('enabled', True)]


def validate(recipe):
    keys(recipe, ('schema', 'id', 'name', 'description', 'media', 'steps', 'destination'), ('folder', 'dolphin_shortcut'))
    if 'dolphin_shortcut' in recipe and type(recipe['dolphin_shortcut']) is not bool:
        raise RecipeError('Dolphin shortcut must be boolean')
    if type(recipe['schema']) is not int or recipe['schema'] != RECIPE_SCHEMA:
        raise RecipeError('Unsupported recipe schema')
    if not isinstance(recipe['id'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', recipe['id']):
        raise RecipeError('Invalid recipe id')
    if 'folder' in recipe and (not isinstance(recipe['folder'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', recipe['folder'])):
        raise RecipeError('Invalid recipe folder id')
    if not text(recipe['name'], 100).strip():
        raise RecipeError('Recipe name is empty')
    description = recipe['description']
    if (
        not isinstance(description, str)
        or len(description) > 5000
        or any(
            ord(character) < 32 and ord(character) not in (9, 10, 13)
            for character in description
        )
    ):
        raise RecipeError(
            'Recipe description must be text of at most 5000 characters'
        )
    destination = recipe['destination']
    keys(destination, ('mode',), ('folder', 'path', 'ask'))
    mode = destination['mode']
    if mode == 'beside':
        keys(destination, ('mode',))
    elif mode == 'subfolder':
        keys(destination, ('mode', 'folder'))
        subfolder_parts(destination['folder'], allow_date_tokens=True)
    elif mode == 'directory':
        keys(destination, ('mode', 'ask'), ('path',))
        if type(destination['ask']) is not bool:
            raise RecipeError('ask must be boolean')
        if 'path' in destination:
            text(destination['path'], 4096)
            if not Path(destination['path']).is_absolute():
                raise RecipeError('Destination path must be absolute')
        if not destination['ask'] and not destination.get('path'):
            raise RecipeError('Destination directory required')
    else:
        raise RecipeError('Unknown destination mode')
    steps = recipe['steps']
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise RecipeError('Expected 1–50 ordered steps')
    media_handler = handler(recipe['media'])
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get('op'), str):
            raise RecipeError('Invalid step')
        if type(step.get('enabled', True)) is not bool:
            raise RecipeError('Step enabled must be boolean')
        if step.get('op') == 'file.rename_output':
            keys(step, ('op', 'pattern'), ('enabled',))
            pattern(step['pattern'])
        elif step.get('op') in ('file.sync_date','file.preserve_date'):
            keys(step, ('op',), ('enabled',))
        else:
            media_handler.validate_step(step)
    media_handler.validate_order(enabled_steps(steps))
    return copy.deepcopy(recipe)



def read_portable_recipe(path):
    """Read a bounded, validated individual authored Recipe (schema 4)."""
    fd = os.open(
        path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    )
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RecipeError('Recipe import requires a regular file')
        payload = stream.read(131073)

    if len(payload) > 131072:
        raise RecipeError('Recipe file exceeds 128 KiB')

    try:
        decoded = payload.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise RecipeError('Recipe file is not UTF-8') from exc

    recipe = strict_json(decoded)
    if not isinstance(recipe, dict):
        raise RecipeError('Expected one Recipe JSON object')
    if 'folder' in recipe or 'dolphin_shortcut' in recipe:
        raise RecipeError(
            'Individual Recipe files cannot assign local library settings'
        )
    return _validate_persisted_recipe(recipe)


def write_portable_recipe(recipe, path):
    """Export one authored Recipe without overwriting an existing file."""
    portable = _validate_persisted_recipe(copy.deepcopy(recipe))
    portable.pop('folder', None)
    portable.pop('dolphin_shortcut', None)

    data = (
        json.dumps(portable, indent=2, ensure_ascii=False) + '\n'
    ).encode('utf-8')

    if len(data) > 131072:
        raise RecipeError('Recipe file exceeds 128 KiB')

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)

    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        # Only remove our newly created, incomplete output.
        try:
            os.unlink(path)
        except OSError:
            pass
        raise



BUNDLE_KIND = 'kimng-recipe-bundle'
BUNDLE_LIMIT = 2 * 1024 * 1024


def validate_recipe_bundle(data):
    keys(data, ('schema', 'kind', 'recipes', 'folders'))
    if type(data['schema']) is not int or data['schema'] != LIBRARY_SCHEMA:
        raise RecipeError('Unsupported Recipe bundle schema')
    if data['kind'] != BUNDLE_KIND:
        raise RecipeError('Not a KIMng Recipe bundle')

    library = validate_library({
        'schema': LIBRARY_SCHEMA,
        'recipes': data['recipes'],
        'folders': data['folders'],
    })
    if not library.recipes:
        raise RecipeError('Recipe bundle contains no Recipes')
    return library


def read_recipe_bundle(path):
    """Read and fully validate one bounded Recipe library bundle."""
    fd = os.open(
        path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    )
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RecipeError('Bundle must be a regular file')
        payload = stream.read(BUNDLE_LIMIT + 1)

    if len(payload) > BUNDLE_LIMIT:
        raise RecipeError('Recipe bundle exceeds 2 MiB')

    try:
        decoded = payload.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise RecipeError('Bundle must be UTF-8 JSON') from exc

    return validate_recipe_bundle(strict_json(decoded))


def write_recipe_bundle(library, path):
    """Export the saved user library without overwriting any file."""
    contents = {
        'schema': LIBRARY_SCHEMA,
        'kind': BUNDLE_KIND,
        'folders': copy.deepcopy(library.folders),
        'recipes': copy.deepcopy(library.recipes),
    }
    for recipe in contents['recipes']:
        recipe['dolphin_shortcut'] = False
    validate_recipe_bundle(contents)

    payload = (
        json.dumps(contents, ensure_ascii=False, indent=2) + '\n'
    ).encode('utf-8')

    if len(payload) > BUNDLE_LIMIT:
        raise RecipeError('Recipe bundle exceeds 2 MiB')

    fd = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
    )
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def merge_recipe_bundle(existing, imported, shipped=()):
    """Return a new validated library without changing existing data."""
    existing = validate_library({
        'schema': LIBRARY_SCHEMA,
        'recipes': existing.recipes,
        'folders': existing.folders,
    })
    imported = validate_library({
        'schema': LIBRARY_SCHEMA,
        'recipes': imported.recipes,
        'folders': imported.folders,
    })

    result = copy.deepcopy(existing)
    folder_map = {
        folder['id']: 'folder-' + uuid.uuid4().hex
        for folder in imported.folders
    }

    # Reconstruct imported hierarchy using new local identities.
    # Same-named sibling folders receive an imported suffix.
    for folder in imported.folders:
        parent_id = folder_map.get(folder['parent_id'])
        candidate = folder['name']
        number = 1

        while any(
            f['parent_id'] == parent_id
            and name_key(f['name']) == name_key(candidate)
            for f in result.folders
        ):
            suffix = (
                ' (imported)' if number == 1
                else f' (imported {number})'
            )
            candidate = folder['name'][:60-len(suffix)] + suffix
            number += 1

        result.folders.append({
            'id': folder_map[folder['id']],
            'name': candidate,
            'parent_id': parent_id,
        })


    occupied_names = {
        name_key(recipe['name'])
        for recipe in result.recipes + list(shipped)
    }
    imported_ids = []

    for recipe in imported.recipes:
        item = copy.deepcopy(recipe)
        original_name = item['name']
        candidate = original_name
        number = 1

        while name_key(candidate) in occupied_names:
            suffix = (
                ' (imported)' if number == 1
                else f' (imported {number})'
            )
            candidate = original_name[:100 - len(suffix)] + suffix
            number += 1

        item['name'] = candidate
        occupied_names.add(name_key(candidate))

        # Imported IDs must never collide with existing or built-in IDs.
        item['id'] = 'user-' + uuid.uuid4().hex
        imported_ids.append(item['id'])

        original_folder = item.get('folder')
        if original_folder is not None:
            item['folder'] = folder_map[original_folder]
        item['dolphin_shortcut'] = False

        result.recipes.append(_validate_persisted_recipe(item))

    result = validate_library({
        'schema': LIBRARY_SCHEMA,
        'recipes': result.recipes,
        'folders': result.folders,
    })
    return result, imported_ids


def config_path():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'kimng' / 'recipes.json'


def remembered_path():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'kimng' / 'recipe_remembered.json'


def _read_remembered_store(path=None):
    target = Path(path or remembered_path())
    if not os.path.lexists(target):
        return {}
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding='utf-8') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return {}
            payload = stream.read(REMEMBERED_LIMIT + 1)
    except OSError:
        return {}
    if len(payload) > REMEMBERED_LIMIT:
        return {}
    try:
        data = strict_json(payload)
    except RecipeError:
        return {}
    if (
        not isinstance(data, dict)
        or data.get('schema') != REMEMBERED_SCHEMA
        or not isinstance(data.get('recipes'), dict)
    ):
        return {}
    cleaned = {}
    for rid, mapping in data['recipes'].items():
        if isinstance(rid, str) and isinstance(mapping, dict):
            cleaned[rid] = {
                pid: copy.deepcopy(val)
                for pid, val in mapping.items()
                if isinstance(pid, str) and val is not None
            }
    return cleaned


def _write_remembered_store(store, path=None):
    target = Path(path or remembered_path())
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.parent.resolve() != target.parent.absolute() or (
        os.path.lexists(target)
        and (target.is_symlink() or not target.is_file() or target.stat().st_nlink != 1)
    ):
        raise RecipeError('Unsafe remembered-answers storage')
    data = {
        'schema': REMEMBERED_SCHEMA,
        'recipes': {
            rid: mapping for rid, mapping in store.items()
            if isinstance(rid, str) and isinstance(mapping, dict) and mapping
        },
    }
    encoded = (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    if len(encoded) > REMEMBERED_LIMIT:
        raise RecipeError('Remembered-answers storage exceeds size limit')
    with tempfile.NamedTemporaryFile(
        mode='wb', dir=target.parent, prefix='.recipe-remembered-', delete=False
    ) as stream:
        stage = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stage, target)
        finally:
            stage.unlink(missing_ok=True)


def load_remembered_values(recipe_id, path=None):
    """Load local remembered answers for one saved Recipe ID (never raises on missing)."""
    if not isinstance(recipe_id, str) or not recipe_id:
        return {}
    store = _read_remembered_store(path=path)
    return copy.deepcopy(store.get(recipe_id, {}))


def save_remembered_values(recipe_id, values, path=None):
    """Atomically save remembered answers for one saved Recipe ID with 0600 permissions."""
    if not isinstance(recipe_id, str) or not recipe_id:
        return
    store = _read_remembered_store(path=path)
    cleaned = {
        pid: copy.deepcopy(val)
        for pid, val in (values or {}).items()
        if isinstance(pid, str) and val is not None
    }
    if cleaned:
        store[recipe_id] = cleaned
    else:
        store.pop(recipe_id, None)
    _write_remembered_store(store, path=path)


def clear_remembered_values(recipe_id, param_ids=None, path=None):
    """Remove remembered answers for one Recipe ID (or specific parameter IDs)."""
    if not isinstance(recipe_id, str) or not recipe_id:
        return
    target = Path(path or remembered_path())
    if not os.path.lexists(target):
        return
    store = _read_remembered_store(path=target)
    if recipe_id not in store:
        return
    if param_ids is None:
        store.pop(recipe_id, None)
    else:
        entry = store[recipe_id]
        changed = False
        for pid in param_ids:
            if pid in entry:
                entry.pop(pid, None)
                changed = True
        if not changed:
            return
        if not entry:
            store.pop(recipe_id, None)
    _write_remembered_store(store, path=target)


def folder_name(value):
    component(value)
    if len(value) > 60 or value != value.strip() or any(unicodedata.category(c).startswith('C') for c in value):
        raise RecipeError('Folder names must be 1–60 characters, without controls or surrounding spaces')
    if name_key(value) in (
        'root', 'unfiled', 'built-in', 'built-ins', 'user'
    ):
        raise RecipeError('This folder name is reserved for a library presentation group')
    return value


def name_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).split()).casefold()


@dataclass
class RecipeLibrary:
    recipes: list = field(default_factory=list)
    folders: list = field(default_factory=list)

    def find_folder(self, folder_id):
        for folder in self.folders:
            if folder['id'] == folder_id:
                return folder
        raise RecipeError('Unknown Recipe folder')

    def check_folder_name(self, name, parent_id, exclude=None):
        name = folder_name(name)
        if parent_id is not None:
            self.find_folder(parent_id)
        if any(
            f['id'] != exclude
            and f['parent_id'] == parent_id
            and name_key(f['name']) == name_key(name)
            for f in self.folders
        ):
            raise RecipeError('A sibling folder already uses this name')
        return name

    def create_folder(self, name, parent_id=None):
        name = self.check_folder_name(name, parent_id)
        folder = {
            'id': 'folder-' + uuid.uuid4().hex,
            'name': name,
            'parent_id': parent_id,
        }
        self.folders.append(folder)
        return folder['id']

    def rename_folder(self, folder_id, name):
        folder = self.find_folder(folder_id)
        folder['name'] = self.check_folder_name(
            name, folder['parent_id'], exclude=folder_id
        )

    def descendants(self, folder_id):
        self.find_folder(folder_id)
        result = {folder_id}
        while True:
            children = {
                f['id'] for f in self.folders
                if f['parent_id'] in result
            }
            expanded = result | children
            if expanded == result:
                return result
            result = expanded

    def move_folder(self, folder_id, parent_id=None):
        folder = self.find_folder(folder_id)
        if parent_id in self.descendants(folder_id):
            raise RecipeError('A folder cannot contain itself')
        self.check_folder_name(
            folder['name'], parent_id, exclude=folder_id
        )
        folder['parent_id'] = parent_id

    def delete_folder(self, folder_id):
        removed = self.descendants(folder_id)
        self.folders = [
            f for f in self.folders if f['id'] not in removed
        ]
        for recipe in self.recipes:
            if recipe.get('folder') in removed:
                recipe.pop('folder', None)

    def move_recipe(self, recipe_id, folder_id=None):
        if folder_id is not None:
            self.find_folder(folder_id)
        for recipe in self.recipes:
            if recipe['id'] == recipe_id:
                if folder_id is None:
                    recipe.pop('folder', None)
                else:
                    recipe['folder'] = folder_id
                return
        raise RecipeError('Unknown user Recipe')


def validate_library(data):
    keys(data, ('schema', 'recipes', 'folders'))

    if type(data['schema']) is not int or data['schema'] != LIBRARY_SCHEMA:
        raise RecipeError('Unsupported Recipe library schema')

    if not isinstance(data['recipes'], list) or len(data['recipes']) > 500:
        raise RecipeError('Invalid Recipe collection')

    if not isinstance(data['folders'], list) or len(data['folders']) > 100:
        raise RecipeError('Invalid Recipe folders')

    folders = copy.deepcopy(data['folders'])

    for folder in folders:
        keys(folder, ('id', 'name', 'parent_id'))

        if not isinstance(folder['id'], str) or not re.fullmatch(
            r'[a-z0-9][a-z0-9-]{0,79}', folder['id']
        ):
            raise RecipeError('Invalid folder ID')

        if folder['parent_id'] is not None and not isinstance(
            folder['parent_id'], str
        ):
            raise RecipeError('Invalid folder parent ID')

        folder_name(folder['name'])

    by_id = {f['id']: f for f in folders}

    if len(by_id) != len(folders):
        raise RecipeError('Duplicate folder ID')

    siblings = {
        (f['parent_id'], name_key(f['name'])) for f in folders
    }

    if len(siblings) != len(folders):
        raise RecipeError('Duplicate sibling folder name')

    for folder in folders:
        seen = {folder['id']}
        parent_id = folder['parent_id']

        while parent_id is not None:
            if parent_id not in by_id:
                raise RecipeError('Folder references a missing parent')
            if parent_id in seen:
                raise RecipeError('Circular folder hierarchy')
            seen.add(parent_id)
            parent_id = by_id[parent_id]['parent_id']

    recipes = [_validate_persisted_recipe(item) for item in data['recipes']]

    if len({r['id'] for r in recipes}) != len(recipes):
        raise RecipeError('Duplicate Recipe ID')

    for recipe in recipes:
        if type(recipe.get('dolphin_shortcut')) is not bool:
            raise RecipeError('User Recipe requires explicit shortcut membership')

        if 'folder' in recipe and recipe['folder'] not in by_id:
            raise RecipeError('Recipe references a missing folder')

    return RecipeLibrary(recipes, folders)


def read_library(path, missing=False):
    if missing and not os.path.lexists(path):
        return RecipeLibrary()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding='utf-8') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RecipeError('Recipe storage must be a regular file')
        payload = stream.read(1024 * 1024 + 1)
    if len(payload) > 1024 * 1024:
        raise RecipeError('Recipe library exceeds size limit')
    return validate_library(strict_json(payload))


def read_recipes(path, missing=False):
    return read_library(path, missing).recipes


BUILTIN_CATEGORIES = (
    'Common',
    'Adventure',
    'Asset Management',
)


def builtin_catalog():
    path = Path(__file__).resolve().parent.parent / 'recipes' / 'builtins.json'
    data = strict_json(path.read_text(encoding='utf-8'))

    if not isinstance(data, list):
        raise RecipeError('Invalid built-in Recipe collection')

    entries = []
    seen = set()

    for item in data:
        if not isinstance(item, dict):
            raise RecipeError('Invalid built-in Recipe entry')

        definition = copy.deepcopy(item)
        category = definition.pop('category', None)

        if category not in BUILTIN_CATEGORIES:
            raise RecipeError('Invalid built-in Recipe category')

        recipe = _validate_persisted_recipe(definition)

        if 'folder' in recipe or 'dolphin_shortcut' in recipe:
            raise RecipeError('Built-in recipes must remain unfiled')

        if recipe['id'] in seen:
            raise RecipeError('Duplicate built-in Recipe id')

        seen.add(recipe['id'])
        entries.append((category, recipe))

    return entries


def builtins():
    return [recipe for _, recipe in builtin_catalog()]


WEB_EXPORT_SIZES = (2048, 1200, 640)
WEB_EXPORT_FORMATS = ('jpeg', 'png', 'webp', 'avif')


def resolve_web_export_preset(
    format_name, size, *, quality=None, color=None,
    affix=None, affix_position=None, destination=None,
    jpeg_progressive=False, jpeg_optimize=False,
):
    """Resolve a Dolphin preset using the shared Recipe settings."""
    from kim_recipe_image import literal_settings, inherited_quality
    from kim_settings_file import validated_affix, affix_position as normalize_position

    settings = literal_settings({
        'KIM_AFFIX_WEB': 'web',
        'KIM_NAME_AFFIX_POSITION': 'suffix',
        'KIM_WEB_COLOR_MODE': 'srgb',
        'KIM_WEB_QUALITY_JPEG': '95',
        'KIM_WEB_QUALITY_WEBP': '95',
        'KIM_WEB_QUALITY_AVIF': '95',
    })

    if format_name == 'jpg':
        format_name = 'jpeg'

    if quality is None:
        quality = (
            100 if format_name == 'png'
            else inherited_quality(format_name, settings=settings)
        )

    from kim_destination import initial_derivative_destination

    try:
        destination = initial_derivative_destination(destination)
    except (OSError, ValueError) as exc:
        raise RecipeError(str(exc)) from exc

    return web_export_recipe(
        format_name,
        size,
        quality=quality,
        color=color if color is not None
            else settings['KIM_WEB_COLOR_MODE'],
        affix=affix if affix is not None
            else validated_affix(settings['KIM_AFFIX_WEB'], 'web'),
        affix_position=affix_position if affix_position is not None
            else normalize_position(settings['KIM_NAME_AFFIX_POSITION']),
        destination=destination or None,
        jpeg_progressive=jpeg_progressive,
        jpeg_optimize=jpeg_optimize,
    )


def web_export_recipe(
    format_name,
    size,
    *,
    quality=None,
    color='srgb',
    affix='web',
    affix_position='suffix',
    destination=None,
    jpeg_progressive=False,
    jpeg_optimize=False,
):
    """Resolve a Web Export preset into one concrete Recipe."""
    from kim_recipe_params import resolve_recipe

    if format_name == 'jpg':
        format_name = 'jpeg'

    if format_name not in WEB_EXPORT_FORMATS:
        raise RecipeError('Choose JPEG, PNG, WebP or AVIF.')

    if type(size) is not int or size not in WEB_EXPORT_SIZES:
        raise RecipeError('Choose a supported Web Export size.')

    if color not in ('srgb', 'preserve'):
        raise RecipeError('Invalid Web Export color policy.')

    if quality is None:
        quality = 100 if format_name == 'png' else 95

    if type(quality) is not int or not 1 <= quality <= 100:
        raise RecipeError('Web Export quality must be between 1 and 100.')

    if type(jpeg_progressive) is not bool or type(jpeg_optimize) is not bool:
        raise RecipeError('Invalid JPEG encoding options.')

    if format_name != 'jpeg' and (
        jpeg_progressive or jpeg_optimize
    ):
        raise RecipeError('JPEG encoding options require JPEG output.')

    if not isinstance(affix, str) or not re.fullmatch(
        r'[A-Za-z0-9][A-Za-z0-9_-]{0,31}', affix
    ):
        raise RecipeError('Invalid Web Export filename affix.')

    if affix_position not in ('prefix', 'suffix'):
        raise RecipeError('Invalid filename affix position.')

    definition = next(
        item for item in builtins()
        if item['id'] == 'web-export'
    )

    concrete = resolve_recipe(definition)

    concrete['name'] = (
        'Web Export - '
        + {'jpeg': 'JPEG', 'png': 'PNG',
           'webp': 'WebP', 'avif': 'AVIF'}[format_name]
        + f' ({size} px)'
    )

    for step in concrete['steps']:
        op = step['op']

        if op == 'image.color':
            step['mode'] = color

        elif op == 'image.resize':
            step['max_width'] = size
            step['max_height'] = size
            step['upscale'] = False

        elif op == 'image.convert':
            step['format'] = format_name
            step['quality'] = quality

            if format_name == 'jpeg':
                step['jpeg_progressive'] = jpeg_progressive
                step['jpeg_optimize'] = jpeg_optimize

        elif op == 'file.rename_output':
            step['pattern'] = (
                affix + '_{filename}'
                if affix_position == 'prefix'
                else '{filename}_' + affix
            )

    if destination is not None:
        concrete['destination'] = {
            'mode': 'directory',
            'ask': False,
            'path': os.fspath(destination),
        }

    return validate(concrete)


def load_library():
    library = read_library(config_path(), missing=True)
    if {r['id'] for r in library.recipes} & {r['id'] for r in builtins()}:
        raise RecipeError('User recipe uses a reserved built-in id')
    return library


def load_users():
    return load_library().recipes


def lookup_recipe(recipe_id):
    if not isinstance(recipe_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', recipe_id):
        raise RecipeError('Invalid recipe id')
    for recipe in builtins() + load_users():
        if recipe['id'] == recipe_id:
            return copy.deepcopy(recipe)
    raise RecipeError('Unknown saved recipe id: ' + recipe_id)


def folder_label(folder):
    return folder['name']


def folder_path(folder_id, folders):
    by_id = {folder['id']: folder for folder in folders}
    names = []
    seen = set()

    while folder_id is not None:
        if folder_id in seen or folder_id not in by_id:
            raise RecipeError('Invalid folder hierarchy')
        seen.add(folder_id)
        folder = by_id[folder_id]
        names.append(folder['name'])
        folder_id = folder['parent_id']

    return ' / '.join(reversed(names))


def builtin_category(recipe):
    for category, definition in builtin_catalog():
        if definition['id'] == recipe['id']:
            return category
    raise RecipeError('Unknown built-in Recipe category')


def recipe_title(recipe, folders=()):
    if recipe.get('folder'):
        return 'User / ' + folder_path(
            recipe['folder'], folders
        ) + ' / ' + recipe['name']

    if 'dolphin_shortcut' not in recipe:
        return 'Built-ins / ' + builtin_category(
            recipe
        ) + ' / ' + recipe['name']

    return 'User / Unfiled / ' + recipe['name']


def library_groups(library, shipped=None):
    ordered = lambda recipes: sorted(
        recipes, key=lambda r: (r['name'].casefold(), r['id'])
    )

    catalog = builtin_catalog()
    categories = {
        recipe['id']: category
        for category, recipe in catalog
    }
    shipped = (
        [recipe for _, recipe in catalog]
        if shipped is None else shipped
    )
    groups = []

    for category in BUILTIN_CATEGORIES:
        groups.append((
            None,
            'Built-ins / ' + category,
            ordered([
                r for r in shipped
                if categories.get(r['id']) == category
            ]),
        ))

    groups.append((
        '',
        'User / Unfiled',
        ordered([
            r for r in library.recipes if 'folder' not in r
        ]),
    ))

    for folder in sorted(
        library.folders,
        key=lambda f: folder_path(
            f['id'], library.folders
        ).casefold(),
    ):
        groups.append((
            folder['id'],
            'User / ' + folder_path(folder['id'], library.folders),
            ordered([
                r for r in library.recipes
                if r.get('folder') == folder['id']
            ]),
        ))

    return groups


def save_library(library, path=None):
    path = Path(path or config_path())
    data = {'schema': LIBRARY_SCHEMA, 'recipes': library.recipes, 'folders': library.folders}
    validated = validate_library(data)
    if {r['id'] for r in validated.recipes} & {r['id'] for r in builtins()}:
        raise RecipeError('Duplicate or reserved recipe id')
    def shortcuts(items):
        return sorted((r['id'], r['name']) for r in items if r['dolphin_shortcut'])
    previous = read_library(path, missing=True)
    shortcuts_changed = shortcuts(previous.recipes) != shortcuts(validated.recipes)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.resolve() != path.parent.absolute() or (os.path.lexists(path) and (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1)):
        raise RecipeError('Unsafe recipe storage')
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.recipes-', delete=False) as stream:
        stage = Path(stream.name)
        try:
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)
    if path == config_path() and shortcuts_changed:
        try:
            from kim_recipe_menu import sync_menu
            sync_menu()
        except (OSError, RecipeError) as exc:
            return 'Recipe saved, but shortcuts could not be updated: ' + str(exc) + '\nRetry: python3 kim_recipe_core.py --sync-menu (from the active installation), or reinstall KIMng to a writable user prefix.'
    return None


def save_users(recipes, path=None):
    destination = Path(path or config_path())
    if os.path.lexists(destination) and (destination.is_symlink() or not destination.is_file() or destination.stat().st_nlink != 1):
        raise RecipeError('Unsafe recipe storage')
    folders = read_library(destination, missing=True).folders
    return save_library(RecipeLibrary(recipes, folders), destination)


@dataclass
class PreviewRow:
    source: str
    output: str = ''
    media: str = ''
    format: str = 'unknown'
    properties: dict = field(default_factory=dict)
    metadata: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    certainty: str = 'This exact output path is binding. A collision blocks publication; review again to change it.'
    warnings: list = field(default_factory=list)
    identity: tuple | None = None
    approved: 'ApprovedOutput | None' = None


@dataclass(frozen=True)
class ApprovedOutput:
    """Value snapshot of one reviewed source, destination and operation plan.

    JSON keeps nested recipe/state dictionaries immutable too. Each execution
    receives its own decoded state; it never consults the planner for a new name.
    """
    source: str
    identity: tuple
    output: str
    destination: tuple
    recipe_json: str
    state_json: str




def directory_identity(fd):
    from kim_destination import directory_identity as _directory_identity

    return _directory_identity(fd)


def directory_binding(directory, *, allow_aliases=False):
    """Bind every path component without following symlinks, including ancestors."""
    from kim_destination import directory_binding as _directory_binding

    return _directory_binding(
        directory, allow_aliases=allow_aliases, error_type=RecipeError
    )


def recipe_directory_binding(directory):
    return directory_binding(directory, allow_aliases=True)


def output_key(item):
    path = Path(item.output)
    dest = item.destination
    deepest = next((i for i in range(len(dest) - 1, -1, -1) if dest[i] is not None), 0)
    return (dest[deepest], tuple(path.parts[deepest + 1:]))


def block_output_collisions(rows):
    """Mark all duplicate destination entries, including aliased directory paths."""
    outputs = {}
    for row in rows:
        if row.approved is None: continue
        outputs.setdefault(output_key(row.approved), []).append(row)
    for duplicates in outputs.values():
        if len(duplicates) > 1:
            for row in duplicates:
                issue = 'Output collision: multiple selected sources target ' + row.output
                if issue not in row.problems: row.problems.append(issue)


def approve_rows(recipe, sources, rows, chosen=None):
    """Freeze precisely the rows shown by Review Changes, without re-planning."""
    recipe = validate(recipe)
    rows = list(rows)
    block_output_collisions(rows)
    if len(rows) != len(sources) or not rows:
        raise RecipeError('Review every selected source before applying')
    approved = []
    for source, row in zip(sources, rows):
        item = row.approved
        if row.problems:
            raise RecipeError('Publication blocked: ' + '; '.join(row.problems))
        item_state = json.loads(item.state_json) if item is not None else None
        directory = destination_for(recipe, Path(os.path.abspath(source)), chosen, state=item_state)
        if directory is None:
            raise RecipeError('Choose a destination directory before applying')
        if (item is None or item.source != os.path.abspath(source)
                or row.output != item.output or row.identity != item.identity
                or json.loads(item.recipe_json) != recipe):
            raise RecipeError('Review changed: source, output or operations no longer match the inspected plan')
        if directory != Path(item.output).parent:
            raise RecipeError('Review changed: destination no longer matches the inspected plan')
        approved.append(item)
    return tuple(approved)


@dataclass
class Plan:
    recipe: dict
    source: Path
    directory: Path | None
    name: str
    state: object
    row: PreviewRow


def resolve_existing_directory(directory):
    """Resolve an existing directory alias before protected binding."""
    try:
        resolved = Path(directory).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RecipeError(
            'Destination directory is unavailable: '
            + str(directory) + ': ' + str(exc)
        ) from exc

    if not resolved.is_dir():
        raise RecipeError(
            'Destination is not a directory: ' + str(directory)
        )

    return resolved


def destination_for(recipe, source, chosen=None, create=False, *, state=None):
    dest = recipe['destination']
    if dest['mode'] == 'beside':
        directory = source.parent
        resolve_existing_directory(directory)
    elif dest['mode'] == 'subfolder':
        parts = subfolder_parts(dest['folder'], allow_date_tokens=True)
        resolved_parts = []
        for part in parts:
            if '{year}' in part or '{capture_date}' in part:
                if state is None or not state.get('capture_year') or not state.get('capture_date_iso'):
                    detail = (state or {}).get('capture_problem') or 'no usable embedded capture date was found'
                    raise RecipeError(
                        'Capture date metadata is missing or invalid ('
                        + str(detail)
                        + '). Organize by Capture Date requires a reliable embedded capture date and never substitutes file modification time.'
                    )
                part = part.replace('{year}', state['capture_year']).replace('{capture_date}', state['capture_date_iso'])
            resolved_parts.append(component(part))
        if chosen:
            root = Path(chosen)
            if not root.is_absolute():
                raise RecipeError('Choose a destination directory')
        else:
            root = source.parent
        resolve_existing_directory(root)
        directory = root
        for part in resolved_parts:
            directory = directory / part
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise RecipeError('Subfolder destination is a symlink' if directory.is_symlink() else 'Unsafe destination directory')
            if create and not directory.exists():
                directory.mkdir(mode=0o700)
    else:
        if dest['ask'] and not chosen and not create:
            return None
        directory = Path(chosen or ('' if dest['ask'] else dest.get('path', '')))
        if not directory.is_absolute():
            raise RecipeError('Choose a destination directory')
        if directory != directory.parent:
            resolve_existing_directory(directory.parent)

    if directory.exists() and not directory.is_dir():
        raise RecipeError('Unsafe destination directory')
    if not directory.exists():
        if create:
            raise RecipeError('Destination directory does not exist')
        if dest['mode'] != 'subfolder' and not directory.parent.is_dir():
            raise RecipeError('Destination directory does not exist')
    check = directory
    while not check.exists() and check != check.parent:
        if check.is_symlink():
            raise RecipeError('Unsafe destination directory')
        check = check.parent
    if not check.is_dir():
        raise RecipeError('Unsafe destination directory')
    if not os.access(check, os.W_OK | os.X_OK):
        raise RecipeError('Destination is not writable')
    return directory.absolute()


def require_recipe_raster_source(recipe, source):
    """Require raster input when a Recipe changes image pixels."""
    if any(
        step["op"].startswith("image.") and step["op"] != "image.convert"
        for step in enabled_steps(recipe["steps"])
    ):
        from kim_selection import require_raster_action_source
        try:
            require_raster_action_source(source)
        except ValueError as exc:
            raise RecipeError(str(exc)) from exc


def plan(recipe, source, index=1, chosen=None, create=False):
    recipe = validate(recipe)
    source = Path(os.path.abspath(source))
    if source.is_symlink() or not source.is_file():
        raise RecipeError('Source must be a regular file, not a symlink')
    before = source.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise RecipeError('Source must be a regular file, not a symlink')
    require_recipe_raster_source(recipe, source)
    state = handler(recipe['media']).plan(source, recipe['steps'], index)
    after = source.lstat()
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns) != (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise RecipeError('Source changed during inspection; try again')
    directory = destination_for(recipe, source, chosen, create, state=state)
    binding = recipe_directory_binding(directory) if directory is not None else None
    from kim_process import stage as job_stage
    job_stage('Planning output filename')
    name = component(state['name']) + '.' + state['extension']
    proposed = str(directory / name) if directory is not None else '<choose directory at run>/' + name
    row = PreviewRow(str(source), proposed, recipe['media'], state['format'],
                     state['properties'], state['metadata'])
    row.identity = source_token(before)
    row.warnings.extend(state.get('warnings', []))
    row.properties['_proposed_output'] = proposed
    if directory is not None:
        if recipe_directory_binding(directory) != binding:
            raise RecipeError('Destination directory changed during inspection; review again')
        row.approved = ApprovedOutput(str(source), row.identity, proposed,
                                      binding, json.dumps(recipe), json.dumps(state))
        if os.path.lexists(directory / name):
            row.problems.append('Output collision: approved filename already exists: ' + proposed)
    return Plan(recipe, source, directory, name, state, row)


@contextlib.contextmanager
def recipe_inspections():
    from kim_image_ops import logo_inspections
    with logo_inspections(): yield



def rebind_review_row(recipe, previous, chosen=None):
    """Reallocate a reviewed Recipe output without re-inspecting pixels."""
    import copy

    recipe = validate(recipe)

    item = previous.approved

    if item is None:
        raise RecipeError(
            'No reusable processing state is available.'
        )

    original_recipe = json.loads(item.recipe_json)

    # Destination is the only permitted Recipe difference.
    original_recipe.pop('destination', None)
    current_recipe = copy.deepcopy(recipe)
    current_recipe.pop('destination', None)

    if original_recipe != current_recipe:
        raise RecipeError(
            'Recipe processing settings changed; inspect again.'
        )

    source = Path(item.source)

    before = source.lstat()

    if not stat.S_ISREG(before.st_mode):
        raise RecipeError(
            'Source is no longer a regular file.'
        )

    if source_token(before) != item.identity:
        raise RecipeError(
            'Source changed after inspection; inspect again.'
        )

    state = json.loads(item.state_json)

    directory = destination_for(
        recipe, source, chosen, False, state=state
    )

    if directory is None:
        raise RecipeError('Choose an output directory.')

    binding = recipe_directory_binding(directory)

    # Always allocate from the original naming pattern,
    # never from a previously collision-numbered filename.
    name = component(state['name']) + '.' + state['extension']
    proposed = str(directory / name)

    row = PreviewRow(
        str(source),
        proposed,
        recipe['media'],
        state['format'],
        copy.deepcopy(state['properties']),
        copy.deepcopy(state['metadata']),
    )

    row.identity = item.identity
    row.warnings = list(previous.warnings)
    row.properties['_proposed_output'] = proposed

    if source_token(source.lstat()) != item.identity:
        raise RecipeError(
            'Source changed during destination planning.'
        )

    if recipe_directory_binding(directory) != binding:
        raise RecipeError(
            'Destination directory changed during review.'
        )

    row.approved = ApprovedOutput(
        str(source),
        item.identity,
        proposed,
        binding,
        json.dumps(recipe),
        item.state_json,
    )

    if os.path.lexists(proposed):
        row.problems.append(
            'Output collision: approved filename already exists: '
            + proposed
        )

    return row


def reusable_review_identity(source, row):
    """Return identity only for a qualified, unchanged processing plan."""
    item = row.approved

    if item is None:
        return None

    source = os.path.abspath(source)

    if (
        row.source != source
        or item.source != source
        or row.identity != item.identity
        or row.properties.get('_cancelled')
    ):
        return None

    try:
        info = os.lstat(source)
    except OSError:
        return None

    if not stat.S_ISREG(info.st_mode):
        return None

    actual = source_token(info)

    return actual if actual == item.identity else None


def inspect_review_source(
    recipe, source, chosen=None, *,
    index=1, previous=None,
):
    """Inspect one source or safely rebind its existing processing plan.

    The caller owns the batch inspection scope, selection order,
    cancellation context and final output allocation.

    Returns a detached review row and whether processing state
    was reused. This function never publishes an output.
    """
    from kim_process import checkpoint

    checkpoint()

    if (
        previous is not None
        and reusable_review_identity(source, previous) is not None
    ):
        try:
            row = rebind_review_row(recipe, previous, chosen)
        except (OSError, ValueError):
            checkpoint()
        else:
            checkpoint()
            return row, True

    row = preview(
        recipe,
        [source],
        chosen,
        start_index=index,
        number_collisions=False,
    )[0]

    checkpoint()

    return row, False



def review_worker_count(files, enabled=True):
    if not enabled:
        return 1

    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:
        cpus = os.cpu_count() or 1

    return max(1, min(8, cpus // 2, len(files)))


def ordered_review_inspections(
    files, inspect, cancelled, *,
    workers=None,
    started=lambda *_: None,
    completed=lambda *_: None,
    omit_overlay_metadata=False,
    checked_inputs=None,
):
    """Bound outstanding inspections and preserve selection order."""
    import threading
    from kim_image_ops import logo_inspections
    from kim_process import inspection_context, ordered_inspections
    from kim_recipe_image import (
        checked_input_headers,
        standalone_overlay_metadata_policy,
    )

    files = list(files)

    if not files:
        return

    if workers is None:
        workers = review_worker_count(files)

    if workers <= 1:
        for index, source in enumerate(files):
            if cancelled():
                break

            started(index, source)
            result = inspect(index, source)
            completed(index, result)

            if cancelled():
                break

            yield index, result

        return

    local = threading.local()
    photoshop_lock = threading.Lock()
    finished_lock = threading.Lock()
    finished_results = {}

    def inspect_task(index, source):
        if not hasattr(local, 'headers'):
            local.headers = {}

        # Seed the private worker cache with this source's admission
        # observation. inspect() validates identity and detaches hits.
        key = os.path.abspath(source)
        if (
            checked_inputs is not None
            and key not in local.headers
            and key in checked_inputs
        ):
            local.headers[key] = checked_inputs[key]

        with (
            checked_input_headers(local.headers),
            standalone_overlay_metadata_policy(
                omit_overlay_metadata
            ),
            logo_inspections(),
        ):
            return inspect(index, source)

    def task(item):
        index, source = item

        if Path(source).suffix.lower() in ('.psd', '.psb'):
            while not cancelled():
                if photoshop_lock.acquire(timeout=.1):
                    try:
                        result = inspect_task(index, source)
                        break
                    finally:
                        photoshop_lock.release()
            else:
                # Let the normal protected inspection callback
                # handle cancellation without opening the source.
                result = inspect_task(index, source)
        else:
            result = inspect_task(index, source)

        with finished_lock:
            finished_results[index] = result

        return index, result

    try:
        with (
            inspection_context(cancelled=cancelled),
            ordered_inspections(
                task,
                enumerate(files),
                workers=workers,
                settle_started=True,
                span_name="inspection.worker",
            ) as outcomes,
        ):
            if not cancelled():
                started(0, files[0])

            for index, result in outcomes:
                if cancelled():
                    break

                with finished_lock:
                    finished_results.pop(index, None)

                completed(index, result)

                if cancelled():
                    break

                yield index, result

                if index + 1 < len(files) and not cancelled():
                    started(index + 1, files[index + 1])

    finally:
        with finished_lock:
            leftover = sorted(finished_results.items())
            finished_results.clear()

        for index, result in leftover:
            completed(index, result)


class ReviewOutputAllocator:
    """Allocate reviewed filenames in original selection order.

    Allocation state is private to one review batch. Previously
    reserved candidates are skipped via shared reservation runs,
    while filesystem-occupied candidates remain eligible if freed.
    Publication remains atomic, exact-path and no-replace.
    """

    def __init__(self):
        from kim_destination import DestinationReservations

        self.reserved = DestinationReservations()

    def allocate(self, row):
        item = row.approved

        if item is None:
            return row

        original = Path(item.output)
        dest = item.destination
        deepest = next(
            (i for i in range(len(dest) - 1, -1, -1) if dest[i] is not None),
            0,
        )
        dest_id = dest[deepest]
        rel_parts = tuple(original.parts[deepest + 1:])
        rel_prefix = rel_parts[:-1]
        original_key = (dest_id, rel_parts)
        stem = original.stem
        suffix = original.suffix

        def candidate_for(number):
            if number == 0:
                return original

            return original.with_name(
                f"{stem}_{number}{suffix}"
            )

        if rel_parts:
            key_for = lambda path: (dest_id, rel_prefix + (path.name,))
        else:
            key_for = lambda path: (dest_id, ())

        def candidate_item(path):
            return ApprovedOutput(
                item.source,
                item.identity,
                str(path),
                item.destination,
                item.recipe_json,
                item.state_json,
            )

        from kim_destination import (
            reserve_numbered_destination,
        )

        try:
            candidate, _ = reserve_numbered_destination(
                candidate_for,
                key_for,
                self.reserved,
                start=0,
                maximum=10000,
                family=original_key,
            )
        except ValueError as error:
            issue = str(error)

            if issue not in row.problems:
                row.problems.append(issue)

            return row

        proposed = candidate_item(candidate)

        if candidate != original:
            row.output = str(candidate)
            row.approved = proposed

            row.problems = [
                problem for problem in row.problems
                if not problem.startswith(
                    "Output collision: approved filename already exists:"
                )
            ]

            row.certainty = (
                "Existing filename collision resolved during review. "
                "The numbered filename is binding; a later collision "
                "requires another review."
            )

        return row


def number_review_outputs(rows):
    """Choose collision-free names before approval, never at publication."""
    allocator = ReviewOutputAllocator()

    for row in rows:
        allocator.allocate(row)

    return rows


@recipe_inspections()
def preview(recipe, sources, chosen=None, start_index=1,
            number_collisions=False):
    rows = []
    for index, source in enumerate(sources, start_index):
        with source_session():
            try:
                rows.append(plan(recipe, source, index, chosen).row)
            except (OSError, RecipeError, UnicodeError) as exc:
                row = PreviewRow(str(source), problems=[str(exc)])
                try:
                    from kim_process import cancelled
                    if not cancelled() and Path(source).is_file() and not Path(source).is_symlink():
                        row.properties = handler(recipe['media']).source_properties(Path(source))
                except (OSError, RecipeError, KeyError):
                    pass
                if getattr(exc,'repair',None): row.properties['_repair'] = exc.repair
                rows.append(row)
    if number_collisions:
        number_review_outputs(rows)
    block_output_collisions(rows)
    return rows


def publish(stage, directory_fd, name, *, revalidate=None):
    """Publish a completed Recipe output without replacing a target."""
    from kim_process import publish_completed_file

    component(name)

    return publish_completed_file(
        stage,
        directory_fd,
        name,
        error_type=RecipeError,
        revalidate=revalidate,
    )


def verify_directory_binding(directory, binding):
    try:
        if recipe_directory_binding(directory) == binding: return
    except OSError:
        pass
    raise RecipeError('Destination directory changed since review; review again')


def open_approved_directory(item, cache, stack):
    directory = Path(item.output).parent
    key = str(directory)
    created_map = cache.setdefault('_created', {})
    if key in cache:
        fd, binding, reviewed = cache[key]
        if reviewed != item.destination:
            raise RecipeError('Destination directory changed between reviewed sources')
    else:
        expected = item.destination
        deepest = next((i for i in range(len(expected) - 1, -1, -1) if expected[i] is not None), 0)
        parts = directory.parts
        # Build effective expected prefix, accepting directories created by THIS batch only.
        effective_expected = list(expected)
        cur_path = Path(parts[0])
        for i in range(1, len(parts)):
            cur_path = cur_path / parts[i]
            parent_identity = effective_expected[i - 1]
            created_key = (parent_identity, parts[i])

            if i > deepest and created_key in created_map:
                effective_expected[i] = created_map[created_key]
        verify_directory_binding(directory, tuple(effective_expected))

        # Walk from deepest existing/batch-created ancestor to target, creating missing levels safely.
        cur_fd = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            cur_path = Path(parts[0])
            for i in range(1, len(parts)):
                part = parts[i]
                cur_path = cur_path / part
                exp_id = effective_expected[i]
                parent_identity = directory_identity(cur_fd)

                if exp_id is None:
                    # Must not exist yet (any independent creation fails closed).
                    os.mkdir(part, mode=0o700, dir_fd=cur_fd)
                    os.fsync(cur_fd)
                flags = os.O_RDONLY | os.O_DIRECTORY

                if exp_id is None:
                    flags |= os.O_NOFOLLOW

                child = os.open(part, flags, dir_fd=cur_fd)
                os.close(cur_fd)
                cur_fd = child
                actual_id = directory_identity(cur_fd)
                if exp_id is not None and actual_id != exp_id:
                    raise RecipeError('Destination directory changed since review')
                if exp_id is None:
                    created_map[(parent_identity, part)] = actual_id
            fd = cur_fd
            cur_fd = None
        finally:
            if cur_fd is not None:
                os.close(cur_fd)

        stack.callback(os.close, fd)
        binding = recipe_directory_binding(directory)
        if binding[:deepest + 1] != expected[:deepest + 1] or directory_identity(fd) != binding[-1]:
            raise RecipeError('Destination directory changed since review')
        cache[key] = fd, binding, item.destination
    verify_directory_binding(directory, binding)
    return fd, binding



def _recipe_execution_budget(recipe, approved_plan, stop_on_error):
    """Admit only qualified independent still-image derivatives."""
    from kim_process import derivative_worker_budget

    try:
        requested = int(os.environ.get("KIMNG_BATCH_WORKERS", "4"))
    except ValueError:
        requested = 1

    requested = max(1, min(4, requested))

    sequential = {
        "requested_workers": requested,
        "workers": 1,
        "reason": "Recipe execution path remains sequential",
        "entries": len(approved_plan),
    }

    if (
        requested <= 1
        or stop_on_error
        or recipe["media"] != "image"
        or len(approved_plan) <= 1
    ):
        return sequential

    from kim_image_encoding import webp_payload_mode

    entries = []

    try:
        for item in approved_plan:
            state = json.loads(item.state_json)
            facts = state["properties"]

            # Restrict initial concurrency to the previously
            # qualified opaque JPEG-to-WebP Recipe pathway.
            if (
                not state.get("encode")
                or state.get("format") != "webp"
                or not state.get("strip_all")
                or state.get("lossless_plan")
                or state.get("overlays")
                or state.get("gps_reduce_args")
                or state.get("descriptive_sef_sha256")
                or state.get("sample_depth") != 8
                or facts.get("source_format") != "jpeg"
                or state.get("pixel_args") != [
                    "-auto-orient", "+repage"
                ]
                or webp_payload_mode(
                    state["webp_mode"], state["quality"]
                ) != "lossy"
                or any(
                    identity is None
                    for identity in item.destination
                )
            ):
                return sequential

            width = facts["width"]
            height = facts["height"]

            if (
                type(width) is not int
                or type(height) is not int
                or width <= 0
                or height <= 0
            ):
                return sequential

            entries.append({
                "identity": item.identity,
                "target": item.output,
                "preview_source": {
                    "width": width,
                    "height": height,
                    "output_width": width,
                    "output_height": height,
                    "frames": 1,
                    "animated": False,
                },
            })

    except (ValueError, KeyError, TypeError):
        return sequential

    return derivative_worker_budget(entries, requested)


@recipe_inspections()
def execute(recipe, sources, chosen=None, progress=None, start_index=1,
            approved_plan=None, started=None, stop_on_error=False):
    """Execute immutable reviewed outputs, or bind a direct/CLI batch once.

    GUI callers must supply their review snapshot. Direct callers retain their
    existing interface, with one complete preflight before any publication.
    """
    recipe = validate(recipe)
    sources = list(sources)
    from kim_process import open_inspection_fd, cancelled, checkpoint, stage as job_stage, ProcessError
    try:
        if approved_plan is None:
            if any(step['op'] == 'image.redact' for step in enabled_steps(recipe['steps'])):
                raise RecipeError('Redaction requires explicit Review Changes approval')
            approved_plan = approve_rows(recipe, sources,
                preview(recipe, sources, chosen, start_index), chosen)
        approved_plan = tuple(approved_plan)
        if len(approved_plan) != len(sources):
            raise RecipeError('Approved plan does not match the selected sources')
        outputs = set()
        for source, item in zip(sources, approved_plan):
            if (not isinstance(item, ApprovedOutput) or item.source != os.path.abspath(source)
                    or json.loads(item.recipe_json) != recipe):
                raise RecipeError('Approved plan changed; review the source and operations again')
            item_state = json.loads(item.state_json)
            directory = destination_for(recipe, Path(item.source), chosen, state=item_state)
            if directory is None or directory != Path(item.output).parent:
                raise RecipeError('Approved destination changed; review again')
            key = output_key(item)
            if key in outputs: raise RecipeError('Output collision in approved batch')
            outputs.add(key)
    except (OSError, RecipeError, PSDError, ProcessError) as exc:
        results = [{'source': str(source), 'ok': False, 'error': str(exc),
                    'cancelled': cancelled()} for source in sources]
        if progress:
            for index, result in enumerate(results, start_index):
                progress(result, index, len(sources))
        return results
    from threading import Lock
    from kim_process import (
        encoder_thread_context,
        ordered_inspections,
    )

    budget = _recipe_execution_budget(
        recipe, approved_plan, stop_on_error
    )

    workers = budget["workers"]

    try:
        encoder_threads = int(os.environ.get(
            "KIMNG_ENCODER_THREADS",
            "2" if workers > 1 else "0",
        ))
    except ValueError:
        encoder_threads = 0

    encoder_threads = (
        max(1, min(32, encoder_threads))
        if encoder_threads > 0 and workers > 1
        else None
    )

    results = []
    directories = {}
    directory_lock = Lock()
    publication_lock = Lock()
    callback_lock = Lock()

    with contextlib.ExitStack() as stack:
        def execute_one(task):
            index, (source, item) = task

            if started and not cancelled():
                with callback_lock:
                    started(str(source), index)

            result = None
            try:
                with source_session():
                    checkpoint()
                    job_stage('Checking approved source')
                    source_path = Path(item.source)
                    require_recipe_raster_source(recipe, source_path)
                    before_path = os.stat(source_path, follow_symlinks=False)
                    if not stat.S_ISREG(before_path.st_mode) or source_token(before_path) != item.identity:
                        raise RecipeError('Source changed since review; review again')
                    directory = Path(item.output).parent
                    with directory_lock:
                        checkpoint()
                        fd, binding = open_approved_directory(
                            item, directories, stack
                        )
                    pinned = Path(f'/proc/{os.getpid()}/fd/{fd}')
                    from kim_process import private_stage_workspace

                    with private_stage_workspace(pinned) as tmp:
                        original = Path(tmp) / 'input'
                        srcfd = open_inspection_fd(source_path)
                        with os.fdopen(srcfd, 'rb') as inp, original.open('xb') as out:
                            before = os.fstat(inp.fileno())
                            if not stat.S_ISREG(before.st_mode) or source_token(before) != item.identity:
                                raise RecipeError('Source changed before copying; review again')
                            try: psd_header(os.pread(inp.fileno(), 26, 0))
                            except PSDError as exc: raise RecipeError(str(exc)) from exc
                            while block := inp.read(1024*1024):
                                checkpoint(); out.write(block)
                            if source_token(os.fstat(inp.fileno())) != item.identity:
                                raise RecipeError('Source changed while copying; review again')
                        os.utime(original, ns=(before.st_atime_ns,before.st_mtime_ns))
                        media_handler = handler(recipe['media'])
                        state = json.loads(item.state_json)
                        # JSON arrays preserve all state values; overlay identities
                        # use tuples when compared with fresh filesystem identities.
                        for overlay in state.get('overlays', []):
                            if overlay.get('identity') is not None:
                                overlay['identity'] = tuple(overlay['identity'])
                        if state.get('_source_stem') is None:
                            state['_source_stem'] = source_path.stem
                        output = Path(tmp) / ('output.' + state['extension'])
                        media_handler.execute(original, output, enabled_steps(recipe['steps']), state)
                        if not output.is_file() or output.is_symlink() or output.stat().st_size == 0:
                            raise RecipeError('Missing or invalid staged output')
                        media_handler.verify(output, state)

                        def revalidate():
                            current_directory = destination_for(
                                recipe, source_path, chosen, state=state
                            )
                            if current_directory != directory:
                                raise RecipeError(
                                    'Approved destination changed during execution; review again'
                                )
                            current = source_path.lstat()
                            if (
                                not stat.S_ISREG(current.st_mode)
                                or current.st_nlink != 1
                                or source_token(current) != item.identity
                            ):
                                raise RecipeError('Source changed during execution; review again')
                            if state.get('overlays'):
                                from kim_image_ops import reference_identity

                                for overlay in state['overlays']:
                                    if overlay['identity'] is not None:
                                        logo = overlay['step']['logo']
                                        if reference_identity(logo) != overlay['identity']:
                                            raise RecipeError('Watermark image changed since planning: ' + logo)
                            verify_directory_binding(directory, binding)

                        with publication_lock:
                            job_stage('Writing / publishing output')
                            publish(output, fd, Path(item.output).name, revalidate=revalidate)
                            # Publication has succeeded. A later durability or cleanup
                            # failure is an advisory, never a false unpublished result.
                            result = {'source': str(source), 'output': item.output, 'ok': True,
                                      'warning': state.get('optional_metadata_warning', '')}
                            try: os.fsync(fd)
                            except OSError as exc:
                                result['warning'] = (result['warning'] + '\nOutput published; directory durability sync failed: ' + str(exc)).strip()
            except (OSError, RecipeError, PSDError, ProcessError) as exc:
                if result is not None and result.get('ok'):
                    result['warning'] = (result.get('warning', '') + '\nOutput published; stage cleanup failed: ' + str(exc)).strip()
                else:
                    result = {'source': str(source), 'error': str(exc), 'ok': False, 'cancelled': cancelled()}
            return index, result

        def task(item):
            with encoder_thread_context(encoder_threads):
                return execute_one(item)

        indexed_results = []

        with ordered_inspections(
            task,
            enumerate(
                zip(sources, approved_plan),
                start_index,
            ),
            workers=workers,
            settle_started=True,
            completion_order=workers > 1,
            span_name="execution.worker",
        ) as outcomes:
            for index, result in outcomes:
                indexed_results.append((index, result))

                if progress:
                    progress(result, index, len(sources))

                # Concurrent admission is disabled for
                # stop-on-error Recipes. Cancellation must
                # still settle all already-started outcomes.
                if stop_on_error and not result["ok"]:
                    break

        results = [
            result
            for _, result in sorted(
                indexed_results,
                key=lambda outcome: outcome[0],
            )
        ]

    return results






def launch_web_export(recipe, files):
    """Run a resolved Web Export Recipe through shared Review Changes."""
    import sys
    from PySide6.QtWidgets import (
        QApplication, QDialog,
    )
    from kim_destination import has_path_control_chars
    from kim_preview import qt_classes
    from kim_recipe_execution import RecipeWorker
    from kim_job import (
        BatchProgressController,
        create_job_progress_dialog,
    )

    app = QApplication.instance() or QApplication(sys.argv[:1])
    if _kimng_gui_trace_started is not None:
        from kim_trace_qt import install_gui_trace
        install_gui_trace(app, _kimng_gui_trace_started)

    files = [os.path.abspath(path) for path in files]

    if not files:
        return 0

    seen = set()

    for filename in files:
        if has_path_control_chars(filename):
            raise RecipeError('Select image filenames without line breaks.')

        info = os.lstat(filename)

        if not stat.S_ISREG(info.st_mode):
            raise RecipeError('Select regular image files, not symlinks.')

        identity = (info.st_dev, info.st_ino)

        if identity in seen:
            raise RecipeError('The selection contains repeated source files.')

        seen.add(identity)

    conversion = next(
        step for step in recipe['steps']
        if step['op'] == 'image.convert'
    )

    destination = recipe['destination'].get('path', '')

    spec = {
        'operation': 'webexport',
        'policy': 'create',
        'files': files,
        'seeds': files,
        'config': {
            'recipe': recipe,
            'format': conversion['format'],
            'directory': destination,
        },
    }

    dialog = qt_classes()[2](spec)

    if dialog.exec() != QDialog.Accepted:
        return 0

    plan = dialog.plan
    sources = plan['approved_recipe_sources']
    approved = plan['approved_recipe_outputs']

    progress = create_job_progress_dialog(
        'Exporting selected images…',
        'Cancel',
        0,
        len(sources),
    )

    progress.setWindowTitle('KIMng - Web Export - Progress')

    worker = RecipeWorker(
        plan['recipe'],
        sources,
        approved_plan=approved,
    )

    controller = BatchProgressController(
        progress,
        'Web Export',
        len(sources),
        normalize_result=lambda result: {
            'ok': bool(result.get('ok')),
            'cancelled': bool(result.get('cancelled')),
            'skipped': bool(result.get('skipped')),
        },
    )

    worker.item_started.connect(
        controller.started
    )

    worker.item_finished.connect(
        controller.item_finished
    )

    worker.stage_changed.connect(
        controller.stage_changed
    )

    controller.run(worker)

    from kim_job import (
        batch_result_dialog,
        build_batch_result,
        requires_actionable_result,
    )

    report = build_batch_result(
        'Web Export',
        plan['entries'],
        sources,
        worker.results,
        stopped=worker.cancelled,
        error=worker.error,
    )

    if requires_actionable_result(
        failed=report['failed'],
        diagnostics=report['groups']['diagnostic'],
    ):
        batch_result_dialog(report).exec()

    return int(bool(report['failed'] or worker.error))



def recipe_image_selection(files):
    """Preserve image selection order while excluding PDFs."""
    from kim_selection import partition_images
    try:
        retained, removed = partition_images(files)
    except (OSError, ValueError) as exc:
        raise RecipeError(str(exc)) from exc

    if not removed:
        return retained

    import sys

    message = (
        f'Excluded {removed} PDF document(s). '
        'Recipes require image inputs.'
    )

    print('KIMng: ' + message, file=sys.stderr)

    if not retained:
        raise RecipeError(
            'No image files remain after excluding PDF documents.'
        )

    return retained



def main():
    parser = argparse.ArgumentParser(description='KIMng create-only media recipes')
    parser.add_argument('--recipe', help='Recipe id or JSON file containing one recipe')
    parser.add_argument('--destination')
    parser.add_argument(
        '--web-export', choices=WEB_EXPORT_FORMATS
    )
    parser.add_argument('--web-size', type=int)
    parser.add_argument('--web-quality', type=int)
    parser.add_argument('--web-color', choices=('srgb', 'preserve'))
    parser.add_argument('--web-affix')
    parser.add_argument(
        '--web-affix-position', choices=('prefix', 'suffix')
    )
    parser.add_argument(
        '--web-jpeg-progressive', action='store_true'
    )
    parser.add_argument(
        '--web-jpeg-optimize', action='store_true'
    )
    parser.add_argument('--sync-menu', action='store_true', help='Rebuild installed Root shortcuts from the saved library')
    parser.add_argument(
        '--no-cache-refresh',
        action='store_true',
        help='Suppress the shortcut cache refresh during installation',
    )
    parser.add_argument('--editor', action='store_true')
    parser.add_argument('--run-id', help='Open read-only confirmation for a saved recipe id')
    parser.add_argument('--choose', action='store_true', help='Open Run a Recipe with no recipe selected')
    parser.add_argument('--preview', action='store_true')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('files', nargs='*')
    args = parser.parse_args()
    try:
        args.files = recipe_image_selection(args.files)

        if args.web_export:
            resolved = resolve_web_export_preset(
                args.web_export,
                args.web_size,
                quality=args.web_quality,
                color=args.web_color,
                affix=args.web_affix,
                affix_position=args.web_affix_position,
                destination=args.destination,
                jpeg_progressive=args.web_jpeg_progressive,
                jpeg_optimize=args.web_jpeg_optimize,
            )
            return launch_web_export(resolved, args.files)

        if args.sync_menu:
            from kim_recipe_menu import sync_menu
            sync_menu(refresh_cache=not args.no_cache_refresh); return 0
        if args.run_id or args.choose:
            from kim_recipe_run import launch_run
            return launch_run(args.run_id, args.files)
        recipes = builtins() + load_users()
        if args.list:
            print(json.dumps(recipes, indent=2)); return 0
        if args.editor or not args.recipe:
            from kim_recipe_dialog import launch
            return launch(args.files)
        recipe = next((r for r in recipes if r['id'] == args.recipe), None)
        if recipe is None:
            recipe = _validate_persisted_recipe(strict_json(Path(args.recipe).read_text()))
        from kim_recipe_params import is_parameterized, resolve_recipe
        if is_parameterized(recipe):
            raise RecipeError(
                'This Recipe asks for settings when running and cannot run noninteractively. '
                'Open it with --run-id or Run a Recipe.'
            )
        concrete = resolve_recipe(recipe, validated=True)
        if not args.files:
            raise RecipeError('Select at least one input')
        if args.preview:
            from dataclasses import asdict
            result = [asdict(row) for row in preview(concrete, args.files, args.destination)]
            for row in result: row.pop('approved', None)
            print(json.dumps(result, indent=2)); return int(any(r['problems'] for r in result))
        result = execute(concrete, args.files, args.destination)
        print(json.dumps(result, indent=2))
        return int(any(not r['ok'] for r in result))
    except (OSError, RecipeError, ImportError) as exc:
        print(str(exc), file=__import__('sys').stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
