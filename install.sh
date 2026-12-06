#!/usr/bin/env bash
#
# Install KIMng's unified dispatcher, resources, and service menus.
# Usage: ./install.sh [--prefix SERVICEMENU_DIRECTORY] [--verbose] [--check-dependencies] [--dry-run] [--doctor]. The default user path
# is ${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus; root uses the first
# XDG_DATA_DIRS entry (default /usr/local/share). --prefix names that directory.
# Rerun to upgrade. Files are replaced individually through same-directory
# temporary files; a partial install is completed by rerunning this script.
# KIMng files are identified by the dispatcher or menu contents. Unknown files,
# unrelated menu collisions, and symlinks are preserved or refused. Changes to
# known application files are replaced on reinstall. kbuildsycoca6 is
# optional. kim_all checks media tools when needed.
# Early KIM work is credited to Charles Bouveyron and Tomáš Hnyk; see ABOUT and
# LICENSE.md. Exit status: 0 success, 2 invalid arguments, 1 other failure.
set -euo pipefail

SOURCE_DIR="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PREFIX=''
verbose=false
check_dependencies_only=false
dry_run=false
doctor=false

COLOR_BLUE=''
COLOR_GREEN=''
COLOR_YELLOW=''
COLOR_RED=''
COLOR_RESET=''

if [ -t 1 ] &&
   [ "${TERM:-dumb}" != dumb ] &&
   [ -z "${NO_COLOR+x}" ]; then
  COLOR_BLUE=$'\033[1;36m'
  COLOR_GREEN=$'\033[1;32m'
  COLOR_YELLOW=$'\033[1;33m'
  COLOR_RED=$'\033[1;31m'
  COLOR_RESET=$'\033[0m'
fi

show_art() {
  if [[ -t 1 && ${TERM:-dumb} != dumb && -z ${NO_COLOR+x} ]]; then
    if [ "$#" -gt 1 ]; then
      sed "s/Working[.][.][.]/$2/g" \
        "$SOURCE_DIR/tools/install-art-$1.ansi" 2>/dev/null || true
    else
      cat "$SOURCE_DIR/tools/install-art-$1.ansi" 2>/dev/null || true
    fi
  fi
  return 0
}

show_failure_art() {
  local status="$1"
  if [[ "$status" -ne 0 && "$status" -ne 130 && "$status" -ne 143 ]]; then
    show_art facepalm
  fi
  return 0
}

separator() {
  printf '%s\n' '----------------------------------------------------------------'
}

installation_table() {
  local rn="$1" rc="$2" ru="$3"
  local mn="$4" mc="$5" mu="$6"

  printf '%-26s %10s %10s %12s\n' \
    Category New Updated Unchanged

  separator

  printf '%-26s %10d %10d %12d\n' \
    'Runtime files' "$rn" "$rc" "$ru"

  printf '%-26s %10d %10d %12d\n' \
    'Service menus' "$mn" "$mc" "$mu"

  separator

  printf '%-26s %10d %10d %12d\n' \
    Total "$((rn + mn))" "$((rc + mc))" "$((ru + mu))"
}

stage() {
  printf '\n%s%s%s\n' "$COLOR_BLUE" "$1" "$COLOR_RESET"
  separator
}

success() {
  printf '%sPASS%s  %s\n' "$COLOR_GREEN" "$COLOR_RESET" "$1"
}

status_color() {
  local status="$1"
  local group="$2"

  if [ "$status" = OK ]; then
    printf '%s%s%s' "$COLOR_GREEN" "${status/MISSING/Not Found}" "$COLOR_RESET"
  elif [ "$group" = required ]; then
    printf '%s%s%s' "$COLOR_RED" "${status/MISSING/Not Found}" "$COLOR_RESET"
  else
    printf '%s%s%s' "$COLOR_YELLOW" "${status/MISSING/Not Found}" "$COLOR_RESET"
  fi
}

install_progress() {
  local completed="$1"
  local total="$2"
  local width=28
  local filled percent left right

  [ "$total" -gt 0 ] || return 0

  if [ "$verbose" = true ]; then
    return 0
  fi

  if [ ! -t 1 ] ||
     [ "${TERM:-dumb}" = dumb ] ||
     [ -n "${NO_COLOR+x}" ]; then
    return 0
  fi

  filled=$((completed * width / total))
  percent=$((completed * 100 / total))

  printf -v left '%*s' "$filled" ''
  printf -v right '%*s' "$((width - filled))" ''

  left="${left// /#}"
  right="${right// /-}"

  printf '\r  %s[%s%s]%s %3d%%  %d/%d files' \
    "$COLOR_BLUE" "$left" "$right" "$COLOR_RESET" \
    "$percent" "$completed" "$total"

  if [ "$completed" -eq "$total" ]; then
    printf '\n'
  fi
}


show_help() {
  show_art worf

  printf '%sKIMng Installer%s\n' "$COLOR_BLUE" "$COLOR_RESET"
  echo 'Image workflow tools for KDE Plasma 6 and Dolphin.'

  cat <<'KIMNG_HELP_TEXT'

USAGE
  ./install.sh [OPTIONS]

OPTIONS
  -h, --help
      Display this help message.

  -v, --verbose
      Show detailed dependency checks, file operations,
      and verification results.

  --prefix DIRECTORY
      Use a custom Dolphin service menu directory.
      Applies to installation and diagnostic modes.

  --dry-run
      Preview installation changes without installing anything.

  --check-dependencies
      Report required and optional dependencies without
      installing packages or application files.

  --doctor
      Diagnose the health of an existing KIMng installation.
      No automatic repairs are performed.

  --dry-run, --check-dependencies, and --doctor are
  mutually exclusive operating modes.

EXAMPLES
  ./install.sh
      Install or update KIMng.

  ./install.sh --verbose
      Install with detailed reporting.

  ./install.sh --dry-run
      Preview installation changes.

  ./install.sh --check-dependencies
      Check available dependencies.

  ./install.sh --doctor
      Check installation health.

  ./install.sh --doctor --verbose
      Display detailed diagnostic results.

  ./install.sh --prefix /path/to/servicemenus
      Install to a custom location.

  ./uninstall.sh
      Remove KIMng while preserving user data.

DEFAULT INSTALLATION LOCATIONS
  Current user:
      ${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus

  System installation:
      First XDG_DATA_DIRS entry, normally
      /usr/local/share/kio/servicemenus

INSTALLATION BEHAVIOR
  Existing installations are updated incrementally.
  Unchanged runtime files and service menus are preserved.
  Unrelated files and unsafe symbolic links are protected.
  User settings and saved recipes are preserved.

TERMINAL OUTPUT
  Set NO_COLOR=1 to disable colors, artwork, and
  interactive progress indicators.

EXIT STATUS
  0   Successful operation
  1   Operation failed or diagnostic errors detected
  2   Invalid command-line arguments

  Doctor warnings alone do not cause a nonzero exit status.

KIMNG_HELP_TEXT
}

# Choose the normal user location, or the first system data directory for root.
while [ "$#" -gt 0 ]; do
  case "$1" in
    --prefix)
      [ "$#" -ge 2 ] || { echo "install.sh: --prefix needs a directory" >&2; exit 2; }
      PREFIX="$2"
      shift 2
      ;;
    --doctor)
      doctor=true
      shift
      ;;
    --dry-run)
      dry_run=true
      shift
      ;;
    --check-dependencies)
      check_dependencies_only=true
      shift
      ;;
    -v|--verbose)
      verbose=true
      shift
      ;;
    -h|--help)
      show_help
      exit 0
      ;;
    *)
      echo "install.sh: unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [ "$doctor" = true ] &&
   { [ "$dry_run" = true ] ||
     [ "$check_dependencies_only" = true ]; }; then
  echo "install.sh: --doctor must be used independently" >&2
  exit 2
