#!/usr/bin/env bash
#
# Uninstall only verified KIMng-owned runtime files and Dolphin menus.
# Usage: ./uninstall.sh [--prefix SERVICEMENU_DIRECTORY] [--verbose] [--no_message] [--dry-run]
# Unknown files, unrelated menus, and symlinks are never deleted.
#
set -euo pipefail

SOURCE_DIR="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

PREFIX=''
quiet=false
verbose=false
dry_run=false
COLOR_BLUE=''
COLOR_GREEN=''
COLOR_RESET=''
COLOR_YELLOW=''

if [ -t 1 ] &&
   [ "${TERM:-dumb}" != dumb ] &&
   [ -z "${NO_COLOR+x}" ]; then
  COLOR_BLUE=$'\033[1;36m'
  COLOR_GREEN=$'\033[1;32m'
  COLOR_YELLOW=$'\033[1;33m'
  COLOR_RESET=$'\033[0m'
fi

show_data_art() {
  if [[ "$quiet" = false &&
        -t 1 &&
        ${TERM:-dumb} != dumb &&
        -z ${NO_COLOR+x} ]]; then
    cat "$SOURCE_DIR/tools/install-art-data-$1.ansi" \
      2>/dev/null || true
  fi

  return 0
}

stage() {
  if [ "$quiet" = false ]; then
    printf '\n%s%s%s\n' "$COLOR_BLUE" "$1" "$COLOR_RESET"
    printf '%s\n' '----------------------------------------------------------------'
  fi
}


show_help() {
  if [[ -t 1 && ${TERM:-dumb} != dumb &&
        -z ${NO_COLOR+x} ]]; then
    if [ -f "$SOURCE_DIR/tools/install-art-worf.ansi" ]; then
      cat "$SOURCE_DIR/tools/install-art-worf.ansi"
    fi
  fi

  printf '%sKIMng Uninstaller%s\n' "$COLOR_BLUE" "$COLOR_RESET"

  cat <<'KIMNG_UNINSTALL_HELP'

USAGE
  ./uninstall.sh [OPTIONS]

OPTIONS
  -h, --help
      Display this help message.

  -v, --verbose
      List individual managed files and service menus.

  --prefix DIRECTORY
      Remove KIMng from a custom Dolphin service menu directory.

  --dry-run
      Preview managed file removal without changing the installation
      or refreshing the KDE service cache.

  --no_message
      Suppress normal removal messages.
      Safety errors and warnings remain visible.

EXAMPLES
  ./uninstall.sh
      Remove KIMng from the default installation location.

  ./uninstall.sh --dry-run
      Preview removal without modifying anything.

  ./uninstall.sh --dry-run --verbose
      List individual files scheduled for removal.

  ./uninstall.sh --verbose
      Remove KIMng with detailed reporting.

  ./uninstall.sh --prefix /path/to/servicemenus
      Remove a custom installation.

DEFAULT INSTALLATION LOCATIONS
  Current user:
      ${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus

  System installation:
      First XDG_DATA_DIRS entry, normally
      /usr/local/share/kio/servicemenus

WHAT IS REMOVED
  Verified KIMng-owned runtime files and service menus.
  Explicitly retired managed files.
  Recognized generated Python bytecode.
  Installation records when the managed runtime is empty.

WHAT IS PRESERVED
  User settings, saved recipes, and other configuration.
  Images, documents, and other personal files.
  Unrelated service menus and unknown runtime content.
  System dependency packages.

REINSTALLATION
  Run ./install.sh to reinstall KIMng.
  Preserved settings and recipes remain available.

TERMINAL OUTPUT
  Set NO_COLOR=1 to disable colors and artwork.

EXIT STATUS
  0   Successful operation, including an absent installation
  1   Removal failed or unsafe installation detected
  2   Invalid command-line arguments

KIMNG_UNINSTALL_HELP
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --prefix)
      [ "$#" -ge 2 ] || {
        echo "uninstall.sh: --prefix needs a directory" >&2
        exit 2
      }
      PREFIX="$2"
      shift 2
      ;;
    -v|--verbose)
      verbose=true
      shift
      ;;
    --dry-run)
      dry_run=true
      shift
      ;;
    --no_message)
      quiet=true
      shift
      ;;
    -h|--help)
      show_help
      exit 0
      ;;
    *)
      echo "uninstall.sh: unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [ -z "$PREFIX" ]; then
  if [ "$(id -u)" -eq 0 ]; then
    data_root="${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    PREFIX="${data_root%%:*}/kio/servicemenus"
  else
    PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus"
  fi
