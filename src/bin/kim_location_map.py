"""Shared native map display / coordinate picker. No filenames reach this module.

Only visible tiles are requested, after the persistent online-map opt-in. Qt's
HTTP disk cache honours server expiry / validators; no prefetch or geocoding.
Software QPainter rendering needs neither OpenGL nor QtWebEngine.
"""
from kim_dialog_buttons import style_button, style_button_box
from collections import OrderedDict
import math
import json
import os
from pathlib import Path
import sys
import time
import weakref
from PySide6 import __version__ as PYSIDE_VERSION

from PySide6.QtCore import (QObject, QPointF, QRectF, QStandardPaths, Qt, QTimer,
                            QUrl, Signal, QLockFile, QLibraryInfo, qVersion, QBuffer, QByteArray, QIODevice)
from PySide6.QtGui import QFontDatabase, QIcon, QImageReader, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox,
    QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QToolButton, QVBoxLayout, QWidget, QSizePolicy)
from kim_location import coordinate
from kim_location_ui import distance, position_text
from kim_settings_dialog import config_path, load_settings, save_settings

try:
    from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkRequest, QNetworkReply, QSslSocket
    NETWORK_IMPORT_ERROR = ''
except (ImportError, OSError, RuntimeError) as exc:
    NETWORK_IMPORT_ERROR = f'{type(exc).__name__}: {exc}'

TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
USER_AGENT = b'KIMng-LocationTools/1.0 (+https://github.com/codesterribly/kim6)'
MAX_LATITUDE = 85.05112878
DEBUG_MAP = os.environ.get('KIM_LOCATION_DEBUG') == '1'
MAP_FAILURE_TEXT = "Map imagery couldn't be loaded."


def debug_map(event, **data):
    if DEBUG_MAP:
        print('KIMNG_MAP ' + json.dumps(dict(event=event, **data), ensure_ascii=False, default=str), file=sys.stderr, flush=True)


class TileResponseError(ValueError):
    """An expected response/network failure, distinct from a processing defect."""



def capability_problems():
    problems = []
    if NETWORK_IMPORT_ERROR:
        problems.append('QtNetwork is unavailable: ' + NETWORK_IMPORT_ERROR + '\n'
            'Kubuntu/Debian system Python: sudo apt install python3-pyside6.qtnetwork\n'
            'Pip-managed Python: use that interpreter with -m pip install --force-reinstall '
            f'PySide6-Essentials=={PYSIDE_VERSION} (matching the installed bindings).')
    elif not QSslSocket.supportsSsl():
        problems.append('QtNetwork has no working TLS backend. Repair the matching Qt Network / TLS runtime '
                        '(Kubuntu/Debian: sudo apt install --reinstall libqt6network6 ca-certificates; '
                        'pip-managed Python: reinstall matching PySide6-Essentials). Never disable certificate verification.')
    if not NETWORK_IMPORT_ERROR:
        for cls, member in ((QNetworkRequest, 'setTransferTimeout'), (QNetworkRequest, 'SameOriginRedirectPolicy'),
                            (QNetworkDiskCache, 'metaData'), (QNetworkReply, 'sslErrors')):
            if not hasattr(cls, member):
                problems.append(f'The installed QtNetwork API lacks {cls.__name__}.{member}. Repair matching PySide6 components.')
    if b'png' not in QImageReader.supportedImageFormats():
        problems.append('The Qt PNG image decoder is unavailable. Repair Qt Gui '
                        '(Kubuntu/Debian: sudo apt install --reinstall python3-pyside6.qtgui; '
                        'pip-managed Python: reinstall matching PySide6-Essentials).')
    platforms = [p.split(':')[0] for p in os.environ.get('QT_QPA_PLATFORM', '').split(';') if p]
    if not platforms: platforms = ['wayland', 'xcb'] if os.environ.get('WAYLAND_DISPLAY') else ['xcb']
    roots = [Path(QLibraryInfo.path(QLibraryInfo.PluginsPath)) / 'platforms']
    roots += [Path(p) for p in os.environ.get('QT_QPA_PLATFORM_PLUGIN_PATH', '').split(os.pathsep) if p]
    if not any(list(root.glob('libq' + platform + '*.so*')) for root in roots for platform in platforms):
        problems.append(f'Qt platform plugin files for {platforms!r} are missing. Repair the matching Qt Gui installation '
                        '(Kubuntu/Debian: sudo apt install --reinstall libqt6gui6; pip-managed Python: reinstall PySide6-Essentials). '
                        'Check QT_QPA_PLATFORM_PLUGIN_PATH for a stale override.')
    return problems


def check_graphical_session():
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY') or os.environ.get('QT_QPA_PLATFORM')):
        raise RuntimeError('No graphical display is configured. Launch from KDE, or establish SSH X11 forwarding '
                           'and a working DISPLAY / X authorization. Local module checks cannot validate a remote display.')


def world_point(position, zoom):
    lat, lon = position
    lat = max(-MAX_LATITUDE, min(MAX_LATITUDE, lat))
    scale = 256 * 2 ** zoom
    return QPointF((lon + 180) / 360 * scale,
                   (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * scale)


def geographic_point(point, zoom):
    scale = 256 * 2 ** zoom
    lon = (point.x() / scale * 360) % 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * max(0, min(scale, point.y())) / scale))))
    return [lat, lon]