fi

if [ "$dry_run" = true ] &&
   [ "$check_dependencies_only" = true ]; then
  echo "install.sh: --dry-run and --check-dependencies are separate modes" >&2
  exit 2
fi

if [ -z "$PREFIX" ]; then
  if [ "$(id -u)" -eq 0 ]; then
    data_root="${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    PREFIX="${data_root%%:*}/kio/servicemenus"
  else
    PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/kio/servicemenus"
  fi
fi
if [ "$doctor" = true ]; then
  doctor_args=("$PREFIX")

  if [ "$verbose" = true ]; then
    doctor_args+=(--verbose)
  fi

  exec python3 -B \
    "$SOURCE_DIR/tools/install_doctor.py" \
    "${doctor_args[@]}"
fi

# Validate before creating directories or replacing any installed files.
python3 -B "$SOURCE_DIR/src/bin/kim_desktop_exec.py" "$PREFIX" >/dev/null || {
  echo "install.sh: prefix cannot be represented in a Desktop Entry" >&2
  exit 2
}
# Display required and optional dependencies without installing packages.
# Distribution-specific package names are suggestions, not guarantees.
KIMNG_DEPENDENCY_BIN="$SOURCE_DIR/src/bin"
source "$KIMNG_DEPENDENCY_BIN/kim_dependencies.sh"