fi

[[ "$PREFIX" != *$'\n'* && "$PREFIX" != *$'\r'* ]] || {
  echo "uninstall.sh: prefix contains a newline" >&2
  exit 2
}

[ ! -L "$PREFIX" ] || {
  echo "uninstall.sh: refusing symlinked prefix" >&2
  show_data_art blocked
  exit 1
}

if [ -e "$PREFIX" ] && [ ! -d "$PREFIX" ]; then
  echo "uninstall.sh: refusing non-directory prefix: $PREFIX" >&2
  show_data_art blocked
  exit 1
fi

if [ ! -d "$PREFIX" ]; then
  [ "$quiet" = true ] ||
    printf 'No KIMng installation at %s\n' "$PREFIX"

  if [ "$dry_run" = false ]; then
    show_data_art absent
  fi

  exit 0
fi

PREFIX="$(cd -P -- "$PREFIX" && pwd -P)"
RUNTIME="$PREFIX/kimng"

# shellcheck source=tools/install_inventory.sh
source "$SOURCE_DIR/tools/install_inventory.sh"

die() {
  echo "uninstall.sh: $*" >&2
  show_data_art blocked
  exit 1
}

check_dir() {
  [[ ! -L "$1" && ( ! -e "$1" || -d "$1" ) ]] ||
    die "refusing unsafe directory: $1"
}

check_file() {
  [[ ! -L "$1" && ( ! -e "$1" || -f "$1" ) ]] ||
    die "refusing unsafe file: $1"
}

dispatcher_is_kimng() {
  [ -f "$1" ] && [ ! -L "$1" ] &&
    grep -Fq '# KIMng runtime dispatcher' "$1"
}


if [ "$quiet" = false ]; then
  echo
  if [ "$dry_run" = true ]; then
    printf '%sKIMng UNINSTALLATION PLAN%s\n' "$COLOR_BLUE" "$COLOR_RESET"
  else
    printf '%sKIMng%s  |  Uninstaller\n' "$COLOR_BLUE" "$COLOR_RESET"
  fi

  echo 'Image workflow tools for KDE Plasma 6 and Dolphin'
  printf '%s\n' '----------------------------------------------------------------'
  printf '%-18s %s\n' 'Host:' "$(hostname -s 2>/dev/null || hostname)"
  printf '%-18s %s\n' 'Target:' "$PREFIX"
fi

stage '01  Checking installation ownership'

# Preflight every known menu before deleting anything.
# Never interpret an unrelated service menu as a KIMng installation.
for name in "${menu_names[@]}"; do
  path="$PREFIX/$name"
  check_file "$path"

  if [ -f "$path" ] && ! menu_is_kimng "$path"; then
    die "refusing unrelated service menu: $path"
  fi
done

# Validate obsolete managed menu paths before deletion.
for name in "${obsolete_menu_names[@]}"; do
  path="$PREFIX/$name"

  if [ -L "$path" ]; then
    die "refusing unsafe obsolete menu: $path"
  fi

  if [ -f "$path" ] &&
     grep -Fxq 'X-KIMng-Managed=true' "$path" &&
     ! menu_is_kimng "$path"; then
    die "refusing unverified obsolete managed menu: $path"
  fi
done

check_dir "$RUNTIME"
runtime_owned=false

