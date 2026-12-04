"""Render one owned Recipes service menu, from committed library state only."""
import configparser
import fcntl
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from kim_recipe_core import LIBRARY_SCHEMA, RecipeError, load_library
from kim_desktop_exec import exec_argument as desktop_exec_argument


def value(text):
    # KConfig string values, not string lists; semicolon and equals are literal.
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise RecipeError('Control character in menu value')
    return text.replace('\\', '\\\\').replace(' ', '\\s')


def exec_argument(text):
    try:
        return desktop_exec_argument(text)
    except ValueError as exc:
        raise RecipeError(str(exc)) from exc


def render(library, entrypoint):
    from kim_recipe_core import validate_library

    library = validate_library({
        'schema': LIBRARY_SCHEMA,
        'recipes': library.recipes,
        'folders': library.folders,
    })

    recipes = sorted(
        (
            recipe for recipe in library.recipes
            if recipe['dolphin_shortcut']
        ),
        key=lambda recipe: (
            recipe['name'].casefold(),
            recipe['id'],
        ),
    )

    from collections import Counter

    names = Counter(
        recipe['name'].casefold()
        for recipe in recipes
    )

    shortcuts = [
        (
            f'{index + 1:03d}Recipe-{recipe["id"]}',
            recipe,
        )
        for index, recipe in enumerate(recipes)
    ]

    if len(shortcuts) > 989:
        raise RecipeError(
            'Too many Dolphin Recipe shortcuts.'
        )

    actions = [
        identifier
        for identifier, _ in shortcuts
    ]

    if shortcuts:
        actions.append('_SEPARATOR_')

    actions.extend([
        '990RunRecipe',
        '999RecipeEditor',
    ])

    command = 'python3 ' + exec_argument(
        str(entrypoint)
    ) + ' '

    lines = [
        '[Desktop Entry]',
        'Type=Service',
        'Name=KIMng',
        'Icon=view-list-details',
        'X-KDE-ServiceTypes=KonqPopupMenu/Plugin',
        'X-KDE-Protocol=file',
        'X-KDE-Submenu=KIMng - Recipes',
        'X-KIMng-Managed=true',
        'MimeType=image/*;application/x-photoshop;application/pdf;',
        'Actions=' + ';'.join(actions) + ';',
        '',
    ]

    for identifier, recipe in shortcuts:
        label = recipe['name']

        if names[label.casefold()] > 1:
            label += ' [' + recipe['id'] + ']'

        lines += [
            '',
            '[Desktop Action ' + identifier + ']',
            'Name=' + value(label),
            'Icon=view-list-details',
            'Exec=' + command + '--run-id '
                + recipe['id'] + ' -- %F',
        ]

    if shortcuts:
        lines += [
            '',
            '[Desktop Action _SEPARATOR_]',
            'Name=Separator',
        ]

    lines += [
        '',
        '[Desktop Action 990RunRecipe]',
        'Name=Run a recipe…',
        'Icon=view-list-details',
        'Exec=' + command + '--choose -- %F',
        '',
        '[Desktop Action 999RecipeEditor]',
        'Name=Recipe editor…',
        'Icon=document-edit',
        'Exec=' + command + '--editor -- %F',
    ]

    result = '\n'.join(lines) + '\n'

    parser = configparser.ConfigParser(
        interpolation=None,
        strict=True,
    )

    parser.read_string(result)

    return result


def installed_paths():
    runtime = Path(__file__).absolute().parent.parent
    if runtime.name != 'kimng' or runtime.resolve() != runtime:
        raise RecipeError('No active installed KIMng runtime; run sync from an installed Recipe controller')
    return runtime.parent / 'kim_recipes.desktop', runtime / 'bin' / 'kim_recipe_core.py'


def sync_menu(*, refresh_cache=True):
    menu, entrypoint = installed_paths()
    # Lock the directory inode: no persistent lock file, no symlink-following lock.
    fd = os.open(menu.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RecipeError('Shortcut synchronization is pending: the menu directory is busy') from exc
        info = menu.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise RecipeError('Recipes menu is not a user-owned regular file')
        previous = menu.read_text(encoding='utf-8')
        if 'X-KIMng-Managed=true' not in previous.splitlines() or exec_argument(str(entrypoint)) not in previous:
            raise RecipeError('Recipes menu belongs to another installation')
        content = render(load_library(), entrypoint)
        if content == previous and stat.S_IMODE(info.st_mode) == 0o755: return False
        stage = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=menu.parent, prefix='.kim-recipes-', delete=False) as stream:
                stage = Path(stream.name)
                stream.write(content); stream.flush(); os.fsync(stream.fileno())
                os.fchmod(stream.fileno(), 0o755)
            current = menu.lstat()
            if (current.st_ino, current.st_dev, current.st_mtime_ns, current.st_ctime_ns) != (info.st_ino, info.st_dev, info.st_mtime_ns, info.st_ctime_ns):
                raise RecipeError('Recipes menu changed during synchronization; retry')
            os.replace(stage, menu)
        finally:
            if stage is not None: stage.unlink(missing_ok=True)
    finally:
        os.close(fd)
    cache = shutil.which('kbuildsycoca6')
    if refresh_cache and cache:
        # Detached cache refresh never holds up the editor.
        subprocess.Popen([cache, '--noincremental'], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True