kimng_report_dependencies() {
  local os_name='Linux' os_id='' os_like='' manager='' host_name=''
  local group tool label purpose found package row status isolation_error=''
  local required_ok=0 required_missing=0 optional_ok=0 optional_missing=0
  local -a missing_required=() missing_optional=()
  local -a required_rows=() optional_rows=()
  local -a required_packages=() optional_packages=() words=()
  local -A seen_required=() seen_optional=()
  local -A dependency_purposes=()

  local os_release_file="${KIMNG_OS_RELEASE_FILE:-/etc/os-release}"
  if [ -r "$os_release_file" ]; then
    local k v
    while IFS='=' read -r k v; do
      v="${v#\"}"
      v="${v%\"}"
      v="${v#\'}"
      v="${v%\'}"
      case "$k" in
        PRETTY_NAME) os_name="${v:-Linux}" ;;
        ID) os_id="$v" ;;
        ID_LIKE) os_like="$v" ;;
      esac
    done < "$os_release_file"
  fi

  case " $os_id $os_like " in
    *ubuntu*|*debian*) manager=apt ;;
    *fedora*|*rhel*|*centos*) manager=dnf ;;
    *arch*|*manjaro*) manager=pacman ;;
    *) manager=unknown ;;
  esac

  # Verified distribution package mappings.
  # A mapping may contain multiple packages when a module is split.
  # FFprobe is supplied by the FFmpeg package.
  kimng_suggest_package() {
    case "$manager:$1" in
      apt:pdftoppm) echo poppler-utils ;;
      apt:magick|apt:identify) echo imagemagick-7.q16 ;;
      apt:exiftool) echo libimage-exiftool-perl ;;
      apt:jpeg-xl) echo libjxl-tools ;;
      apt:jpegtran) echo libjpeg-turbo-progs ;;
      apt:kdialog) echo kdialog ;;
      apt:qdbus) echo qdbus-qt6 ;;
      apt:ffmpeg|apt:ffprobe) echo ffmpeg ;;
      apt:python3) echo python3 ;;
      apt:qtwidgets) echo python3-pyside6.qtwidgets ;;
      apt:qtnetwork) echo python3-pyside6.qtnetwork ;;
      apt:qtwebenginewidgets) echo python3-pyside6.qtwebenginewidgets ;;
      apt:tinycss2) echo python3-tinycss2 ;;
      apt:qt-ico) echo libqt6gui6 ;;
      apt:qt-icns) echo qt6-image-formats-plugins ;;
      apt:resvg) echo resvg ;;
      apt:bwrap) echo bubblewrap ;;
      apt:prlimit) echo util-linux ;;
      apt:xdg-open) echo xdg-utils ;;
      apt:pandoc) echo pandoc ;;
      apt:kbuildsycoca6) echo libkf6service-bin ;;

      dnf:pdftoppm) echo poppler-utils ;;
      dnf:magick|dnf:identify) echo ImageMagick ;;
      dnf:exiftool) echo perl-Image-ExifTool ;;
      dnf:jpeg-xl) echo libjxl-utils ;;
      dnf:jpegtran) echo libjpeg-turbo-utils ;;
      dnf:kdialog) echo kdialog ;;
      dnf:qdbus) echo qt6-qttools ;;
      dnf:ffmpeg|dnf:ffprobe) echo ffmpeg ;;
      dnf:python3) echo python3 ;;
      dnf:qtwidgets|dnf:qtnetwork) echo python3-pyside6 ;;
      dnf:qtwebenginewidgets) echo 'python3-pyside6 qt6-qtwebengine' ;;
      dnf:tinycss2) echo python3-tinycss2 ;;
      dnf:qt-ico) echo qt6-qtbase-gui ;;
      dnf:qt-icns) echo qt6-qtimageformats ;;
      dnf:resvg) echo resvg ;;
      dnf:bwrap) echo bubblewrap ;;
      dnf:prlimit) echo util-linux ;;
      dnf:xdg-open) echo xdg-utils ;;
      dnf:pandoc) echo pandoc ;;
      dnf:kbuildsycoca6) echo kf6-kservice ;;

      pacman:pdftoppm) echo poppler ;;
      pacman:magick|pacman:identify) echo imagemagick ;;
      pacman:exiftool) echo perl-image-exiftool ;;
      pacman:jpeg-xl) echo libjxl ;;
      pacman:jpegtran) echo libjpeg-turbo ;;
      pacman:kdialog) echo kdialog ;;
      pacman:qdbus) echo qt6-tools ;;
      pacman:ffmpeg|pacman:ffprobe) echo ffmpeg ;;
      pacman:python3) echo python ;;
      pacman:qtwidgets|pacman:qtnetwork) echo pyside6 ;;
      pacman:qtwebenginewidgets) echo 'pyside6 qt6-webengine' ;;
      pacman:tinycss2) echo python-tinycss2 ;;
      pacman:qt-ico) echo qt6-base ;;
      pacman:qt-icns) echo qt6-imageformats ;;
      pacman:resvg) echo resvg ;;
      pacman:bwrap) echo bubblewrap ;;
      pacman:prlimit) echo util-linux ;;
      pacman:xdg-open) echo xdg-utils ;;
      pacman:pandoc) echo pandoc ;;
      pacman:kbuildsycoca6) echo kservice ;;

      *) echo '' ;;
    esac
  }

  echo
  host_name="$(hostname -s 2>/dev/null || hostname)"

  printf '%sKIMng%s  |  Installer\n' "$COLOR_BLUE" "$COLOR_RESET"
  echo 'Image workflow tools for KDE Plasma 6 and Dolphin'
  separator

  printf '%-18s %s\n' 'Host:' "$host_name"
  printf '%-18s %s\n' 'OS:' "$os_name"
  printf '%-18s %s\n' 'Package manager:' "$manager"

  if [ "$(id -u)" -eq 0 ]; then
    printf '%-18s %s\n' 'Installation:' System
  else
    printf '%-18s %s\n' 'Installation:' 'Current user'
  fi

  printf '%-18s %s\n' 'Target:' "$PREFIX"

  stage '01  Checking dependencies'

  local inventory
  if ! inventory="$(kimng_dependency_inventory)" || [ -z "$inventory" ]; then
    echo 'install.sh: could not read dependency inventory.' >&2
    return 1
  fi

  while IFS='|' read -r group tool label purpose; do
    [ -n "$tool" ] || continue

    dependency_purposes["$tool"]="$purpose"
    kimng_probe_dependency

    if [ "$tool" = isolated-resvg ]; then
      if [ -z "$found" ]; then
        if [ -z "$isolation_error" ]; then
          isolation_error='Restricted SVG execution is unavailable.'
        fi
      fi
      continue
    fi

    if [ -n "$found" ]; then
      status=OK
      if [ "$group" = required ]; then
        required_ok=$((required_ok + 1))
      else
        optional_ok=$((optional_ok + 1))
      fi
    else
      status=MISSING
      if [ "$tool" = isolated-resvg ] && [ -n "$isolation_error" ]; then
        status=UNAVAILABLE
      fi
      if [ "$group" = required ]; then
        required_missing=$((required_missing + 1))
        missing_required+=("$tool|$label")
      else
        optional_missing=$((optional_missing + 1))
        missing_optional+=("$tool|$label")
      fi
    fi

    # Store results for two clean sections, regardless of manifest order.
    if [ "$group" = required ]; then
      required_rows+=("$label|$purpose|$status")
    else
      optional_rows+=("$label|$purpose|$status")
    fi
  done <<< "$inventory"

  if [ "$verbose" = true ] ||
     [ "$check_dependencies_only" = true ] ||
     [ "$required_missing" -gt 0 ] ||
     [ "$optional_missing" -gt 0 ]; then
    # The table is displayed in two groups, independent of check order.
    printf '\n%-34s %-27s %s\n' 'REQUIRED DEPENDENCIES' 'FUNCTION' 'STATUS'
    separator
    for row in "${required_rows[@]}"; do
      IFS='|' read -r label purpose status <<< "$row"
      printf '%-34s %-27s %s\n' "$label" "$purpose" "$(status_color "$status" required | sed "s/MISSING/Not Found/g")"
    done

    printf '\n%-34s %-27s %s\n' 'OPTIONAL DEPENDENCIES' 'FUNCTION' 'STATUS'
    separator
    for row in "${optional_rows[@]}"; do
      IFS='|' read -r label purpose status <<< "$row"
      printf '%-34s %-27s %s\n' "$label" "$purpose" "$(status_color "$status" optional | sed "s/MISSING/Not Found/g")"
    done

    printf '\n%s\n' '------------------------------------------------------------'

  fi

  if [ "$required_missing" -eq 0 ]; then
    printf 'PASS  %d/%d required dependencies available.\n' "$required_ok" "$required_ok"
  else
    printf 'WARN  %d/%d required dependencies missing.\n' "$required_missing" "$((required_ok + required_missing))"
  fi

  if [ "$optional_missing" -eq 0 ]; then
    printf 'PASS  %d/%d optional dependencies available.\n' "$optional_ok" "$optional_ok"
  else
    printf 'INFO  %d/%d optional dependencies available.\n' "$optional_ok" "$((optional_ok + optional_missing))"
  fi

  if [ "$required_missing" -gt 0 ] || [ "$optional_missing" -gt 0 ]; then
    echo
    echo 'AFFECTED FEATURES'
    separator
    for entry in "${missing_required[@]}" "${missing_optional[@]}"; do
      IFS="|" read -r tool label <<< "$entry"
      case "$tool" in
        magick) purpose='Image transformations and conversion' ;;
        identify) purpose='Image inspection and output validation' ;;
        exiftool) purpose='Metadata inspection and editing' ;;
        kdialog) purpose='KDE selection and notification dialogs' ;;
        qdbus) purpose='Desktop integration' ;;
        ffmpeg) purpose='Video conversion and processing' ;;
        ffprobe) purpose='Video inspection and planning' ;;
        python3) purpose='Python-based KIMng actions' ;;
        qtwidgets) purpose='KIMng graphical dialogs' ;;
        qtnetwork) purpose='Map viewing and GPS map selection' ;;
        xdg-open) purpose='Opening files with desktop applications' ;;
        tinycss2) purpose='SVG conversion and SVG-based icon creation' ;;
        resvg) purpose='SVG conversion and SVG-based icon creation' ;;
        bwrap) purpose='Protected SVG rendering' ;;
        prlimit) purpose='Protected SVG rendering' ;;
        qt-ico) purpose='Verified Windows and website ICO creation' ;;
        qt-icns) purpose='Verified macOS ICNS creation' ;;
        qtwebenginewidgets) purpose='Embedded HTML User Guide' ;;
        pdftoppm) purpose='PDF pages to images' ;;
        jpegtran) purpose='Lossless JPEG rotation and flipping' ;;
        jpeg-xl) purpose='Optional JPEG XL reference codec backend' ;;
        pandoc) purpose='Regeneration of offline HTML documentation' ;;
        kbuildsycoca6) purpose='Automatic Dolphin menu refresh' ;;
        *) purpose='Associated KIMng functionality' ;;
      esac
      printf "%s: %s\n" "$label" "$purpose"
    done
  fi

  # Suggestions appear after the prerequisite table, only when needed.
  for entry in "${missing_required[@]}"; do
    IFS='|' read -r tool label <<< "$entry"
    package="$(kimng_suggest_package "$tool")"
    if [ -z "$package" ]; then
      printf 'No verified package mapping for: %s\n' "$label"
      continue
    fi
    read -r -a words <<< "$package"
    for package in "${words[@]}"; do
      if [ -z "${seen_required[$package]+yes}" ]; then
        required_packages+=("$package")
        seen_required["$package"]=1
      fi
    done
  done

  for entry in "${missing_optional[@]}"; do
    IFS='|' read -r tool label <<< "$entry"
    [ "$tool" != isolated-resvg ] || continue
    package="$(kimng_suggest_package "$tool")"
    if [ -z "$package" ]; then
      printf 'No verified package mapping for: %s\n' "$label"
      continue
    fi
    read -r -a words <<< "$package"
    for package in "${words[@]}"; do
      if [ -z "${seen_required[$package]+yes}" ] &&
         [ -z "${seen_optional[$package]+yes}" ]; then
        optional_packages+=("$package")
        seen_optional["$package"]=1
      fi
    done
  done

  if [ "${#required_packages[@]}" -gt 0 ]; then
    echo
    echo 'MISSING DEPENDENCY PACKAGES'
    separator
    printf 'Target host: %s (%s)\n' "$host_name" "$os_name"

    local install_command=''
    case "$manager" in
      apt) install_command='sudo apt install' ;;
      dnf) install_command='sudo dnf install' ;;
      pacman) install_command='sudo pacman -S' ;;
    esac

    if [ "${#required_packages[@]}" -gt 0 ]; then
      printf 'Required packages for %s:\n' "$host_name"
      printf '  %s' "$install_command"
      printf ' %s' "${required_packages[@]}"
      printf '\n'
    fi

    echo
    echo 'Package availability depends on enabled distribution repositories.'
    echo 'Other dependency commands are suggestions only; KIMng does not install them automatically.'
  fi

  if [ "$optional_missing" -gt 0 ]; then
    echo

    show_art earl-grey 'A recommendation from the captain'

    printf '\n%sA recommendation from the captain%s\n' \
      "$COLOR_BLUE" "$COLOR_RESET"

    separator

    echo 'You might want to consider adding these packages to your'
    echo 'system to get the full experience from your starship.'
    echo
    echo 'These components are optional. Installation can proceed without them.'

    printf '\nTarget host: %s (%s)\n' "$host_name" "$os_name"

    for entry in "${missing_optional[@]}"; do
      IFS='|' read -r tool label <<< "$entry"

      package="$(kimng_suggest_package "$tool")"

      printf '\n  %s%s%s\n' \
        "$COLOR_YELLOW" "$label" "$COLOR_RESET"

      printf '    %s\n' "${dependency_purposes[$tool]}"

      if [ -n "$package" ]; then
        printf '    Package: %s\n' "$package"
      else
        echo '    Package: No verified distribution mapping'
        echo '    Consult your distribution package manager.'
      fi
    done

    if [ "${#optional_packages[@]}" -gt 0 ]; then
      local optional_install_command=''

      case "$manager" in
        apt) optional_install_command='sudo apt install' ;;
        dnf) optional_install_command='sudo dnf install' ;;
        pacman) optional_install_command='sudo pacman -S' ;;
      esac

      if [ -n "$optional_install_command" ]; then
        printf '\nRecommended installation:\n\n'

        printf '  %s%s' \
          "$COLOR_GREEN" "$optional_install_command"

        printf ' %s' "${optional_packages[@]}"
        printf '%s\n' "$COLOR_RESET"
      fi
    fi

    echo
    echo 'Package availability depends on enabled distribution repositories.'
    echo
  fi

  if [ -n "$isolation_error" ]; then
    printf 'WARN  SVG rendering protection is unavailable: %s\n' "$isolation_error"
    echo '      SVG processing is unavailable until renderer isolation works.'
  fi

  if [ "$check_dependencies_only" = true ]; then
    return 0
  fi

  local jpegtran_missing=false
  for entry in "${missing_optional[@]}"; do
    IFS='|' read -r tool _ <<< "$entry"
    if [ "$tool" = jpegtran ]; then
      jpegtran_missing=true
      break
    fi
  done

  if [ "$jpegtran_missing" = true ]; then
    local jpegtran_pkg=''
    local -a provision_cmd=()
    local provision_reply=''
    jpegtran_pkg="$(kimng_suggest_package jpegtran)"

    if [ -z "$jpegtran_pkg" ] || [ "$manager" = unknown ]; then
      echo 'INFO  No verified package mapping to provision jpegtran on this distribution.'
      echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
    else
      case "$manager" in
        apt) provision_cmd=(apt-get install -y -- "$jpegtran_pkg") ;;
        dnf) provision_cmd=(dnf install -y -- "$jpegtran_pkg") ;;
        pacman) provision_cmd=(pacman -S --needed --noconfirm -- "$jpegtran_pkg") ;;
      esac

      local can_provision=true
      if [ "$(id -u)" -ne 0 ]; then
        if ! command -v sudo >/dev/null 2>&1; then
          echo "INFO  sudo is unavailable; cannot provision optional package ($jpegtran_pkg)."
          echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
          can_provision=false
        else
          provision_cmd=(sudo "${provision_cmd[@]}")
        fi
      fi

      if [ "$can_provision" = true ]; then
        if [ "${KIMNG_AUTO_INSTALL_DEPS:-}" = 0 ] || [ "${KIMNG_AUTO_INSTALL_DEPS:-}" = no ]; then
          echo "INFO  Skipped optional package installation ($jpegtran_pkg)."
          echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
          can_provision=false
        elif [ "${KIMNG_AUTO_INSTALL_DEPS:-}" != 1 ]; then
          if [ -t 0 ]; then
            printf 'Install optional package %s for lossless JPEG rotation and flipping? [Y/n] ' "$jpegtran_pkg"
            if ! IFS= read -r provision_reply; then
              provision_reply='n'
            fi
            case "$provision_reply" in
              ''|[Yy]|[Yy][Ee][Ss]) ;;
              *)
                echo "INFO  Declined optional package installation ($jpegtran_pkg)."
                echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
                can_provision=false
                ;;
            esac
          elif [ "$(id -u)" -ne 0 ] && ! sudo -n true >/dev/null 2>&1; then
            echo "INFO  Interactive authorization is unavailable to provision optional package ($jpegtran_pkg)."
            echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
            can_provision=false
          fi
        fi
      fi

      if [ "$can_provision" = true ]; then
        printf 'Provisioning optional dependency (%s): %s\n' "$jpegtran_pkg" "${provision_cmd[*]}"
        if "${provision_cmd[@]}"; then
          hash -r 2>/dev/null || true
          if command -v jpegtran >/dev/null 2>&1; then
            success "Optional lossless JPEG support installed ($jpegtran_pkg)."
          else
            printf '%sWARN%s  %s installed, but jpegtran is still not found in PATH.\n' "$COLOR_YELLOW" "$COLOR_RESET" "$jpegtran_pkg"
            echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
          fi
        else
          printf '%sWARN%s  Could not provision optional package %s.\n' "$COLOR_YELLOW" "$COLOR_RESET" "$jpegtran_pkg"
          echo 'INFO  JPEG rotation and flipping will use re-encoding where necessary.'
        fi
      fi
    fi
  fi

  echo
}
if [ "$dry_run" = false ]; then
if [ "$check_dependencies_only" = false ]; then
  trap 'status=$?; show_failure_art "$status"; exit "$status"' EXIT
  show_art make-it-so