if [ -d "$RUNTIME" ]; then
  marker="$RUNTIME/.kimng-owned"

  # A KIMng marker is required. Preserve any unrecognized runtime.
  check_file "$marker"

  if [ -f "$marker" ] &&
     [ "$(< "$marker")" = 'KIMng runtime' ]; then
    runtime_owned=true
  fi

  check_dir "$RUNTIME/bin"

  # Never delete a runtime with an unfamiliar dispatcher.
  if [ -e "$RUNTIME/bin/kim_all" ] ||
     [ -L "$RUNTIME/bin/kim_all" ]; then
    dispatcher_is_kimng "$RUNTIME/bin/kim_all" ||
      die "refusing unrecognized dispatcher: $RUNTIME/bin/kim_all"
  fi

  if [ "$runtime_owned" = true ]; then
    for directory in \
      "$RUNTIME/bin" \
      "$RUNTIME/gallery" \
      "$RUNTIME/recipes" \
      "$RUNTIME/docs" \
      "$RUNTIME/docs/images" \
      "$RUNTIME/docs/images/screenshots" \
      "$RUNTIME/docs/reference"; do
      check_dir "$directory"
    done

    for relative in "${runtime_files[@]}" "${retired_runtime_files[@]}"; do
      check_file "$RUNTIME/$relative"
    done

    check_file "$RUNTIME/.kimng-manifest"

    cache="$RUNTIME/bin/__pycache__"
    check_dir "$cache"

    if [ -d "$cache" ]; then
      for relative in "${runtime_files[@]}"; do
        case "$relative" in
          bin/*.py) ;;
          *) continue ;;
        esac

        module="${relative##*/}"
        module="${module%.py}"

        for compiled in "$cache/$module".cpython-*.pyc; do
          check_file "$compiled"
        done
      done
    fi
  elif [ -n "$(find "$RUNTIME" -mindepth 1 -print -quit)" ]; then
    die "refusing unrecognized runtime directory: $RUNTIME"
  fi
fi

stage '02  Planning managed removal'

planned_menus=()
planned_files=()
planned_bytecode=()

# Build one removal plan for both preview and execution.
# Only inventory entries with established ownership are eligible.

for name in "${menu_names[@]}" "${obsolete_menu_names[@]}"; do
  path="$PREFIX/$name"

  if [ -f "$path" ] && menu_is_kimng "$path"; then
    planned_menus+=("$path")
  fi
done

if [ "$runtime_owned" = true ]; then
  for relative in "${runtime_files[@]}" "${retired_runtime_files[@]}"; do
    path="$RUNTIME/$relative"

    if [ -f "$path" ]; then
      planned_files+=("$path")
    fi
  done

  cache="$RUNTIME/bin/__pycache__"

  if [ -d "$cache" ]; then
    for relative in "${runtime_files[@]}"; do
      case "$relative" in
        bin/*.py) ;;
        *) continue ;;
      esac

      module="${relative##*/}"
      module="${module%.py}"

      for compiled in "$cache/$module".cpython-*.pyc; do
        if [ -f "$compiled" ]; then
          planned_bytecode+=("$compiled")
        fi
      done
    done
  fi
fi

if [ "$quiet" = false ]; then
  printf '%-28s %8s\n' Category Planned
  printf '%s\n' '----------------------------------------------------------------'

  printf '%-28s %8d\n' \
    'Runtime files' "${#planned_files[@]}"

  printf '%-28s %8d\n' \
    'Service menus' "${#planned_menus[@]}"

  printf '%-28s %8d\n' \
    'Generated Python bytecode' "${#planned_bytecode[@]}"

  if [ "$runtime_owned" = true ]; then
    echo 'Installation records: Remove if runtime becomes empty'
  fi

  if [ "$dry_run" = true ] && [ "$verbose" = true ]; then
    echo
    echo 'PLANNED FILE REMOVALS'

    for path in \
      "${planned_menus[@]}" \
      "${planned_files[@]}" \
      "${planned_bytecode[@]}"; do
      printf '  Remove: %s\n' "$path"
    done
  fi
fi

if [ "$dry_run" = true ]; then
  if [ "$quiet" = false ]; then
    echo
    echo 'Preserved: User settings, saved recipes, unrelated files'
    echo 'KDE service cache: Not refreshed'
    echo
    printf '%s\n' '----------------------------------------------------------------'
    echo 'Dry run complete. No installation changes made.'
  fi

  exit 0
