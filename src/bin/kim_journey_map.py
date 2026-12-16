"""Multi-image overlays on the existing protected LocationMap infrastructure."""

from bisect import bisect_left, bisect_right
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QToolTip

from PySide6.QtCore import QLineF
from kim_journey import (
    cluster_projected_points,
    qualified_camera_direction,
)
from kim_location_map import (
    LocationMap,
    TileMap,
    world_point,
    geographic_point,
)


class ProjectedPointIndex:
    """Index normalized map coordinates once per collection filter.

    Viewport changes use longitude interval lookup followed by
    latitude filtering. Tile arrivals do not rebuild this index.
    """

    def __init__(self, points):
        self.entries = sorted(
            (
                point.x() % 256,
                point.y(),
                path,
            )
            for path, position in points
            for point in (world_point(position, 0),)
        )

        self.x_values = [
            entry[0] for entry in self.entries
        ]

    def visible(self, centre, zoom, width, height, margin=44):
        factor = 2 ** zoom
        world = 256 * factor

        centre_x = centre.x() % world
        centre_y = centre.y()

        left = (centre_x - width / 2 - margin) / factor
        right = (centre_x + width / 2 + margin) / factor

        top = (centre_y - height / 2 - margin) / factor
        bottom = (centre_y + height / 2 + margin) / factor

        if right - left >= 256:
            ranges = [(0, 256)]
        elif left < 0:
            ranges = [(0, right), (left + 256, 256)]
        elif right >= 256:
            ranges = [(left, 256), (0, right - 256)]
        else:
            ranges = [(left, right)]

        for low, high in ranges:
            start = bisect_left(self.x_values, low)
            stop = bisect_right(self.x_values, high)

            for index in range(start, stop):
                x, y, path = self.entries[index]

                if not top <= y <= bottom:
                    continue

                dx = (
                    (x * factor - centre_x + world / 2)
                    % world - world / 2
                )

                yield (
                    path,
                    width / 2 + dx,
                    height / 2 + y * factor - centre_y,
                )



class ProjectedRoute:
    """Immutable projected route edges with bounded spatial blocks.

    Projection is independent of zoom and viewport. Each edge
    retains its original connectivity and shortest wrapped longitude
    displacement. Spatial blocks reject offscreen work without
    reconstructing geographic geometry.
    """

    BLOCK_SIZE = 128
    WORLD = 256.0

    def __init__(self, edges=()):
        from kim_process import checkpoint

        blocks = []
        block = []

        for first, second in edges:
            checkpoint()

            if (
                abs(first[0]) > 85.0511287798066
                or abs(second[0]) > 85.0511287798066
            ):
                continue

            a = world_point(first, 0)
            b = world_point(second, 0)

            ax = a.x() % self.WORLD
            ay = a.y()

            bx = ax + (
                (b.x() - ax + self.WORLD / 2)
                % self.WORLD - self.WORLD / 2
            )

            by = b.y()

            block.append((ax, ay, bx, by))

            if len(block) == self.BLOCK_SIZE:
                blocks.append(self.make_block(block))
                block = []

        if block:
            blocks.append(self.make_block(block))

        self.blocks = tuple(blocks)

    @staticmethod
    def make_block(edges):
        return (
            min(min(a, c) for a, b, c, d in edges),
            min(min(b, d) for a, b, c, d in edges),
            max(max(a, c) for a, b, c, d in edges),
            max(max(b, d) for a, b, c, d in edges),
            tuple(edges),
        )

    @classmethod
    def from_segments(cls, segments):
        return cls(
            (first, second)
            for _, points in segments
            for first, second in zip(points, points[1:])
        )

    def visible(
        self, centre, zoom, width, height, *,
        deduplicate=False,
    ):
        factor = float(2 ** zoom)

        cx = centre.x() / factor
        cy = centre.y() / factor

        left = cx - (width / 2 + 3) / factor
        right = cx + (width / 2 + 3) / factor
        top = cy - (height / 2 + 3) / factor
        bottom = cy + (height / 2 + 3) / factor

        x_offset = width / 2 - centre.x()
        y_offset = height / 2 - centre.y()

        result = []
        seen = set()

        # Match the established single-copy marker convention.
        # Candidate blocks may intersect the viewport across
        # either wrapped edge of the world.
        for xmin, ymin, xmax, ymax, edges in self.blocks:
            if ymax < top or ymin > bottom:
                continue

            if not any(
                xmax + offset >= left
                and xmin + offset <= right
                for offset in (-256.0, 0.0, 256.0)
            ):
                continue

            for ax, ay, bx, by in edges:
                if max(ay, by) < top or min(ay, by) > bottom:
                    continue

                shift = (
                    (ax - cx + 128.0) % 256.0
                    - 128.0 + cx - ax
                )

                a = ax + shift
                b = bx + shift

                if max(a, b) < left or min(a, b) > right:
                    continue

                x1 = a * factor + x_offset
                y1 = ay * factor + y_offset
                x2 = b * factor + x_offset
                y2 = by * factor + y_offset

                if deduplicate:
                    key = (
                        round(x1), round(y1),
                        round(x2), round(y2),
                    )

                    if key[:2] == key[2:] or key in seen:
                        continue

                    seen.add(key)

                result.append(QLineF(x1, y1, x2, y2))

        return tuple(result)