fi

kimng_report_dependencies
if [ "$check_dependencies_only" = true ]; then exit 0; fi

# Both graphical configuration dialogs require PySide6 Qt Widgets.
if ! python3 -c 'from PySide6.QtWidgets import QApplication, QDialog' >/dev/null 2>&1; then
  echo "install.sh: missing Python Qt 6 Widgets dependency." >&2
  echo "Affected: Settings, Collage, Contact Sheet, PDF Album," >&2
  echo "          Animated GIF, HTML Gallery, and D1 Location Tools dialogs." >&2
  echo "Install: sudo apt install python3-pyside6.qtwidgets" >&2
  exit 1
fi

# D1 uses software Qt painting, QtNetwork HTTPS and Qt's PNG decoder. This
# read-only probe creates no application/window and makes no network requests.
# Missing modules and local runtime/plugin defects must not look like readiness.
map_probe_output=''
if ! map_probe_output="$(python3 -B "$SOURCE_DIR/src/bin/kim_location_map.py" --check 2>&1)"; then
  printf '%s\n' "$map_probe_output" >&2
  echo "install.sh: D1 map dependencies are incomplete; installation stopped." >&2
  echo "Check the missing components reported above." >&2
  exit 1
fi
success 'Qt map dependencies available'

if [ "$verbose" = true ]; then
  echo '      TLS, PNG and platform files verified.'
  echo '      Display authorization and network access are checked at runtime.'