fi

removed_menus=0
removed_files=0
removed_bytecode=0
records_removed=0
unknown_preserved=false

stage '03  Removing managed files'

# Recheck each planned destination before removing it.
# Do not follow symbolic links.

for path in "${planned_menus[@]}"; do
  check_file "$path"

  if [ -f "$path" ]; then
    menu_is_kimng "$path" ||
      die "menu ownership changed: $path"

    rm -- "$path"

    removed_menus=$((removed_menus + 1))

    if [ "$verbose" = true ] && [ "$quiet" = false ]; then
      printf '  Removed menu: %s\n' "$path"
    fi
  fi
done

if [ "$runtime_owned" = true ]; then
  check_dir "$RUNTIME"
  check_dir "$RUNTIME/bin"
  check_dir "$RUNTIME/gallery"
  check_dir "$RUNTIME/recipes"
  check_dir "$RUNTIME/docs"
  check_dir "$RUNTIME/docs/images"
  check_dir "$RUNTIME/docs/images/screenshots"
  check_dir "$RUNTIME/docs/reference"

  check_file "$RUNTIME/.kimng-owned"

  [ -f "$RUNTIME/.kimng-owned" ] &&
    [ "$(< "$RUNTIME/.kimng-owned")" = 'KIMng runtime' ] ||
    die 'runtime ownership changed during removal'

  # Keep ownership records until managed cleanup completes.

  for path in "${planned_files[@]}"; do
    check_file "$path"

    if [ -f "$path" ]; then
      rm -- "$path"

      removed_files=$((removed_files + 1))

      if [ "$verbose" = true ] && [ "$quiet" = false ]; then
        printf '  Removed file: %s\n' "${path#"$RUNTIME/"}"
      fi
    fi
  done

  cache="$RUNTIME/bin/__pycache__"
  check_dir "$cache"

  for path in "${planned_bytecode[@]}"; do
    check_file "$path"

    if [ -f "$path" ]; then
      rm -- "$path"

      removed_bytecode=$((removed_bytecode + 1))

      if [ "$verbose" = true ] && [ "$quiet" = false ]; then
        printf '  Removed bytecode: %s\n' "${path#"$RUNTIME/"}"
      fi
    fi
  done

  rmdir -- "$cache" 2>/dev/null || true

  # Remove only KIMng-owned compiled gettext catalogs recorded in the manifest.
  if [ -f "$RUNTIME/.kimng-manifest" ]; then
    while IFS= read -r locale_rel; do
      [ -n "$locale_rel" ] || continue
      locale_path="$RUNTIME/$locale_rel"
      check_file "$locale_path"
      if [ -f "$locale_path" ]; then
        rm -- "$locale_path"
        removed_files=$((removed_files + 1))
        if [ "$verbose" = true ] && [ "$quiet" = false ]; then
          printf '  Removed locale: %s\n' "$locale_rel"
        fi
        rmdir -- \
          "$(dirname "$locale_path")" \
          "$(dirname "$(dirname "$locale_path")")" 2>/dev/null || true
      fi
    done < <(python3 -B - "$RUNTIME/.kimng-manifest" <<'KIMNG_OWNED_LOCALES'
import json
import re
import sys

pattern = re.compile(r"^locale/[A-Za-z0-9_@.-]+/LC_MESSAGES/kimng\.mo$")
try:
    with open(sys.argv[1], "r", encoding="utf-8") as stream:
        data = json.load(stream)
except (OSError, ValueError):
    raise SystemExit(0)
for name in sorted(data.get("files", ())):
    if pattern.fullmatch(name):
        print(name)
KIMNG_OWNED_LOCALES
)
    rmdir -- "$RUNTIME/locale" 2>/dev/null || true
  fi

  # Only remove directories that are actually empty.

  rmdir -- \
    "$RUNTIME/docs/images/screenshots" \
    "$RUNTIME/docs/images" \
    "$RUNTIME/docs/reference" \
    "$RUNTIME/docs" \
    "$RUNTIME/bin" \
    "$RUNTIME/gallery" \
    "$RUNTIME/recipes" 2>/dev/null || true

  # Retain the original interrupted-cleanup contract.
  # Unknown files keep the runtime ownership records.

  if [ -z "$(find "$RUNTIME" -mindepth 1 -maxdepth 1 \
    ! -name '.kimng-owned' ! -name '.kimng-manifest' \
    -print -quit)" ]; then

    for path in "$RUNTIME/.kimng-owned" "$RUNTIME/.kimng-manifest"; do
      check_file "$path"

      if [ -f "$path" ]; then
        rm -- "$path"
        records_removed=$((records_removed + 1))
      fi
    done

    rmdir -- "$RUNTIME" 2>/dev/null || true
  else
    unknown_preserved=true

    printf '%sWARN%s  Unknown runtime content preserved: %s\n' \
      "$COLOR_YELLOW" "$COLOR_RESET" "$RUNTIME" >&2
  fi