def map_scale(latitude, zoom, units, maximum_pixels=110):
    """Return a conventional rounded distance and its actual pixel width.

    The scale describes ground distance at the map's center latitude.
    Measurement units follow the existing location preference.
    """
    metres_per_pixel = (
        math.cos(math.radians(latitude))
        * 2 * math.pi * 6378137
        / (256 * 2 ** zoom)
    )

    if metres_per_pixel <= 0 or maximum_pixels <= 0:
        return "", 0.0

    available = metres_per_pixel * maximum_pixels

    if units == "imperial":
        if available >= 1609.344:
            divisor = 1609.344
            suffix = "mi"
        else:
            divisor = .3048
            suffix = "ft"
    else:
        if available >= 1000:
            divisor = 1000
            suffix = "km"
        else:
            divisor = 1
            suffix = "m"

    limit = available / divisor

    exponent = math.floor(math.log10(limit))
    magnitude = 10 ** exponent

    rounded = max(
        multiplier * magnitude
        for multiplier in (1, 2, 5)
        if multiplier * magnitude <= limit
    )

    pixels = rounded * divisor / metres_per_pixel

    if rounded >= 1:
        label = f"{rounded:,.0f}"
    else:
        label = f"{rounded:.6f}".rstrip("0").rstrip(".")

    return f"{label} {suffix}", pixels