fi



fi

[[ ! -L "$PREFIX" ]] || { echo "install.sh: refusing symlinked prefix: $PREFIX" >&2; exit 1; }
if [ "$dry_run" = true ]; then
  [[ ! -e "$PREFIX" || -d "$PREFIX" ]] || {
    echo "install.sh: refusing non-directory prefix: $PREFIX" >&2
    exit 1
  }

  PREFIX="$(realpath -m -- "$PREFIX")"

  ancestor="$PREFIX"
  while [ ! -e "$ancestor" ] && [ ! -L "$ancestor" ]; do
    ancestor="$(dirname -- "$ancestor")"
  done

  [ -d "$ancestor" ] || {
    echo "install.sh: unsafe prefix ancestor: $ancestor" >&2
    exit 1
  }
else
  mkdir -p -- "$PREFIX"
  PREFIX="$(cd -P -- "$PREFIX" && pwd -P)"
fi

RUNTIME="$PREFIX/kimng"

# shellcheck source=tools/install_inventory.sh
source "$SOURCE_DIR/tools/install_inventory.sh"
temporary=''
menu_stage=''
die() { echo "install.sh: $*" >&2; exit 1; }
check_dir() { [[ ! -L "$1" && ( ! -e "$1" || -d "$1" ) ]] || die "refusing unsafe directory: $1"; }
check_file() { [[ ! -L "$1" && ( ! -e "$1" || -f "$1" ) ]] || die "refusing unsafe file: $1"; }

trap 'status=$?; if [ -n "$menu_stage" ]; then rm -rf -- "$menu_stage"; fi; if [ -n "$temporary" ]; then rm -f -- "$temporary" || { cleanup_status=$?; if [ "$status" -eq 0 ]; then status=$cleanup_status; fi; }; fi; show_failure_art "$status"; exit "$status"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ "$dry_run" = true ]; then
  printf '\n%sKIMng INSTALLATION PLAN%s\n' "$COLOR_BLUE" "$COLOR_RESET"
  printf '\nHost: %s\n' "$(hostname -s 2>/dev/null || hostname)"
  printf 'Source revision: %s\n' "$(git -C "$SOURCE_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  printf 'Target: %s\n\n' "$PREFIX"
fi

# Recognize only KIMng-owned installations.
# A populated runtime requires a valid ownership marker.
# An absent dispatcher is recoverable after interrupted installation
# or uninstallation that preserved unrelated runtime content.
# An existing unfamiliar dispatcher must never be replaced.
dispatcher_is_kimng() {
  [ -f "$1" ] && [ ! -L "$1" ] &&
    grep -Fq '# KIMng runtime dispatcher' "$1"
}


runtime_is_empty() {
  [ -z "$(find "$RUNTIME" -mindepth 1 -print -quit)" ]
}

runtime_is_kimng() {
  [ -f "$RUNTIME/.kimng-owned" ] &&
    [ ! -L "$RUNTIME/.kimng-owned" ] &&
    [ "$(< "$RUNTIME/.kimng-owned")" = 'KIMng runtime' ] ||
    return 1

  # A valid marker can survive an interrupted install or uninstall.
  # Never follow or accept a symlink in the dispatcher directory.
  [ ! -L "$RUNTIME/bin" ] || return 1

  if [ -e "$RUNTIME/bin/kim_all" ] ||
     [ -L "$RUNTIME/bin/kim_all" ]; then
    dispatcher_is_kimng "$RUNTIME/bin/kim_all"
  else
    return 0
  fi
}

if [ -e "$RUNTIME" ] || [ -L "$RUNTIME" ]; then
  check_dir "$RUNTIME"
  runtime_is_kimng || runtime_is_empty ||
    die "refusing to replace an unrecognized runtime directory: $RUNTIME"
fi

# Validate all installation destinations before modifying any files.
for directory in "$RUNTIME" "$RUNTIME/bin" "$RUNTIME/gallery" \
  "$RUNTIME/recipes" "$RUNTIME/docs" "$RUNTIME/docs/images" \
  "$RUNTIME/docs/images/screenshots" \
  "$RUNTIME/docs/reference"; do
  check_dir "$directory"