class JourneyCanvas(TileMap):
    """Read-only clustered image markers using the shared map engine."""

    images_selected = Signal(object)

    def __init__(
        self, parent=None, interactive=False,
        units="metric", persistent=True,
    ):
        super().__init__(
            parent, False, units, persistent=persistent
        )

        self.journey = None
        self.paths = ()
        self.point_index = ProjectedPointIndex(())
        self.edges = ()
        self.highlighted = set()
        self.highlighted_clusters = set()
        self.clusters = ()
        self.show_connections = False

        self.marker_style = "previews"
        self.thumbnail_lookup = None
        self.thumbnail_schedule = None
        self.thumbnail_cluster_limit = 24
        self.thumbnail_paths = ()
        self.thumbnail_path_set = set()
        self.tooltip_cache = {}

        self.overlay_key = None
        self.connection_key = None
        self.visible_connections = ()
        self.connection_route = ProjectedRoute()
        self.connection_route_edges = None
        self.track_segments = ()
        self.track_route = ProjectedRoute()
        self.track_geometry_key = None
        self.track_geometry = ()
        self.show_track = True
        self.show_directions = False
        self.track_match = None

        self.fit_pending = False
        self.stopped = False

        self.empty_text = "No image coordinates available"
        self.setMouseTracking(True)

        self.setAccessibleName(
            "Image journey map. Arrow keys pan; "
            "plus and minus zoom. Select a marker to view its images."
        )

    def has_map_content(self):
        return bool(
            (bool(self.point_index.entries))
            or getattr(self, "track_segments", ())
            or getattr(self, "track_match", None) is not None
        )

    def set_collection(self, journey, paths=None, *, fit=True):
        self.journey = journey

        self.paths = (
            tuple(journey.observations)
            if paths is None
            else tuple(dict.fromkeys(paths))
        )

        self.point_index = ProjectedPointIndex(
            (
                path,
                journey.points[path].position,
            )
            for path in self.paths
            if path in journey.points
        )

        self.edges = (
            tuple(journey.chronological_edges(self.paths))
            if self.show_connections
            else ()
        )

        self.highlighted.intersection_update(self.paths)

        self.overlay_key = None
        self.connection_key = None
        self.clusters = ()
        self.thumbnail_paths = ()
        self.thumbnail_path_set.clear()
        self.tooltip_cache.clear()

        if fit:
            self.fit_collection()

        self.update()

        if self.has_map_content():
            self.fetch_timer.start()
        else:
            self.store.release(self)

    def set_connections(self, enabled):
        self.show_connections = bool(enabled)

        self.edges = (
            tuple(self.journey.chronological_edges(self.paths))
            if self.show_connections and self.journey is not None
            else ()
        )

        self.connection_key = None
        self.update()

    def update_highlighted_clusters(self):
        self.highlighted_clusters = {
            index for index, cluster in enumerate(self.clusters)
            if not self.highlighted.isdisjoint(cluster.paths)
        }

    def set_highlighted(self, paths):
        self.highlighted = set(paths)
        self.update_highlighted_clusters()
        self.update_thumbnail_candidates()
        self.update()

    def fit_collection(self):
        if self.journey is None:
            return

        bounds = self.journey.bounds(self.paths)

        if bounds is None:
            return

        if not self.isVisible() or self.width() < 100 or self.height() < 100:
            self.fit_pending = True
            return

        self.fit_pending = False

        west, longitude_span = bounds["longitude"]

        north_point = world_point(
            (bounds["north"], west), 0
        )

        south_point = world_point(
            (bounds["south"], west), 0
        )

        span_x = longitude_span / 360 * 256
        span_y = abs(south_point.y() - north_point.y())

        usable_width = max(1, self.width() - 100)
        usable_height = max(1, self.height() - 100)

        if span_x == 0 and span_y == 0:
            zoom = 13
        else:
            factors = [
                usable / span
                for usable, span in (
                    (usable_width, span_x),
                    (usable_height, span_y),
                )
                if span > 0
            ]

            zoom = math.floor(
                math.log2(max(1, min(factors)))
            )

            zoom = max(1, min(19, zoom))

        factor = 2 ** zoom

        self.zoom = zoom

        self.centre = QPointF(
            (
                north_point.x() + span_x / 2
            ) * factor,
            (
                north_point.y() + south_point.y()
            ) / 2 * factor,
        )

        self.overlay_key = None
        self.reposition()

    def showEvent(self, event):
        super().showEvent(event)

        if self.fit_pending:
            QTimer.singleShot(0, self.fit_collection)

    def screen_position(self, position):
        point = world_point(position, self.zoom)
        world = 256 * 2 ** self.zoom

        dx = (
            (point.x() - self.centre.x() + world / 2)
            % world - world / 2
        )

        return QPointF(
            self.width() / 2 + dx,
            self.height() / 2 + point.y() - self.centre.y(),
        )

    def geographic_viewport(self):
        """Return the geographic extent of the current visible map."""
        world = 256 * 2 ** self.zoom

        half_width = self.width() / 2
        half_height = self.height() / 2

        upper = geographic_point(
            self.centre - QPointF(half_width, half_height),
            self.zoom,
        )

        lower = geographic_point(
            self.centre + QPointF(half_width, half_height),
            self.zoom,
        )

        north = min(90, upper[0])
        south = max(-90, lower[0])

        if self.width() >= world:
            west, east = -180, 180
        else:
            west, east = upper[1], lower[1]

        return south, north, west, east

    def focus_image(self, path, *, zoom=None):
        if self.journey is None:
            return False

        point = self.journey.points.get(path)

        if point is None:
            return False

        if zoom is not None:
            self.zoom = max(1, min(19, int(zoom)))
        self.centre = world_point(
            point.position, self.zoom
        )

        self.set_highlighted((path,))
        self.reposition()

        return True

    def visible_clusters(self):
        key = (
            self.zoom,
            self.centre.x(),
            self.centre.y(),
            self.width(),
            self.height(),
        )

        if key != self.overlay_key:
            self.clusters = cluster_projected_points(
                self.point_index.visible(
                    self.centre,
                    self.zoom,
                    self.width(),
                    self.height(),
                ),
                width=max(1, self.width()),
                height=max(1, self.height()),
                cell_size=(
                    76 if self.marker_style == "previews" else 44
                ),
            )

            self.overlay_key = key
            self.update_highlighted_clusters()
            self.tooltip_cache.clear()
            self.update_thumbnail_candidates()

        return self.clusters

    def marker_radius(self, cluster):
        if self.marker_style == "simple":
            return 7 if len(cluster.paths) == 1 else 10

        if self.marker_style == "previews":
            return 30

        return 12 if len(cluster.paths) == 1 else 20

    def set_marker_style(self, style):
        if style not in ("previews", "numbered", "simple"):
            raise ValueError("Unknown map marker style")

        if style == self.marker_style:
            return

        self.marker_style = style
        self.overlay_key = None
        self.visible_clusters()
        self.update()

    def update_thumbnail_candidates(self):
        """Choose a bounded representative set from visible clusters."""
        if self.marker_style != "previews":
            self.thumbnail_paths = ()
            self.thumbnail_path_set.clear()
        else:
            # Prefer selected clusters and the viewport center.
            cx = self.width() / 2
            cy = self.height() / 2

            ranked = sorted(
                enumerate(self.clusters),
                key=lambda entry: (
                    entry[0] not in self.highlighted_clusters,
                    (entry[1].x - cx) ** 2
                    + (entry[1].y - cy) ** 2,
                ),
            )

            paths = []

            for _, cluster in ranked[:self.thumbnail_cluster_limit]:
                members = cluster.paths
                count = len(members)

                indexes = (
                    (0,)
                    if count == 1
                    else (0, count - 1)
                    if count == 2
                    else (0, count // 2, count - 1)
                )

                paths.extend(
                    members[index] for index in indexes
                )

            self.thumbnail_paths = tuple(dict.fromkeys(paths))
            self.thumbnail_path_set = set(self.thumbnail_paths)

        if self.thumbnail_schedule is not None:
            self.thumbnail_schedule()

    def representative_paths(self, cluster):
        members = cluster.paths
        count = len(members)

        indexes = (
            (0,)
            if count == 1
            else (0, count - 1)
            if count == 2
            else (0, count // 2, count - 1)
        )

        return tuple(members[index] for index in indexes)

    def paint_thumbnail_marker(self, painter, cluster, active):
        """Paint cached thumbnails only. No decoding or disk access."""
        if self.thumbnail_lookup is None:
            return False

        pixmaps = []

        for path in self.representative_paths(cluster):
            if path not in self.thumbnail_path_set:
                continue

            pixmap = self.thumbnail_lookup(path)

            if pixmap is not None and not pixmap.isNull():
                pixmaps.append(pixmap)

        if not pixmaps:
            return False

        painter.save()

        x, y = cluster.x, cluster.y

        offsets = (
            ((0, 0),)
            if len(pixmaps) == 1
            else ((-5, -4), (4, 2))
            if len(pixmaps) == 2
            else ((-7, -5), (7, -3), (0, 3))
        )

        for pixmap, (dx, dy) in zip(pixmaps, offsets):
            frame = QRectF(
                x - 24 + dx,
                y - 18 + dy,
                48,
                36,
            )

            painter.setPen(
                QPen(
                    QColor("#14628a" if active else "#ffffff"),
                    3 if active else 2,
                )
            )

            painter.setBrush(QColor("#ffffff"))
            painter.drawRoundedRect(frame, 3, 3)

            target = frame.adjusted(2, 2, -2, -2)

            sw = pixmap.width()
            sh = pixmap.height()

            ratio = target.width() / target.height()

            if sw / sh > ratio:
                crop_width = sh * ratio

                source = QRectF(
                    (sw - crop_width) / 2,
                    0,
                    crop_width,
                    sh,
                )
            else:
                crop_height = sw / ratio

                source = QRectF(
                    0,
                    (sh - crop_height) / 2,
                    sw,
                    crop_height,
                )

            painter.drawPixmap(target, pixmap, source)

        if len(cluster.paths) > 1:
            label = f"{len(cluster.paths):,}"

            font = painter.font()
            font.setBold(True)
            font.setPixelSize(11)
            painter.setFont(font)

            width = max(
                23,
                painter.fontMetrics().horizontalAdvance(label) + 10,
            )

            badge = QRectF(
                x + 18 - width / 2,
                y + 10,
                width,
                18,
            )

            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.setBrush(QColor("#14628a"))
            painter.drawRoundedRect(badge, 9, 9)

            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignCenter, label)

        painter.restore()

        return True

    def connection_geometry(self):
        key = (
            self.zoom,
            self.centre.x(),
            self.centre.y(),
            self.width(),
            self.height(),
        )

        # A new authoritative edge tuple requires projection.
        # Panning, zooming and tile arrivals do not.
        if self.connection_route_edges is not self.edges:
            self.connection_route = ProjectedRoute(
                (first.position, second.position)
                for first, second in self.edges
            )
            self.connection_route_edges = self.edges
            self.connection_key = None

        if key != self.connection_key:
            self.visible_connections = self.connection_route.visible(
                self.centre,
                self.zoom,
                self.width(),
                self.height(),
            )
            self.connection_key = key

        return self.visible_connections

    def paint_connections(self, painter):
        if not self.show_connections:
            return

        painter.setPen(
            QPen(QColor("#2980b9"), 2, Qt.DashLine)
        )
        painter.setBrush(Qt.NoBrush)

        lines = self.connection_geometry()

        if lines:
            painter.drawLines(lines)

    def set_track(self, segments, projected=None):
        self.track_segments = tuple(segments)

        self.track_route = (
            projected
            if projected is not None
            else ProjectedRoute.from_segments(
                self.track_segments
            )
        )

        self.track_geometry_key = None
        self.track_geometry = ()
        self.update()

    def set_track_visible(self, enabled):
        self.show_track = bool(enabled)
        self.update()

    def set_directions_visible(self, enabled):
        self.show_directions = bool(enabled)
        self.update()

    def visible_track_geometry(self):
        key = (
            self.zoom,
            self.centre.x(),
            self.centre.y(),
            self.width(),
            self.height(),
        )

        if key != self.track_geometry_key:
            self.track_geometry = self.track_route.visible(
                self.centre,
                self.zoom,
                self.width(),
                self.height(),
                deduplicate=True,
            )
            self.track_geometry_key = key

        return self.track_geometry

    def paint_track(self, painter):
        if not self.show_track or not self.track_segments:
            return

        lines = self.visible_track_geometry()

        if not lines:
            return

        painter.save()
        painter.setBrush(Qt.NoBrush)

        painter.setPen(QPen(QColor("#ffffff"), 5))
        painter.drawLines(lines)

        painter.setPen(QPen(QColor("#27ae60"), 3))
        painter.drawLines(lines)

        painter.restore()

    def set_track_match(self, position):
        self.track_match = (
            tuple(position)
            if position is not None
            else None
        )
        self.update()

    def focus_track_match(self):
        if self.track_match is None:
            return

        self.centre = world_point(
            self.track_match, self.zoom
        )
        self.reposition()

    def paint_track_match(self, painter):
        if self.track_match is None:
            return

        point = self.screen_position(
            self.track_match
        )

        if not self.rect().adjusted(
            -20, -20, 20, 20
        ).contains(point.toPoint()):
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(Qt.NoBrush)

        # A green diamond identifies a calculated track
        # position, not a stored image coordinate.
        corners = (
            point + QPointF(0, -13),
            point + QPointF(13, 0),
            point + QPointF(0, 13),
            point + QPointF(-13, 0),
        )

        for color, width in (
            ("#ffffff", 5),
            ("#218c4e", 2),
        ):
            painter.setPen(QPen(QColor(color), width))

            for first, second in zip(
                corners, corners[1:] + corners[:1]
            ):
                painter.drawLine(first, second)

        painter.setPen(QPen(QColor("#ffffff"), 3))
        painter.drawEllipse(point, 2, 2)

        painter.restore()

    def paint_camera_directions(self, painter):
        if not self.show_directions or self.journey is None:
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(Qt.NoBrush)

        for cluster in self.visible_clusters():
            # Do not invent a common bearing for clustered images.
            if len(cluster.paths) != 1:
                continue

            path = cluster.paths[0]
            observation = self.journey.observations[path]
            direction = qualified_camera_direction(observation)

            if direction is None:
                continue

            bearing, reference = direction

            # Magnetic north is not interchangeable with map north.
            # It remains available in the image detail readout.
            if reference != "true":
                continue

            radians = math.radians(bearing)

            vector = QPointF(
                math.sin(radians),
                -math.cos(radians),
            )

            perpendicular = QPointF(
                -vector.y(), vector.x()
            )

            center = QPointF(cluster.x, cluster.y)

            start = center + vector * 13
            tip = center + vector * 32
            shoulder = tip - vector * 9

            left = shoulder + perpendicular * 5
            right = shoulder - perpendicular * 5

            for color, width in (
                ("#ffffff", 5),
                ("#14628a", 2),
            ):
                painter.setPen(QPen(QColor(color), width))
                painter.drawLine(start, tip)
                painter.drawLine(tip, left)
                painter.drawLine(tip, right)

        painter.restore()

    def paint_overlay(self, painter):
        if not self.has_map_content():
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        self.paint_track(painter)
        self.paint_connections(painter)

        palette = self.palette()

        for index, cluster in enumerate(self.visible_clusters()):
            center = QPointF(cluster.x, cluster.y)
            radius = self.marker_radius(cluster)

            active = index in self.highlighted_clusters

            if (
                self.marker_style == "previews"
                and self.paint_thumbnail_marker(
                    painter, cluster, active
                )
            ):
                continue

            if self.marker_style == "previews":
                # Keep the normal compact marker until its
                # representative thumbnail becomes available.
                radius = 12 if len(cluster.paths) == 1 else 20

            if active:
                painter.setPen(QPen(QColor("#ffffff"), 3))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(
                    center, radius + 4, radius + 4
                )

            painter.setPen(
                QPen(QColor("#ffffff"), 2)
            )

            painter.setBrush(
                QColor("#14628a" if active else "#2980b9")
            )

            painter.drawEllipse(center, radius, radius)
            painter.setPen(QColor("#ffffff"))

            font = painter.font()
            font.setBold(True)
            painter.setFont(font)

            if (
                len(cluster.paths) > 1
                and self.marker_style != "simple"
            ):
                label = str(len(cluster.paths))

                if len(label) > 4:
                    label = "9999+"

                rectangle = QRectF(
                    center.x() - radius,
                    center.y() - radius,
                    2 * radius,
                    2 * radius,
                )

                painter.drawText(
                    rectangle,
                    Qt.AlignCenter,
                    label,
                )

            else:
                painter.setBrush(QColor("#ffffff"))
                painter.drawEllipse(center, 3, 3)

        painter.restore()
        self.paint_camera_directions(painter)
        self.paint_track_match(painter)

    def marker_at(self, point):
        best = None
        distance = float("inf")

        for cluster in self.visible_clusters():
            squared = (
                (cluster.x - point.x()) ** 2
                + (cluster.y - point.y()) ** 2
            )

            radius = self.marker_radius(cluster) + 3

            if squared <= radius ** 2 and squared < distance:
                best = cluster
                distance = squared

        return best

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)

        if self.drag_origin is not None:
            QToolTip.hideText()
            return

        cluster = self.marker_at(event.position())

        if cluster is None or self.journey is None:
            QToolTip.hideText()
            return

        cache_key = id(cluster)

        if cache_key in self.tooltip_cache:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                self.tooltip_cache[cache_key],
                self,
            )
            return

        dates = []
        places = set()

        for path in cluster.paths:
            values = self.journey.observations[path].values

            day = values.get("capture_day")

            if day:
                dates.append(day)

            place = ", ".join(
                str(value)
                for value in (
                    values.get("city"),
                    values.get("country_name")
                    or values.get("country"),
                )
                if value
            )

            if place:
                places.add(place)

        lines = [
            f"{len(cluster.paths):,} image(s)",
        ]

        if dates:
            first, last = min(dates), max(dates)
            lines.append(
                first if first == last
                else f"{first} to {last}"
            )

        if places:
            lines.extend(sorted(places)[:3])

        lines.append("Click to view images; double-click to zoom")

        tooltip = "\n".join(lines)
        self.tooltip_cache[cache_key] = tooltip

        QToolTip.showText(
            event.globalPosition().toPoint(),
            tooltip,
            self,
        )

    def mouseDoubleClickEvent(self, event):
        cluster = self.marker_at(event.position())

        if cluster is not None:
            self.drag_origin = None
            self.dragged = False
            self.setCursor(Qt.OpenHandCursor)

            self.centre += (
                QPointF(cluster.x, cluster.y)
                - QPointF(self.width() / 2, self.height() / 2)
            )

            self.zoom_by(1)
            self.reposition()
            event.accept()
            return

        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        click = (
            event.button() == Qt.LeftButton
            and self.drag_origin is not None
            and not self.dragged
        )

        super().mouseReleaseEvent(event)

        if click:
            cluster = self.marker_at(event.position())

            if cluster is not None:
                self.set_highlighted(cluster.paths)
                self.images_selected.emit(cluster.paths)

    def stop_requests(self):
        self.stopped = True
        self.thumbnail_paths = ()
        self.thumbnail_path_set.clear()
        super().stop_requests()


class JourneyMap(LocationMap):
    """Existing map controls with a read-only collection overlay."""

    canvas_type = JourneyCanvas
    images_selected = Signal(object)

    def __init__(self, parent=None, units="metric", persistent=True):
        super().__init__(
            parent,
            interactive=False,
            units=units,
            persistent=persistent,
        )

        self.canvas.images_selected.connect(
            self.images_selected
        )

        self.center_button.setText("Show all locations")
        self.center_button.setToolTip(
            "Fit the selected image collection to the map"
        )

    def can_recenter(self):
        return self.canvas.has_map_content()

    def recenter(self):
        self.canvas.fit_collection()

    def set_collection(self, journey, paths=None, *, fit=True):
        self.canvas.set_collection(
            journey, paths, fit=fit
        )

        self.update_status()

    def set_highlighted(self, paths):
        self.canvas.set_highlighted(paths)

    def set_connections(self, enabled):
        self.canvas.set_connections(enabled)

    def focus_image(self, path):
        return self.canvas.focus_image(path)