class TileStore(QObject):
    """One network manager/cache per process, shared by display and picker."""
    changed = Signal()
    preference_changed = Signal(bool)

    def __init__(self, parent, persistent=True):
        super().__init__(parent)
        self.persistent = persistent
        self.enabled = load_settings(config_path())['KIM_LOCATION_ONLINE_MAPS'] == 'yes'
        self.stored_enabled = self.enabled
        self.tiles = OrderedDict(); self.active = {}; self.failed = {}; self.diagnostics = OrderedDict(); self.painted = set()
        self.views = weakref.WeakKeyDictionary()
        self.network = None; self.lock = None; self.problem = ''; self.initialization_problem = ''
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(180)
        self.timer.timeout.connect(self.request_visible)
        self.preference_timer = QTimer(self); self.preference_timer.setInterval(2000)
        self.preference_timer.timeout.connect(self.reload_preference)
        if persistent: self.preference_timer.start()

    def initialize(self):
        if self.network or self.initialization_problem: return
        problems = capability_problems()
        if problems:
            self.initialization_problem = '\n'.join(problems)
            debug_map('unavailable', problems=problems); return
        try:
            if not self.persistent:
                self.network = QNetworkAccessManager(self)
                return
            root = Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation)) / 'location-tiles'
            root.mkdir(parents=True, exist_ok=True)
            self.lock = QLockFile(str(root / 'cache.lock'))
            if not self.lock.tryLock(0):
                # Another process owns the shared disk cache.
                # Keep the existing privacy preference and
                # bounded in-memory tile store, but do not
                # access or modify the other process's cache.
                self.lock = None
                self.network = QNetworkAccessManager(self)
                debug_map('initialized-memory-only',
                          reason='persistent tile cache is in use')
                return
            # Verify actual access, rather than relying on os.access().
            from tempfile import TemporaryFile
            with TemporaryFile(dir=root): pass
            self.network = QNetworkAccessManager(self)
            cache = QNetworkDiskCache(self.network)
            cache.setCacheDirectory(str(root)); cache.setMaximumCacheSize(128 * 1024 * 1024)
            self.network.setCache(cache)
            debug_map('initialized', cache=str(root), qt=qVersion(), pyside=PYSIDE_VERSION, tls_backend=QSslSocket.activeBackend())
        except Exception as exc:
            self.initialization_problem = 'Map cache / network initialization failed: ' + str(exc)
            debug_map('initialization-error', exception=repr(exc))
            if self.network: self.network.deleteLater()
            self.network = None
            if self.lock: self.lock.unlock(); self.lock = None

    def set_enabled(self, enabled):
        if not self.persistent:
            self.apply_enabled(enabled)
            return
        try:
            settings = load_settings(config_path()); settings['KIM_LOCATION_ONLINE_MAPS'] = 'yes' if enabled else 'no'
            save_settings(config_path(), settings)
            self.stored_enabled = enabled
        except (OSError, ValueError) as exc:
            QMessageBox.warning(None, 'Online map preference was not saved', str(exc) + '\nThe choice applies to this session.')
        self.apply_enabled(enabled)

    def reload_preference(self):
        try: enabled = load_settings(config_path())['KIM_LOCATION_ONLINE_MAPS'] == 'yes'
        except (OSError, ValueError) as exc:
            debug_map('settings-read-error', exception=repr(exc)); return
        if enabled != self.stored_enabled:
            self.stored_enabled = enabled; self.apply_enabled(enabled)

    def apply_enabled(self, enabled):
        self.enabled = enabled
        if not enabled:
            self.timer.stop()
            for reply, _ in list(self.active.values()): reply.abort()
        debug_map('online-preference', enabled=enabled)
        self.preference_changed.emit(enabled); self.changed.emit(); self.timer.start()

    def visible_keys(self):
        return set().union(*self.views.values()) if self.views else set()

    def update_view(self, view, keys):
        if self.views.get(view) != keys: debug_map('visible-tiles', tiles=sorted(keys), width=view.width(), height=view.height())
        self.views[view] = keys
        self.timer.start()

    def release(self, view):
        self.views.pop(view, None)
        # Stop requests for a hidden/closed map immediately.
        visible = self.visible_keys()
        for key, (reply, _) in list(self.active.items()):
            if key not in visible: reply.abort()

    def image(self, key):
        cached = self.tiles.get(key)
        if cached:
            self.tiles.move_to_end(key); return cached[0]
        return None

    def fresh(self, key):
        cached = self.tiles.get(key)
        return bool(cached and cached[1] > time.time())

    def request_visible(self):
        visible = self.visible_keys() if self.enabled else set()
        for key, (reply, _) in list(self.active.items()):
            if key not in visible: reply.abort()
        if not visible: return
        self.initialize()
        if not self.network or self.problem:
            self.changed.emit(); return
        needed = [key for key in sorted(visible) if not self.fresh(key) and key not in self.active and key not in self.failed]
        for key in needed[:max(0, 4 - len(self.active))]:
            try: self.start_request(key)
            except Exception as exc:
                self.problem = MAP_FAILURE_TEXT
                self.diagnostics[key] = dict(stage='request-initialization', failure_kind='application', exception=repr(exc))
                self.failed[key] = self.diagnostics[key]
                active = self.active.pop(key, None)
                if active:
                    active[0].abort(); active[0].deleteLater()
                debug_map('request-exception', tile=key, exception=repr(exc))
                break
        self.changed.emit()

    def start_request(self, key):
        z, x, y = key
        request = QNetworkRequest(QUrl(TILE_URL.format(z=z, x=x, y=y)))
        request.setRawHeader(b'User-Agent', USER_AGENT)
        request.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.SameOriginRedirectPolicy)
        request.setTransferTimeout(15000)
        debug_map('request', tile=key, url=request.url().toString(), user_agent=USER_AGENT.decode(), cache='PreferCache')
        reply = self.network.get(request)
        self.active[key] = (reply, bytearray())
        reply.setReadBufferSize(512 * 1024)
        reply.readyRead.connect(lambda k=key: self.collect(k))
        reply.sslErrors.connect(lambda errors, k=key: self.ssl_errors(k, errors))
        reply.finished.connect(lambda k=key: self.finished(k))

    def ssl_errors(self, key, errors):
        if key in self.active:
            self.active[key][0].setProperty('kim_tls_error', '; '.join(error.errorString() for error in errors))

    def collect(self, key):
        if key not in self.active: return
        reply, data = self.active[key]; data.extend(bytes(reply.readAll()))
        if len(data) > 1024 * 1024 and not reply.property('kim_abort_reason'):
            reply.setProperty('kim_abort_reason', 'Tile response exceeded the 1 MiB safety limit.')
            if not reply.isFinished(): reply.abort()

    def finished(self, key):
        if key not in self.active: return
        reply = self.active[key][0]
        record = dict(tile=key, url=reply.url().toString(), stage='response')
        try:
            self.collect(key)
            reply, data = self.active.pop(key)
            status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
            record.update(http=status, qt_error=str(reply.error()), error_string=reply.errorString(),
                          network_error=reply.error() != QNetworkReply.NoError,
                          tls=reply.property('kim_tls_error') or '', bytes=len(data),
                          from_cache=reply.attribute(QNetworkRequest.SourceIsFromCacheAttribute), signature=bytes(data[:16]).hex(),
                          redirect=reply.attribute(QNetworkRequest.RedirectionTargetAttribute),
                          abort_reason=reply.property('kim_abort_reason') or '')
            if reply.error() == QNetworkReply.OperationCanceledError and not record['abort_reason']:
                record['stage'] = 'canceled'; return
            if not self.enabled or key not in self.visible_keys():
                record['stage'] = 'no-longer-visible'; return
            if record['abort_reason']: raise TileResponseError(record['abort_reason'])
            if reply.error() != QNetworkReply.NoError: raise TileResponseError(reply.errorString())
            record['stage'] = 'response-headers'
            record.update(content_type=bytes(reply.rawHeader('Content-Type')).decode('latin-1'),
                          cache_control=bytes(reply.rawHeader('Cache-Control')).decode('latin-1'),
                          expires_header=bytes(reply.rawHeader('Expires')).decode('latin-1'),
                          etag=bytes(reply.rawHeader('ETag')).decode('latin-1'))
            if status not in (200, 304): raise TileResponseError('Unexpected HTTP response: ' + str(status))
            record['stage'] = 'png-validation'
            if not (len(data) >= 24 and data[:8] == b'\x89PNG\r\n\x1a\n' and data[12:16] == b'IHDR' and
                    int.from_bytes(data[16:20], 'big') == 256 and int.from_bytes(data[20:24], 'big') == 256):
                raise TileResponseError('Expected a 256 × 256 PNG tile; received a different response.')
            record['stage'] = 'decode'
            buffer = QBuffer(); buffer.setData(QByteArray(bytes(data))); buffer.open(QIODevice.ReadOnly)
            reader = QImageReader(buffer, b'PNG'); image = reader.read()
            if image.isNull(): raise TileResponseError('PNG decoding failed: ' + reader.errorString())
            cache = self.network.cache()
            expires = cache.metaData(reply.url()).expirationDate().toSecsSinceEpoch() if cache else 0
            record.update(stage='decoded', width=image.width(), height=image.height(), expires=expires)
            self.tiles[key] = (QPixmap.fromImage(image), expires if expires > time.time() else time.time() + 30)
            while len(self.tiles) > 96:
                evicted, _ = self.tiles.popitem(last=False); self.painted.discard(evicted)
            self.failed.pop(key, None)
        except Exception as exc:
            record['exception'] = f'{type(exc).__name__}: {exc}'
            record['failure_kind'] = ('http' if record.get('http') not in (None, 200, 304) else
                                      'network' if record.get('network_error') and not record.get('abort_reason') else
                                      'response') if isinstance(exc, TileResponseError) else 'application'
            if isinstance(exc, TileResponseError) and record['stage'] in ('png-validation', 'decode'):
                try:
                    cache = self.network.cache() if self.network else None
                    if cache: record['invalid_cached_response_removed'] = cache.remove(reply.url())
                except Exception as cache_exc: record['cache_error'] = repr(cache_exc)
            self.failed[key] = record
            if len(self.failed) > 128: self.failed.pop(next(iter(self.failed)))
            if record['failure_kind'] == 'application' or record.get('http') in (403, 429) or record.get('http') is None:
                self.problem = MAP_FAILURE_TEXT
        finally:
            self.active.pop(key, None)
            self.diagnostics[key] = record
            while len(self.diagnostics) > 32: self.diagnostics.popitem(last=False)
            debug_map('reply', **record)
            reply.deleteLater(); self.changed.emit(); self.timer.start()

    def retry(self):
        self.failed.clear(); self.problem = ''; self.painted.clear()
        if not self.network: self.initialization_problem = ''
        self.timer.start(); self.changed.emit()