done

for relative in "${runtime_files[@]}" "${retired_runtime_files[@]}" .kimng-owned .kimng-manifest; do
  check_file "$RUNTIME/$relative"
done

if [ -e "$RUNTIME/bin/kim_all" ] &&
   ! dispatcher_is_kimng "$RUNTIME/bin/kim_all"; then
  die "refusing to replace an unrecognized dispatcher: $RUNTIME/bin/kim_all"
fi

for name in "${menu_names[@]}"; do
  path="$PREFIX/$name"

  if [ -L "$path" ] ||
     { [ -e "$path" ] &&
       { [ ! -f "$path" ] || ! menu_is_kimng "$path"; }; }; then
    die "refusing unrelated or unsafe menu file: $path"
  fi
done

# Validate retired managed menu ownership before changing files.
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

# Preflight the same complete inventory that will be copied. Nothing installed
# is replaced until every required source and menu template is present.
# shellcheck disable=SC2154
for relative in "${runtime_sources[@]}"; do
  [[ -f "$SOURCE_DIR/$relative" && ! -L "$SOURCE_DIR/$relative" ]] || die "required file is missing: $SOURCE_DIR/$relative"
done
for name in "${menu_names[@]}"; do
  [[ -f "$SOURCE_DIR/src/$name.in" && ! -L "$SOURCE_DIR/src/$name.in" ]] || die "menu template is missing: $SOURCE_DIR/src/$name.in"
done

# Prepare and validate the complete static menu inventory.
menu_stage="$(mktemp -d)"
if ! menu_render_output="$(
  python3 -B "$SOURCE_DIR/tools/render_desktop_menus.py" \
    --runtime "$RUNTIME" \
    --output "$menu_stage" \
    "${menu_names[@]}"
)"; then
  printf '%s\n' "$menu_render_output" >&2
  die "static desktop inventory could not be rendered"
fi

if [ "$verbose" = true ]; then
  printf '%s\n' "$menu_render_output"
fi


# Classify actual installed bytes and permission modes.
# Call only after destination ownership and safety preflight.
classify_install_file() {
  local source="$1"
  local destination="$2"
  local mode="$3"
  local actual_mode

  if [ ! -e "$destination" ]; then
    printf '%s\n' New
    return 0
  fi

  actual_mode="$(stat -c '%a' -- "$destination")"

  if cmp -s -- "$source" "$destination" &&
     [ "$actual_mode" = "${mode#0}" ]; then
    printf '%s\n' Unchanged
  else
    printf '%s\n' Changed
  fi
}

report_installation_plan() {
  local index name relative path active candidate expected
  local classification
  local retired_runtime_count=0
  local retired_menu_count=0

  local -A runtime_counts=(
    [New]=0
    [Changed]=0
    [Unchanged]=0
  )

  local -A menu_counts=(
    [New]=0
    [Changed]=0
    [Unchanged]=0
  )

  if [ "$verbose" = true ]; then
    printf '\nRUNTIME FILES\n'
  fi

  for index in "${!runtime_files[@]}"; do
    relative="${runtime_files[$index]}"

    classification="$(classify_install_file \
      "$SOURCE_DIR/${runtime_sources[$index]}" \
      "$RUNTIME/$relative" \
      "${runtime_modes[$index]}")"

    runtime_counts[$classification]=$((${runtime_counts[$classification]} + 1))

    if [ "$verbose" = true ]; then
      printf '  %-10s %s\n' "$classification" "$relative"
    fi
  done

  if [ "$verbose" = true ]; then
    printf '\nSERVICE MENUS\n'
  fi

  for name in "${menu_names[@]}"; do
    classification="$(classify_install_file \
      "$menu_stage/$name" \
      "$PREFIX/$name" \
      0755)"

    menu_counts[$classification]=$((${menu_counts[$classification]} + 1))

    if [ "$verbose" = true ]; then
      printf '  %-10s %s\n' "$classification" "$name"
    fi
  done

  for relative in "${retired_runtime_files[@]}"; do
    if [ -f "$RUNTIME/$relative" ]; then
      retired_runtime_count=$((retired_runtime_count + 1))

      if [ "$verbose" = true ]; then
        printf '  %-10s %s\n' Remove "$relative"
      fi
    fi
  done

  for name in "${obsolete_menu_names[@]}"; do
    for active in "${menu_names[@]}"; do
      [ "$name" != "$active" ] ||
        die "active menu incorrectly listed as obsolete: $name"
    done

    path="$PREFIX/$name"

    if [ -f "$path" ] && menu_is_kimng "$path"; then
      retired_menu_count=$((retired_menu_count + 1))

      if [ "$verbose" = true ]; then
        printf '  %-10s %s\n' Remove "$name"
      fi
    fi
  done

  # Match the existing installer's unexpected managed-menu
  # verification, while allowing scheduled obsolete removals.
  for path in "$PREFIX"/kim*.desktop; do
    [ -f "$path" ] && [ ! -L "$path" ] || continue
    grep -Fxq 'X-KIMng-Managed=true' "$path" || continue

    name="${path##*/}"
    expected=false

    for candidate in "${menu_names[@]}" "${obsolete_menu_names[@]}"; do
      if [ "$name" = "$candidate" ]; then
        expected=true
        break
      fi
    done

    [ "$expected" = true ] ||
      die "unexpected KIMng-owned menu: $path"
  done

  installation_table \
    "${runtime_counts[New]}" \
    "${runtime_counts[Changed]}" \
    "${runtime_counts[Unchanged]}" \
    "${menu_counts[New]}" \
    "${menu_counts[Changed]}" \
    "${menu_counts[Unchanged]}"

  printf '\n%-28s %d\n' \
    'Retired runtime files:' "$retired_runtime_count"

  printf '%-28s %d\n' \
    'Obsolete service menus:' "$retired_menu_count"

  printf '%-28s %d\n' 'Conflicts:' 0

  if [ -f "$RUNTIME/.kimng-manifest" ]; then
    printf '%-28s %s\n' 'Build manifest:' Update
  else
    printf '%-28s %s\n' 'Build manifest:' Create
  fi

  printf '%-28s %s\n' \
    'Documentation:' 'Regenerate or verify if applicable'

  printf '%-28s %s\n' \
    'Recipe shortcuts:' Synchronize

  if command -v kbuildsycoca6 >/dev/null 2>&1; then
    printf '%-28s %s\n' 'KDE service cache:' Refresh
  else
    printf '%-28s %s\n' 'KDE service cache:' Unavailable
  fi

  printf '%-28s %s\n' \
    'Dependency checks:' 'Deferred to installation'

  printf '\n'
  separator
  printf 'Dry run complete. No installation changes made.\n'
}