fi

stage '04  Refreshing Dolphin'

cache_status='Not needed'

if [ "$removed_menus" -gt 0 ]; then
  if command -v kbuildsycoca6 >/dev/null 2>&1; then
    if kbuildsycoca6 --noincremental >/dev/null 2>&1; then
      cache_status='Refreshed'
    else
      cache_status='Refresh failed'

      printf '%sWARN%s  KDE service cache refresh did not complete.\n' \
        "$COLOR_YELLOW" "$COLOR_RESET" >&2
    fi
  else
    cache_status='Unavailable'

    printf '%sWARN%s  KDE service cache refresh is unavailable.\n' \
      "$COLOR_YELLOW" "$COLOR_RESET" >&2
  fi
fi

if [ "$quiet" = false ]; then
  printf 'KDE service cache: %s\n' "$cache_status"

  echo
  printf '%s\n' '----------------------------------------------------------------'

  total_removed=$((removed_files + removed_menus +
                   removed_bytecode + records_removed))

  if [ "$unknown_preserved" = true ]; then
    printf '%sKIMng MANAGED CLEANUP COMPLETE%s\n' \
      "$COLOR_YELLOW" "$COLOR_RESET"
  elif [ "$total_removed" -eq 0 ]; then
    printf '%sKIMng ALREADY UNINSTALLED%s\n' \
      "$COLOR_GREEN" "$COLOR_RESET"
  else
    printf '%sKIMng UNINSTALLATION COMPLETE%s\n' \
      "$COLOR_GREEN" "$COLOR_RESET"
  fi

  printf '%s\n' '----------------------------------------------------------------'

  printf '%-28s %8s\n' Category Removed
  printf '%s\n' '----------------------------------------------------------------'

  printf '%-28s %8d\n' 'Runtime files' "$removed_files"
  printf '%-28s %8d\n' 'Service menus' "$removed_menus"
  printf '%-28s %8d\n' 'Generated Python bytecode' "$removed_bytecode"
  printf '%-28s %8d\n' 'Installation records' "$records_removed"

  printf '%s\n' '----------------------------------------------------------------'
  printf '%-28s %8d\n' Total "$total_removed"

  echo
  echo 'Preserved:'
  echo '  User settings and saved recipes'
  echo '  Personal images and documents'
  echo '  Unrelated files and system packages'

  if [ "$unknown_preserved" = true ]; then
    printf '  Unknown runtime content: %s\n' "$RUNTIME"
  fi

  echo

  if [ "$removed_menus" -gt 0 ]; then
    echo 'Restart Dolphin if removed menus remain visible.'
  fi

  echo 'Run ./install.sh to reinstall KIMng.'

  if [ "$unknown_preserved" = true ]; then
    # Managed cleanup succeeded, but unknown content remains.
    # Do not present an unconditional removal-complete banner.
    :
  elif [ "$total_removed" -eq 0 ]; then
    show_data_art absent
  elif [ "$cache_status" = Refreshed ] ||
       [ "$cache_status" = 'Not needed' ]; then
    show_data_art disengage
  fi
fi