_store = None


def tile_store():
    global _store
    if _store is None: _store = TileStore(QApplication.instance())
    return _store


class TileMap(QWidget):
    reduction_area = None

    position_changed = Signal(object)

    def __init__(self, parent=None, interactive=False, units='metric', persistent=True):
        super().__init__(parent)
        self.interactive = interactive; self.units = units; self.zoom = 13
        self.selection_available = True
        self.selected = None; self.centre = world_point([0, 0], self.zoom)
        self.empty_text = 'No camera coordinates recorded'; self.drag_origin = None; self.dragged = False
        self.store = tile_store() if persistent else TileStore(self, persistent=False)
        self.store.changed.connect(self.map_changed)
        self.setMinimumSize(0, 110); self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus); self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleName('Location map. Arrow keys pan; plus and minus zoom.' + (' Space selects the center.' if interactive else ''))
        self.fetch_timer = QTimer(self); self.fetch_timer.setSingleShot(True); self.fetch_timer.setInterval(180)
        self.fetch_timer.timeout.connect(self.publish_view)
        if interactive: self.zoom = 2; self.centre = world_point([0, 0], self.zoom)

    def set_interactive(self, enabled):
        enabled = bool(enabled)

        if enabled == self.interactive:
            return

        self.interactive = enabled

        self.setAccessibleName(
            'Location map. Arrow keys pan; plus and minus zoom.'
            + (' Space selects the center.' if enabled else '')
        )

        self.update()
        self.fetch_timer.start()

    def set_position(self, position, empty_text='No camera coordinates recorded'):
        value = None if position is None else [coordinate(position[0], None, True), coordinate(position[1], None, False)]
        if value != self.selected:
            # Ignore insignificant coordinate serialization differences.
            # GPS drafts store decimal text at twelve decimal places.
            if (
                self.interactive
                and value is not None
                and self.selected is not None
                and all(
                    abs(a - b) <= 1e-10
                    for a, b in zip(value, self.selected)
                )
            ):
                value = self.selected

            if value != self.selected:
                self.store.release(self)
                self.selected = value
                if value is not None:
                    if not self.interactive:
                        self.zoom = 13

                    self.centre = world_point(value, self.zoom)
            debug_map('position', coordinates=value, zoom=self.zoom, projected_center=[self.centre.x(), self.centre.y()])
        self.empty_text = empty_text; self.update(); self.fetch_timer.start()
        if value is None and not self.interactive: self.store.release(self)

    def tile_rectangles(self):
        origin = self.centre - QPointF(self.width() / 2, self.height() / 2)
        n = 2 ** self.zoom
        for x in range(math.floor(origin.x() / 256), math.floor((origin.x() + self.width()) / 256) + 1):
            for y in range(max(0, math.floor(origin.y() / 256)), min(n - 1, math.floor((origin.y() + self.height()) / 256)) + 1):
                yield (self.zoom, x % n, y), QRectF(x * 256 - origin.x(), y * 256 - origin.y(), 256, 256)

    def covered(self):
        return self.selected is None or abs(self.selected[0]) <= MAX_LATITUDE

    def has_map_content(self):
        return self.interactive or self.selected is not None

    def publish_view(self):
        active = self.isVisible() and self.covered() and self.has_map_content()
        self.store.update_view(self, {key for key, _ in self.tile_rectangles()} if active else set())

    def map_changed(self):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self); palette = self.palette()
        painter.fillRect(self.rect(), palette.brush(QPalette.Base))
        if not self.has_map_content():
            painter.setPen(palette.color(QPalette.Text)); painter.drawText(self.rect().adjusted(16, 16, -16, -16), Qt.AlignCenter | Qt.TextWordWrap, self.empty_text); return
        if not self.covered():
            painter.setPen(palette.color(QPalette.Text)); painter.drawText(self.rect().adjusted(16, 16, -16, -16), Qt.AlignCenter | Qt.TextWordWrap,
                'This latitude is outside the map’s coverage (±85.0511°).\nThe camera coordinates remain valid; use the coordinate readout.'); return
        for key, rect in self.tile_rectangles():
            image = self.store.image(key) if self.store.enabled else None
            if image is not None:
                painter.drawPixmap(rect, image, QRectF(0, 0, 256, 256))
                if key not in self.store.painted:
                    self.store.painted.add(key); debug_map('painted', tile=key, width=self.width(), height=self.height(), dpr=self.devicePixelRatioF())
            else:
                painter.setPen(palette.color(QPalette.Midlight)); painter.drawRect(rect)
        if self.reduction_area and self.selected is not None:
            original, (south, west, north, east) = self.reduction_area
            scale = 256 * 2 ** self.zoom
            origin = world_point(self.selected, self.zoom)
            dx = (origin.x() - self.centre.x() + scale/2) % scale - scale/2
            offset = QPointF(self.width()/2 + dx - origin.x(),
                             self.height()/2 - self.centre.y())
            rect = QRectF(world_point((north, west), self.zoom) + offset,
                          world_point((south, east), self.zoom) + offset)
            painter.save()
            accent = palette.color(QPalette.Highlight)
            painter.setPen(QPen(accent, 2))
            accent.setAlpha(45)
            painter.setBrush(accent)
            painter.drawRect(rect.normalized())
            painter.setRenderHint(QPainter.Antialiasing)
            marker = world_point(original, self.zoom) + offset
            if marker.x() - rect.center().x() > scale/2:
                marker.setX(marker.x() - scale)
            elif marker.x() - rect.center().x() < -scale/2:
                marker.setX(marker.x() + scale)
            painter.setBrush(palette.brush(QPalette.Base))
            painter.setPen(QPen(palette.color(QPalette.Text), 2))
            painter.drawRect(QRectF(marker.x()-5, marker.y()-5, 10, 10))
            painter.restore()
        if self.selected is not None:
            point = world_point(self.selected, self.zoom); scale = 256 * 2 ** self.zoom
            dx = (point.x() - self.centre.x() + scale / 2) % scale - scale / 2
            point = QPointF(self.width() / 2 + dx, self.height() / 2 + point.y() - self.centre.y())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(palette.color(QPalette.Text), 4)); painter.setBrush(palette.brush(QPalette.Base)); painter.drawEllipse(point, 10, 10)
            painter.setPen(QPen(palette.color(QPalette.Highlight), 3)); painter.drawEllipse(point, 7, 7)
            painter.drawLine(point + QPointF(-16, 0), point + QPointF(16, 0)); painter.drawLine(point + QPointF(0, -16), point + QPointF(0, 16))
        if self.interactive:
            # The map center is a navigation guide, not the
            # selected GPS point. Assignment requires an explicit action.
            painter.setRenderHint(QPainter.Antialiasing)
            center = QPointF(
                self.width() / 2,
                self.height() / 2,
            )

            painter.setBrush(Qt.NoBrush)

            # Light outline keeps the reticle visible over maps.
            painter.setPen(
                QPen(palette.color(QPalette.Base), 5)
            )
            painter.drawLine(
                center + QPointF(-13, 0),
                center + QPointF(13, 0),
            )
            painter.drawLine(
                center + QPointF(0, -13),
                center + QPointF(0, 13),
            )

            painter.setPen(
                QPen(palette.color(QPalette.Text), 2)
            )
            painter.drawLine(
                center + QPointF(-13, 0),
                center + QPointF(13, 0),
            )
            painter.drawLine(
                center + QPointF(0, -13),
                center + QPointF(0, 13),
            )
            painter.drawEllipse(center, 5, 5)

        self.paint_overlay(painter)

        self.paint_scale(painter)

    def paint_scale(self, painter):
        latitude = geographic_point(
            self.centre, self.zoom
        )[0]

        maximum = min(
            110, max(1, self.width() - 36)
        )

        label, pixels = map_scale(
            latitude, self.zoom, self.units, maximum
        )

        if not label:
            return

        palette = self.palette()
        metrics = self.fontMetrics()

        box = QRectF(
            6,
            self.height() - 36,
            min(
                self.width() - 12,
                max(
                    pixels + 16,
                    metrics.horizontalAdvance(label) + 16,
                ),
            ),
            30,
        )

        painter.save()

        painter.fillRect(
            box, palette.brush(QPalette.Base)
        )
        painter.setPen(palette.color(QPalette.Text))

        painter.drawText(
            box.adjusted(8, 0, -4, -7),
            Qt.AlignLeft | Qt.AlignVCenter,
            label,
        )

        y = self.height() - 12

        painter.drawLine(
            QPointF(14, y),
            QPointF(14 + pixels, y),
        )

        for x in (14, 14 + pixels):
            painter.drawLine(
                QPointF(x, y - 3),
                QPointF(x, y + 2),
            )

        painter.restore()

    def paint_overlay(self, painter):
        """Specialized read-only overlays may extend the shared canvas."""

    def resizeEvent(self, event):
        if hasattr(self, 'fetch_timer'): self.fetch_timer.start()
        super().resizeEvent(event)

    def showEvent(self, event):
        super().showEvent(event); self.fetch_timer.start()

    def hideEvent(self, event):
        self.fetch_timer.stop(); self.store.release(self); super().hideEvent(event)

    def zoom_by(self, delta, anchor=None):
        zoom = max(1, min(19, self.zoom + delta))
        if zoom == self.zoom: return
        offset = (anchor if anchor is not None else QPointF(self.width()/2, self.height()/2)) - QPointF(self.width()/2, self.height()/2)
        self.centre = (self.centre + offset) * 2 ** (zoom - self.zoom) - offset
        self.zoom = zoom; self.reposition()

    def reposition(self):
        scale = 256 * 2 ** self.zoom

        self.centre.setX(self.centre.x() % scale)

        if self.interactive:
            # Preserve unrestricted GPS assignment navigation.
            minimum, maximum = 0, scale
        elif self.height() >= scale:
            minimum = maximum = scale / 2
        else:
            minimum = self.height() / 2
            maximum = scale - minimum

        self.centre.setY(
            max(minimum, min(maximum, self.centre.y()))
        )

        self.update()
        self.fetch_timer.start()

    def wheelEvent(self, event):
        if event.angleDelta().y(): self.zoom_by(1 if event.angleDelta().y() > 0 else -1, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setFocus(); self.drag_origin = event.position(); self.last_drag = event.position(); self.dragged = False
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None:
            if (event.position() - self.drag_origin).manhattanLength() > QApplication.startDragDistance(): self.dragged = True
            if self.dragged: self.centre -= event.position() - self.last_drag; self.reposition()
            self.last_drag = event.position()

    def select_at(self, point):
        if not self.interactive or not self.selection_available:
            return
        self.selected = geographic_point(self.centre + point - QPointF(self.width()/2, self.height()/2), self.zoom)
        self.position_changed.emit(list(self.selected)); self.update(); self.fetch_timer.start()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drag_origin is not None:
            if not self.dragged and self.interactive:
                # Navigation only. Never assign coordinates here.
                self.centre += (
                    event.position()
                    - QPointF(self.width()/2, self.height()/2)
                )
                self.reposition()

            self.drag_origin = None
            self.setCursor(Qt.OpenHandCursor)
            self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            # Suppress the release following a double-click.
            self.drag_origin = None
            self.dragged = False
            self.setCursor(Qt.OpenHandCursor)
            self.zoom_by(1, event.position())
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def select_center(self):
        if self.interactive:
            self.select_at(
                QPointF(self.width()/2, self.height()/2)
            )

    def keyPressEvent(self, event):
        directions = {Qt.Key_Left: (-80, 0), Qt.Key_Right: (80, 0), Qt.Key_Up: (0, -80), Qt.Key_Down: (0, 80)}
        if event.key() in directions:
            x, y = directions[event.key()]; self.centre += QPointF(x, y); self.reposition()
        elif event.key() in (Qt.Key_Plus, Qt.Key_Equal): self.zoom_by(1)
        elif event.key() == Qt.Key_Minus: self.zoom_by(-1)
        elif event.key() == Qt.Key_Space and self.interactive: self.select_center()
        else: super().keyPressEvent(event)

    def stop_requests(self):
        self.fetch_timer.stop(); self.store.release(self)


class LocationMap(QWidget):
    position_changed = Signal(object)
    canvas_type = TileMap

    def __init__(self, parent=None, interactive=False, units='metric', persistent=True, compact=False):
        super().__init__(parent)
        self.compact = compact
        outer_layout = QVBoxLayout(self); outer_layout.setContentsMargins(0, 0, 0, 0)
        self.online = QPushButton('Enable Maps')
        self.online.setCheckable(False); self.online.setAutoDefault(False)
        self.online.setToolTip('Enable online maps and save this preference in KIMng Settings. Visible map areas are requested from OpenStreetMap; image names stay local.')
        if not persistent:
            self.online.setText('Enable Maps for this session')
            self.online.setToolTip('Request visible OpenStreetMap areas for this dialog only. No map preference or disk cache is saved; image names stay local.')
        map_area = QWidget(); layout = QVBoxLayout(map_area); layout.setContentsMargins(0, 0, 0, 0)
        self.canvas = self.canvas_type(
            self, interactive, units, persistent=persistent
        )
        self.canvas_minimum = self.canvas.minimumHeight()
        self.content_splitter = QSplitter(Qt.Vertical); self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.content_splitter.setMinimumSize(0, self.canvas_minimum)
        layout.addWidget(self.canvas, 1); self.content_splitter.addWidget(map_area)
        self.technical_panel = QWidget(); technical_layout = QVBoxLayout(self.technical_panel)
        technical_layout.setContentsMargins(0, 0, 0, 0)
        copy_row = QHBoxLayout(); copy_row.addStretch()
        self.copy_details = QPushButton('Copy Details'); self.copy_details.setAutoDefault(False)
        self.copy_details.clicked.connect(self.copy_technical_details); copy_row.addWidget(self.copy_details)
        technical_layout.addLayout(copy_row)
        self.technical_text = QPlainTextEdit(); self.technical_text.setReadOnly(True)
        self.technical_text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.technical_text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.technical_text.setMinimumSize(0, 0); self.technical_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.technical_text.setAccessibleName('Map technical details')
        technical_layout.addWidget(self.technical_text, 1)
        self.content_splitter.addWidget(self.technical_panel); self.technical_panel.hide()
        outer_layout.addWidget(self.content_splitter, 1)
        self.store = self.canvas.store
        self.online.setVisible(not self.store.enabled); self.online.clicked.connect(lambda: self.store.set_enabled(True))
        self.store.preference_changed.connect(self.sync_preference); self.store.changed.connect(self.update_status)
        from PySide6.QtGui import QPalette

        credit = QLabel()

        def update_attribution():
            color = credit.palette().color(
                QPalette.WindowText
            ).name()

            credit.setText(
                f'© <a style="text-decoration: none; color: {color};" '
                'href="https://www.openstreetmap.org/copyright">'
                'OpenStreetMap contributors</a>'
            )

        update_attribution()
        # The active application palette supplies the
        # attribution foreground when the map is constructed.
        credit.setOpenExternalLinks(True)
        credit.setToolTip(
            'OpenStreetMap map data attribution and copyright'
        )
        row = QHBoxLayout()
        row.setSpacing(4)
        self.zoom_buttons = []

        for label, delta, accessible in (('+', 1, 'Zoom In'), ('−', -1, 'Zoom Out')):
            button = QToolButton(); button.setText(label); button.setAccessibleName(accessible); button.setToolTip(accessible)
            button.setFocusPolicy(Qt.StrongFocus)
            button.clicked.connect(lambda checked=False, d=delta: self.canvas.zoom_by(d)); row.addWidget(button)
            self.zoom_buttons.append(button)
        centre = QPushButton(QIcon.fromTheme('mark-location'), 'Center'); centre.setAutoDefault(False)
        centre.clicked.connect(self.recenter); row.addWidget(centre)
        retry = QPushButton('Retry'); retry.setAutoDefault(False); retry.clicked.connect(self.store.retry); row.addWidget(retry)
        self.retry_button = retry
        self.center_button = centre

        self.set_gps_point = QPushButton(
            QIcon.fromTheme('mark-location'),
            'Set GPS point',
        )
        self.set_gps_point.setAutoDefault(False)
        self.set_gps_point.setToolTip(
            'Assign the coordinates under the center crosshair. '
            'The image is not modified until changes are reviewed and applied.'
        )
        self.set_gps_point.clicked.connect(
            self.canvas.select_center
        )
        row.addWidget(self.set_gps_point)
        self.set_gps_point.setVisible(interactive)

        if self.compact:
            centre.hide()
            retry.hide()
        row.addWidget(self.online)
        row.addStretch()
        row.addWidget(credit)
        layout.addLayout(row)
        self.status = QLabel(); self.status.setWordWrap(True); self.status.setTextFormat(Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred); layout.addWidget(self.status)
        self.technical_toggle = QToolButton(); self.technical_toggle.setText('Technical details')
        self.technical_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.technical_toggle.setCheckable(True); self.technical_toggle.setArrowType(Qt.RightArrow)
        self.technical_toggle.setAccessibleName('Expand map technical details')
        self.technical_toggle.toggled.connect(self.toggle_technical_details)
        self.technical_toggle.hide(); layout.addWidget(self.technical_toggle)
        self.canvas.position_changed.connect(self.position_changed)
        self.update_status()

    def set_position(self, position, empty_text='No camera coordinates recorded'):
        self.canvas.set_position(position, empty_text); self.update_status()

    def set_units(self, units):
        self.canvas.units = units; self.canvas.update()

    def sync_preference(self, enabled):
        self.online.setVisible(not enabled)
        self.canvas.publish_view(); self.update_status()

    def can_recenter(self):
        return self.canvas.selected is not None

    def recenter(self):
        if self.canvas.selected is not None:
            self.canvas.centre = world_point(self.canvas.selected, self.canvas.zoom); self.canvas.reposition()

    def update_status(self):
        visible = {key for key, _ in self.canvas.tile_rectangles()}
        failures = [record for key, record in self.store.failed.items() if key in visible]
        if self.store.problem and not failures and self.store.failed:
            failures = [next(reversed(self.store.failed.values()))]
        has_position = self.canvas.has_map_content()
        has_failure = bool(has_position and self.store.enabled and
                           (self.store.initialization_problem or self.store.problem or failures))
        if not has_position: text = self.canvas.empty_text
        elif not self.store.enabled:
            text = ('Online maps are off in KIMng Settings. The coordinate marker remains available.' if self.store.persistent else
                    'Set GPS point assigns the center coordinates. Enable maps for geographic imagery in this session; no settings or disk cache are saved.')
        elif has_failure: text = MAP_FAILURE_TEXT
        elif self.store.active: text = 'Loading geographic imagery…'
        elif self.canvas.interactive:
            text = (
                'Drag or click to position the crosshair. '
                'Double-click to zoom. Set GPS point or press Space to assign.'
            )
        else: text = ''
        for button in self.zoom_buttons:
            button.setEnabled(has_position)

        self.center_button.setEnabled(
            self.can_recenter()
        )

        self.set_gps_point.setVisible(
            self.canvas.interactive and not self.compact
        )
        self.set_gps_point.setEnabled(
            self.canvas.interactive
            and self.canvas.selection_available
        )

        self.retry_button.setEnabled(has_failure)

        # The empty canvas already explains the missing GPS
        # position. Do not repeat that explanation below it.
        if not has_position:
            text = ''

        if self.canvas.interactive:
            # Loading and ready messages must occupy the same space.
            # Otherwise the map canvas changes height during tile updates.
            if not has_failure:
                text = (
                    'Drag to pan. Double-click to zoom. '
                    'Set GPS point or press Space to assign.'
                )

            lines = 3
            height = self.status.fontMetrics().lineSpacing() * lines
            self.status.setMinimumHeight(height)
            self.status.setMaximumHeight(height)
        elif has_position and not self.compact:
            height = self.status.fontMetrics().lineSpacing() * 2
            self.status.setMinimumHeight(height)
            self.status.setMaximumHeight(height)
        else:
            self.status.setMinimumHeight(0)
            self.status.setMaximumHeight(16777215)

        self.status.setText(text); self.status.setToolTip(text)
        self.status.setVisible(bool(text))

        if self.compact:
            self.status.setVisible(has_failure)
            self.retry_button.setVisible(has_failure)
        self.technical_toggle.setVisible(has_failure)
        if has_failure:
            detail = self.store.initialization_problem or (json.dumps(failures[-1], indent=2, ensure_ascii=False, default=str) if failures else self.store.problem)
            if self.technical_text.toPlainText() != detail: self.technical_text.setPlainText(detail)
        else:
            self.technical_toggle.setChecked(False); self.technical_text.clear()

    def toggle_technical_details(self, expanded):
        self.technical_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        # Reallocate the existing map viewport; never adjust the dialog's size.
        self.canvas.setMinimumHeight(min(self.canvas_minimum, self.fontMetrics().lineSpacing()*2) if expanded else self.canvas_minimum)
        self.technical_panel.setVisible(expanded)
        if expanded:
            height = max(1, self.content_splitter.height())
            self.content_splitter.setSizes([height*2//3, height-height*2//3])

    def copy_technical_details(self):
        QApplication.clipboard().setText(self.technical_text.toPlainText())

    def stop_requests(self): self.canvas.stop_requests()


def choose_location(parent, initial=None, units='metric'):
    """Selection changes proposed input only; publication still requires approval."""
    try:
        if initial is not None: initial = [coordinate(initial[0], None, True), coordinate(initial[1], None, False)]
        dialog = QDialog(parent); dialog.setWindowTitle('Choose an image location')
        available = dialog.screen().availableGeometry()
        dialog.resize(min(800, available.width()*9//10), min(680, available.height()*9//10))
        layout = QVBoxLayout(dialog)
        help_label = QLabel(
            'Navigate to the desired location using the center crosshair. '
            'Drag to pan or double-click to zoom. '
            'Click Set GPS point or press Space to assign the location.'
        )
        help_label.setWordWrap(True); layout.addWidget(help_label)
        map_view = LocationMap(dialog, interactive=True, units=units); layout.addWidget(map_view, 1)
        if initial is not None: map_view.canvas.zoom = 13
        map_view.set_position(initial)
        readout = QLabel(); readout.setWordWrap(True); readout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(readout)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        style_button_box(buttons)
        use = buttons.button(QDialogButtonBox.Ok); use.setText('Use this location'); use.setAutoDefault(False)
        buttons.button(QDialogButtonBox.Cancel).setAutoDefault(False)
        def update_selection(position):
            use.setEnabled(position is not None)
            readout.setText('Selected: ' + position_text(position) if position is not None else 'No location selected.')
        map_view.position_changed.connect(update_selection); update_selection(initial)
        buttons.accepted.connect(dialog.accept); buttons.rejected.connect(dialog.reject); layout.addWidget(buttons)
        try: accepted = dialog.exec() == QDialog.Accepted
        finally: map_view.stop_requests()
        selected = list(map_view.canvas.selected) if accepted and map_view.canvas.selected is not None else None
        dialog.deleteLater(); return selected
    except Exception as exc:
        debug_map('initialization-error', exception=repr(exc))
        QMessageBox.warning(parent, 'Map picker could not open',
            f'{type(exc).__name__}: {exc}\nUse a reference image or enter coordinates. '
            'For a remote session, check DISPLAY / WAYLAND_DISPLAY and Qt platform-plugin diagnostics in the launch terminal.')
        return None


if __name__ == '__main__' and sys.argv[1:] == ['--check']:
    import PySide6
    print(f'Python: {sys.executable}; PySide6: {PySide6.__version__}; Qt: {qVersion()}')
    print('Display variables: DISPLAY=' + ('set' if os.environ.get('DISPLAY') else 'unset') +
          ', WAYLAND_DISPLAY=' + ('set' if os.environ.get('WAYLAND_DISPLAY') else 'unset') +
          '; platform choice: ' + (os.environ.get('QT_QPA_PLATFORM') or 'automatic'))
    problems = capability_problems()
    if problems:
        print('\n'.join(problems), file=sys.stderr); raise SystemExit(1)
    print('Local map modules, TLS backend, PNG decoder and platform plugin files available. No plugin initialization, display or network connection tested.')