if [ "$dry_run" = true ]; then
  python3 -B - "$SOURCE_DIR/src/bin" "$RUNTIME" "$menu_stage/kim_recipes.desktop" <<'KIMNG_PLAN_RECIPES'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])

from kim_recipe_core import load_library
from kim_recipe_menu import render

runtime = Path(sys.argv[2])
destination = Path(sys.argv[3])

content = render(
    load_library(),
    runtime / "bin/kim_recipe_core.py",
)

destination.write_text(content, encoding="utf-8")
KIMNG_PLAN_RECIPES

  report_installation_plan
  exit 0
fi

stage '02  Installing runtime files'

# Keep the offline HTML User Guide synchronized with its Markdown sources.
# A writable, non-root development checkout regenerates reference pages
# automatically. System installations verify rather than modify source files.
# Pandoc is optional when installing the prebuilt HTML references.
if [ -f "$SOURCE_DIR/tools/build_manual.py" ]; then
  if command -v python3 >/dev/null 2>&1 &&
     command -v pandoc >/dev/null 2>&1; then
    if [ "$(id -u)" -ne 0 ] &&
       [ -w "$SOURCE_DIR/docs/reference" ]; then
      if ! documentation_output="$(
        python3 "$SOURCE_DIR/tools/build_manual.py"
      )"; then
        printf '%s\n' "$documentation_output" >&2
        die "could not regenerate HTML documentation"
      fi

      if [ "$verbose" = true ]; then
        printf '%s\n' "$documentation_output"
      fi

      success 'Offline HTML documentation prepared'
    else
      python3 "$SOURCE_DIR/tools/build_manual.py" --check ||
        die "HTML documentation is stale; regenerate it before installing"
    fi
  fi
fi

# Count actual installation work separately from the inventory size.
install_new=0
install_changed=0
install_unchanged=0

# Preserve identical installed files. Changed and missing files
# retain the existing atomic, same-directory replacement mechanism.
install_file() {
  local source="$1" destination="$2" mode="$3"
  local classification

  check_file "$destination"

  classification="$(classify_install_file "$source" "$destination" "$mode")"

  case "$classification" in
    Unchanged)
      install_unchanged=$((install_unchanged + 1))

      if [ "$verbose" = true ]; then
        printf '  Unchanged: %s\n' "$destination"
      fi

      return 0
      ;;
    New|Changed)
      ;;
    *)
      die "unexpected installation classification: $classification"
      ;;
  esac

  mkdir -p -- "${destination%/*}"
  temporary="$(mktemp "${destination}.tmp.XXXXXX")"
  install -m "$mode" -- "$source" "$temporary"
  if ! mv -f -- "$temporary" "$destination"; then
    echo "install.sh: could not update $destination" >&2
    return 1
  fi
  temporary=''

  case "$classification" in
    New)
      install_new=$((install_new + 1))
      ;;
    Changed)
      install_changed=$((install_changed + 1))
      ;;
  esac

  if [ "$verbose" = true ]; then
    printf '  %s: %s\n' "$classification" "$destination"
  fi
}

mkdir -p -- "$RUNTIME/bin" "$RUNTIME/gallery" "$RUNTIME/recipes" "$RUNTIME/docs" "$RUNTIME/docs/images" "$RUNTIME/docs/reference"
# Retain ownership from the first file write, including interruptions.
temporary="$(mktemp "$RUNTIME/.kimng-owned.tmp.XXXXXX")"
printf 'KIMng runtime\n' > "$temporary"
chmod 0644 -- "$temporary"
mv -f -- "$temporary" "$RUNTIME/.kimng-owned"
temporary=''

for index in "${!runtime_files[@]}"; do
# shellcheck disable=SC2154
  install_file "$SOURCE_DIR/${runtime_sources[$index]}" "$RUNTIME/${runtime_files[$index]}" "${runtime_modes[$index]}"

  install_progress "$((index + 1))" "${#runtime_files[@]}"
done

success "${#runtime_files[@]} runtime files ready"

runtime_new="$install_new"
runtime_changed="$install_changed"
runtime_unchanged="$install_unchanged"

install_new=0
install_changed=0
install_unchanged=0

stage '03  Configuring Dolphin'

# The complete static inventory is already validated.
recipe_menu_existing=false
recipe_menu_before=''

for name in "${menu_names[@]}"; do
  if [ "$name" = kim_recipes.desktop ] &&
     [ -f "$PREFIX/$name" ]; then

    check_file "$PREFIX/$name"

    menu_is_kimng "$PREFIX/$name" ||
      die "refusing unrelated Recipes menu: $PREFIX/$name"

    recipe_menu_existing=true

    recipe_menu_before="$(stat -c '%d:%i:%s:%a:%y:%z' \
      -- "$PREFIX/$name")"

    continue
  fi

  install_file "$menu_stage/$name" "$PREFIX/$name" 0755
done

rm -rf -- "$menu_stage"
menu_stage=''

# Remove explicitly retired KIMng-owned service menus.
# Never remove unrelated files or follow symbolic links.
for name in "${obsolete_menu_names[@]}"; do
  path="$PREFIX/$name"

  for active in "${menu_names[@]}"; do
    [ "$name" != "$active" ] ||
      die "active menu incorrectly listed as obsolete: $name"
  done

  if [ -L "$path" ]; then
    die "refusing unsafe obsolete menu: $path"
  fi

  if [ -e "$path" ]; then
    if menu_is_kimng "$path"; then
      rm -- "$path" ||
        die "could not remove obsolete menu: $path"
      success "Removed obsolete service menu: $name"
    elif [ -f "$path" ] &&
         grep -Fxq 'X-KIMng-Managed=true' "$path"; then
      die "refusing unverified obsolete managed menu: $path"
    fi
  fi
done

if python3 "$RUNTIME/bin/kim_recipe_core.py" --sync-menu --no-cache-refresh; then
  success 'Recipe shortcuts synchronized'

  if [ "$recipe_menu_existing" = true ]; then
    recipe_menu_after="$(stat -c '%d:%i:%s:%a:%y:%z' \
      -- "$PREFIX/kim_recipes.desktop")"

    if [ "$recipe_menu_before" = "$recipe_menu_after" ]; then
      install_unchanged=$((install_unchanged + 1))

      if [ "$verbose" = true ]; then
        printf '  Unchanged: %s\n' "$PREFIX/kim_recipes.desktop"
      fi
    else
      install_changed=$((install_changed + 1))

      if [ "$verbose" = true ]; then
        printf '  Changed: %s\n' "$PREFIX/kim_recipes.desktop"
      fi
    fi
  fi
else
  echo "install.sh: Recipe shortcuts were not synchronized; retry using the installed Recipe controller --sync-menu" >&2

  if [ "$recipe_menu_existing" = true ]; then
    install_unchanged=$((install_unchanged + 1))
  fi
fi

success "${#menu_names[@]} service menus ready"

if command -v kbuildsycoca6 >/dev/null 2>&1; then
  if kbuildsycoca6 --noincremental >/dev/null 2>&1; then
    success 'KDE service cache refreshed'
  else
    printf '%sWARN%s  KDE service cache refresh did not complete.\n' "$COLOR_YELLOW" "$COLOR_RESET" >&2
  fi
else
  echo 'INFO  KDE service cache refresh is unavailable.'
fi

stage '04  Verifying installation'

# Validate all installed Python helpers in one invocation.
python3 -B - "$RUNTIME" "${runtime_files[@]}" <<'KIMNG_PY_CHECK'
from pathlib import Path
import sys

runtime = Path(sys.argv[1])

count = 0

for relative in sys.argv[2:]:
    if not (
        relative.startswith("bin/")
        and relative.endswith(".py")
    ):
        continue

    path = runtime / relative

    if path.is_symlink() or not path.is_file():
        raise SystemExit(
            f"Missing or unsafe installed Python helper: {path}"
        )

    compile(path.read_bytes(), str(path), "exec")
    count += 1

print(f"PASS  {count} installed Python modules compile")
KIMNG_PY_CHECK

if [ "$verbose" = true ]; then
  echo "VERIFIED DESKTOP MENUS"
  echo "----------------------"
fi

menu_count=0
for name in "${menu_names[@]}"; do
  menu="$PREFIX/$name"

  if ! menu_is_kimng "$menu"; then
    die "installed menu is missing or invalid: $menu"
  fi

  if [ "$verbose" = true ]; then
    printf '  %s\n' "$name"
  fi

  ((menu_count += 1))
done

[ "$menu_count" -eq "${#menu_names[@]}" ] ||
  die "expected ${#menu_names[@]} desktop menus, found $menu_count"

# Reject unexpected KIMng-owned menus.
for path in "$PREFIX"/kim*.desktop; do
  [ -f "$path" ] && [ ! -L "$path" ] || continue
  grep -Fxq 'X-KIMng-Managed=true' "$path" || continue

  name="${path##*/}"
  expected=false

  for candidate in "${menu_names[@]}"; do
    if [ "$name" = "$candidate" ]; then
      expected=true
      break
    fi
  done

  [ "$expected" = true ] ||
    die "unexpected KIMng-owned menu: $path"
done

echo
if [ "$verbose" = true ]; then
  echo "VERIFIED QT HELPERS"
  echo "-------------------"
fi

helper_count=0

for relative in "${runtime_files[@]}"; do
  [[ "$relative" == bin/*.py ]] || continue
  helper="${relative#bin/}"

  helper_path="$RUNTIME/bin/$helper"
  [ -f "$helper_path" ] && [ ! -L "$helper_path" ] ||
    die "required Qt helper is missing: $helper_path"

  if [ "$verbose" = true ]; then
    printf '  %s\n' "$helper"
  fi

  helper_count=$((helper_count + 1))
done

success "$menu_count desktop menus verified"
# Remove explicitly enumerated retired files in an owned runtime.
runtime_is_kimng ||
    die "refusing retired runtime cleanup in an unrecognized runtime"

for directory in "$RUNTIME/docs" "$RUNTIME/docs/images" \
    "$RUNTIME/docs/images/screenshots" "$RUNTIME/docs/reference"; do
    check_dir "$directory"
done

for relative in "${retired_runtime_files[@]}"; do
    check_file "$RUNTIME/$relative"
done

for relative in "${retired_runtime_files[@]}"; do
    if [ -f "$RUNTIME/$relative" ]; then
        rm -f -- "$RUNTIME/$relative"
        printf 'Removed retired runtime file: %s\n' "$relative"
    fi
done

success 'Offline User Guide installed'

# Record the actual installed runtime bytes.
temporary="$(mktemp "$RUNTIME/.kimng-manifest.tmp.XXXXXX")"

python3 -B - \
    "$SOURCE_DIR" "$RUNTIME" "$temporary" \
    "${runtime_files[@]}" <<'KIMNG_BUILD_MANIFEST'
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

source, runtime, destination = map(Path, sys.argv[1:4])


def git(*args):
    try:
        return subprocess.run(
            ["git", "-C", str(source), *args],
            capture_output=True,
            text=True,
            timeout=8,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


revision = git("rev-parse", "HEAD")

if revision and not re.fullmatch(r"[0-9a-f]{40,64}", revision):
    revision = None

changes = git("status", "--porcelain", "--untracked-files=normal")
files = {}

for name in sys.argv[4:]:
    path = runtime / name

    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"Missing or unsafe runtime file: {name}")

    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()

    info = path.stat()

    files[name] = {
        "sha256": digest,
        "size": info.st_size,
        "mode": info.st_mode & 0o777,
    }

manifest = {
    "schema": 1,
    "project": "KIMng",
    "release": "Unreleased",
    "revision": revision,
    "modified_checkout": bool(changes) if changes is not None else None,
    "installed_utc": datetime.now(timezone.utc).isoformat(),
    "build_sha256": hashlib.sha256(
        json.dumps(
            files,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest(),
    "files": files,
}

with destination.open("w", encoding="utf-8") as stream:
    json.dump(manifest, stream, indent=2, sort_keys=True)
    stream.write("\n")
    stream.flush()
    os.fsync(stream.fileno())
KIMNG_BUILD_MANIFEST

chmod 0644 -- "$temporary"
mv -f -- "$temporary" "$RUNTIME/.kimng-manifest"
temporary=''

success 'Installed build manifest recorded'

echo
separator
printf '%sKIMng INSTALLATION COMPLETE%s\n' \
  "$COLOR_GREEN" "$COLOR_RESET"
separator

echo
installation_table \
  "$runtime_new" \
  "$runtime_changed" \
  "$runtime_unchanged" \
  "$install_new" \
  "$install_changed" \
  "$install_unchanged"

total_new=$((runtime_new + install_new))
total_changed=$((runtime_changed + install_changed))

echo

if [ "$total_new" -eq 0 ] &&
   [ "$total_changed" -eq 0 ]; then
  success 'Managed runtime files and service menus are up to date'
else
  success 'Managed runtime files and service menus installed'
fi

printf '%-18s %s\n' 'Installed to:' "$PREFIX"

if [ "$verbose" = false ]; then
  echo 'Use --verbose for the complete installation report.'
fi

echo 'Restart Dolphin if the service menus have changed.'
show_art engage
