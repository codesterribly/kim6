"""Offline geographic presentation shared by KIMng HTML publishers.

Only privacy-qualified public values enter the renderer. Image assets
remain owned by the existing Story publication implementation.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from html import escape
from functools import cached_property
import math

from kim_journey import longitude_extent
from kim_journey_publication import GeographicDataset
from kim_process import checkpoint


@dataclass(frozen=True)
class JourneyPresentation:
    dataset: GeographicDataset
    show_map: bool = True
    show_timeline: bool = True
    show_itinerary: bool = True
    show_location_captions: bool = True
    show_statistics: bool = True
    show_elevation: bool = True
    marker_style: str = "previews"
    thumbnail_assets: tuple = ()

    # Publication image IDs are private integration identifiers.
    # They are not source filenames or absolute paths.
    image_links: tuple = ()
    image_pages: tuple = ()
    anchor_prefix: str = ""

    # Private approval state. Never serialized into public HTML.
    source_observations: tuple = ()
    track_source: tuple | None = None
    units: str | None = None

    @cached_property
    def thumbnails_by_image(self):
        from pathlib import PurePosixPath

        assets = {}

        for element_id, relative in self.thumbnail_assets:
            path = PurePosixPath(relative)

            if (
                path.is_absolute()
                or ".." in path.parts
                or not path.parts
                or path.parts[0] != "thumbs"
                or path.suffix.casefold() not in (
                    ".jpg", ".jpeg", ".png", ".webp"
                )
                or "\\" in relative
                or ":" in relative
                or any(ord(character) < 32 for character in relative)
            ):
                raise ValueError(
                    "Invalid published thumbnail asset"
                )

            assets[element_id] = path.as_posix()

        return {
            public_id: assets[element_id]
            for public_id, element_id in self.image_links
            if element_id in assets
        }

    @cached_property
    def images_by_element(self):
        """Build the publication image index once per immutable snapshot."""
        by_identifier = {
            image.identifier: image
            for image in self.dataset.images
        }

        return {
            element_id: by_identifier[public_id]
            for public_id, element_id in self.image_links
            if public_id in by_identifier
        }


def subset_presentation(presentation, identifiers):
    """Restrict geographic content to the images in a publication section."""
    from dataclasses import replace

    if presentation is None:
        return None

    identifiers = frozenset(identifiers)

    links = tuple(
        (public_id, element_id)
        for public_id, element_id in presentation.image_links
        if element_id in identifiers
    )

    allowed = {public_id for public_id, _ in links}

    dataset = replace(
        presentation.dataset,
        images=tuple(
            image
            for image in presentation.dataset.images
            if image.identifier in allowed
        ),
        # Chapter maps must not silently include unrelated
        # geographic records or the entire recorded trip.
        track=None,
        excluded=0,
    )

    return replace(
        presentation,
        dataset=dataset,
        image_links=links,
        image_pages=(),
        thumbnail_assets=tuple(
            (element_id, asset)
            for element_id, asset in presentation.thumbnail_assets
            if element_id in identifiers
        ),
    )


def _preferred_units(presentation=None):
    if presentation is not None and presentation.units in ("imperial", "metric"):
        return presentation.units

    from kim_settings_file import (
        config_path,
        load_settings,
        system_location_units,
    )

    try:
        value = load_settings(config_path()).get("KIM_LOCATION_UNITS", "system")
    except (OSError, ValueError, KeyError):
        value = "system"

    return value if value in ("imperial", "metric") else system_location_units()


def _format_distance(metres, units, *, compact=False):
    value = float(metres)
    if units == "imperial":
        feet = value / 0.3048
        if abs(feet) >= 5280:
            unit = "mi" if compact else "miles"
            return f"{feet / 5280:,.2f} {unit}"
        return f"{feet:,.0f} ft"
    return f"{value / 1000:,.2f} km" if abs(value) >= 1000 else f"{value:,.0f} m"


def _format_elevation(metres, units, *, decimals=1):
    value = float(metres) / 0.3048 if units == "imperial" else float(metres)
    suffix = "ft" if units == "imperial" else "m"
    return f"{value:,.{decimals}f} {suffix}"


def _longitude(longitude, west):
    return (longitude - west) % 360


def _map_geometry(dataset, width=960, height=440):
    positions = [
        image.position
        for image in dataset.images
        if image.position is not None
    ]

    if dataset.track:
        positions.extend(
            position
            for segment in dataset.track.segments
            for position, _, _ in segment
        )

    if not positions:
        return None

    west, span = longitude_extent(
        position[1] for position in positions
    )

    south = min(position[0] for position in positions)
    north = max(position[0] for position in positions)

    latitude_scale = max(
        .01, math.cos(math.radians((north + south) / 2))
    )

    longitude_span = max(span * latitude_scale, .05)
    latitude_span = max(north - south, .05)

    padding = 38

    scale = min(
        (width - padding * 2) / longitude_span,
        (height - padding * 2) / latitude_span,
    )

    center_x = width / 2
    center_y = height / 2

    def project(position):
        latitude, longitude = position

        x = center_x + (
            _longitude(longitude, west) * latitude_scale
            - span * latitude_scale / 2
        ) * scale

        y = center_y - (
            latitude - (north + south) / 2
        ) * scale

        return x, y

    project.west = west
    project.longitude_scale = latitude_scale * scale
    project.latitude_scale = scale
    project.longitude_span = span
    project.latitude_center = (north + south) / 2
    project.width = width
    project.height = height

    return project


def _location_groups(dataset):
    """Group identical disclosed coordinates, preserving image membership."""
    groups = {}

    for image in dataset.images:
        checkpoint()

        if image.position is None:
            continue

        groups.setdefault(image.position, []).append(image)

    return tuple(groups.items())


def _anchor(image, links, pages):
    element = links.get(
        image.identifier,
        "journey-" + image.identifier,
    )

    return pages.get(element, "") + "#" + element


def render_location_marker(
    presentation, images, index, x, y, target, title,
):
    """Render a marker using existing public thumbnail assets."""
    style = presentation.marker_style

    if style not in ("previews", "numbered", "simple"):
        raise ValueError("Invalid geographic marker style")

    geometry = []

    if style == "previews":
        assets = presentation.thumbnails_by_image
        available = [
            image for image in images
            if image.identifier in assets
        ]

        count = len(available)

        indexes = (
            ()
            if not count
            else (0,)
            if count == 1
            else (0, count - 1)
            if count == 2
            else (0, count // 2, count - 1)
        )

        representative = [
            available[index] for index in indexes
        ]

        offsets = (
            ((0, 0),)
            if len(representative) == 1
            else ((-5, -4), (4, 2))
            if len(representative) == 2
            else ((-7, -5), (7, -3), (0, 3))
        )

        for image, (dx, dy) in zip(
            representative, offsets
        ):
            left = x - 24 + dx
            top = y - 18 + dy

            asset = escape(
                assets[image.identifier], quote=True
            )

            geometry.append(
                f'<rect class="journey-thumbnail-frame" '
                f'x="{left-2:.1f}" y="{top-2:.1f}" '
                'width="48" height="36" rx="3"/>'
                f'<image href="{asset}" '
                f'x="{left:.1f}" y="{top:.1f}" '
                'width="44" height="32" '
                'preserveAspectRatio="xMidYMid slice"/>'
            )

    if geometry:
        if len(images) > 1:
            label = f"{len(images):,}"
            width = max(23, len(label) * 7 + 8)

            geometry.append(
                f'<rect class="journey-marker" '
                f'x="{x+18-width/2:.1f}" '
                f'y="{y+10:.1f}" '
                f'width="{width}" height="18" rx="9"/>'
                f'<text class="journey-marker-number" '
                f'x="{x+18:.1f}" y="{y+22:.1f}">'
                f'{label}</text>'
            )
    else:
        radius = 6 if style == "simple" else 12

        geometry.append(
            f'<circle class="journey-marker" '
            f'cx="{x:.1f}" cy="{y:.1f}" '
            f'r="{radius}"/>'
        )

        if style != "simple":
            geometry.append(
                f'<text class="journey-marker-number" '
                f'x="{x:.1f}" y="{y+3.5:.1f}">'
                f'{index}</text>'
            )

    return (
        f'<a href="#{escape(target, quote=True)}" '
        'class="journey-map-location" '
        f'data-x="{x:.1f}" data-y="{y:.1f}" '
        f'data-count="{len(images)}" '
        f'aria-label="{escape(title, quote=True)}">'
        + "".join(geometry)
        + '</a>'
    )


def render_location_gallery(presentation, images, links, pages):
    """Link existing thumbnail derivatives to their image pages."""
    entries = []
    assets = presentation.thumbnails_by_image

    for image in images:
        checkpoint()

        target = escape(
            _anchor(image, links, pages), quote=True
        )

        name = escape(image.name)
        asset = assets.get(image.identifier)

        thumbnail = (
            f'<img src="{escape(asset, quote=True)}" '
            'alt="" loading="lazy" decoding="async">'
            if asset else ""
        )

        entries.append(
            '<li>'
            f'<a href="{target}">{thumbnail}'
            f'<span>{name}</span></a></li>'
        )

    return (
        '<ul class="journey-location-gallery">'
        + "".join(entries)
        + '</ul>'
    )


def render_offline_basemap(project):
    """Render public-domain country geometry in the journey projection."""
    from functools import lru_cache

    polygons = offline_country_polygons()

    width = project.width
    height = project.height

    scale_x = project.longitude_scale
    scale_y = project.latitude_scale

    def projected(longitude, latitude):
        return (
            width / 2
            + (
                longitude - project.west
                - project.longitude_span / 2
            ) * scale_x,
            height / 2
            - (
                latitude - project.latitude_center
            ) * scale_y,
        )

    paths = []

    # Country polygons retain their original geographic
    # boundaries. Use wrapped copies rather than joining
    # unrelated vertices across the antimeridian.
    for polygon in polygons:
        checkpoint()

        minimum = min(point[0] for point in polygon[0])
        maximum = max(point[0] for point in polygon[0])

        for offset in (-360, 0, 360, 720):
            left, _ = projected(minimum + offset, 0)
            right, _ = projected(maximum + offset, 0)

            if right < -width * 2 or left > width * 3:
                continue

            commands = []

            for ring in polygon:
                points = [
                    projected(longitude + offset, latitude)
                    for longitude, latitude in ring
                ]

                if (
                    max(y for _, y in points) < -height * 2
                    or min(y for _, y in points) > height * 3
                ):
                    continue

                commands.append(
                    "M" + "L".join(
                        f"{x:.2f},{y:.2f}"
                        for x, y in points
                    ) + "Z"
                )

            if commands:
                paths.append(
                    '<path d="'
                    + "".join(commands)
                    + '"/>'
                )

    return (
        '<g class="journey-basemap" '
        'fill-rule="evenodd" aria-hidden="true">'
        + "".join(paths)
        + '</g>'
    )


@__import__("functools").lru_cache(maxsize=1)
def offline_country_polygons():
    """Load the managed, bounded Natural Earth resource once."""
    import json
    from pathlib import Path

    path = (
        Path(__file__).resolve().parent.parent
        / "gallery"
        / "natural-earth-110m.json"
    )

    if path.stat().st_size > 2_000_000:
        raise ValueError("Offline map resource exceeds its size limit")

    document = json.loads(
        path.read_text(encoding="utf-8")
    )

    if (
        document["source"] != "Natural Earth"
        or document["version"] != "5.1.2"
        or document["license"] != "Public domain"
    ):
        raise ValueError("Unexpected offline map resource")

    return tuple(document["polygons"])



JOURNEY_MAP_SCRIPT = """<script>
(() => {
    "use strict";

    const section = document.currentScript.closest(".journey-section");
    if (!section) return;

    const map = section.querySelector("svg.journey-map");
    const controls = section.querySelector(".journey-map-controls");
    if (!map || !controls) return;

    const initial = {x:0, y:0, w:960, h:440};
    let view = {...initial};
    let drag = null;
    let suppressClick = false;
    let frame = 0;

    const svgNS = "http://www.w3.org/2000/svg";
    const style = map.dataset.markerStyle || "previews";

    const groupPanel = section.querySelector(
        ".journey-visible-group"
    );

    const groupList = groupPanel.querySelector("ul");

    // Build an immutable geographic index once. Existing
    // location galleries remain the owners of image links.
    const locations = Array.from(
        map.querySelectorAll(".journey-map-location")
    ).map((marker, index) => {
        const target = marker.getAttribute("href").slice(1);
        const details = document.getElementById(target);

        const images = details
            ? Array.from(
                details.querySelectorAll(".journey-location-gallery img")
              ).map(image => image.getAttribute("src"))
            : [];

        return {
            x:Number(marker.dataset.x),
            y:Number(marker.dataset.y),
            count:Number(marker.dataset.count),
            number:index + 1,
            target,
            title:marker.getAttribute("aria-label"),
            images
        };
    }).sort((a,b) => a.x-b.x);

    for (const marker of map.querySelectorAll(
        ".journey-map-location"
    )) {
        marker.remove();
    }

    const layer = document.createElementNS(svgNS, "g");
    layer.setAttribute("class", "journey-active-markers");
    map.appendChild(layer);

    let activeClusters = [];

    function element(name, attributes, text) {
        const node = document.createElementNS(svgNS, name);

        for (const [key,value] of Object.entries(attributes)) {
            node.setAttribute(key,String(value));
        }

        if (text !== undefined) node.textContent = text;

        return node;
    }

    function lowerBound(x) {
        let low = 0;
        let high = locations.length;

        while (low < high) {
            const middle = (low + high) >>> 1;

            if (locations[middle].x < x) low = middle + 1;
            else high = middle;
        }

        return low;
    }

    function viewportClusters() {
        const bounds = map.getBoundingClientRect();

        const scale = Math.max(
            .000001,
            Math.min(
                bounds.width / view.w,
                bounds.height / view.h
            )
        );

        const pixels = style === "previews" ? 76 : 44;
        const cell = pixels / scale;
        const margin = cell;

        const cells = new Map();

        const end = view.x + view.w + margin;

        for (
            let index = lowerBound(view.x - margin);
            index < locations.length
                && locations[index].x <= end;
            index++
        ) {
            const location = locations[index];

            if (
                location.y < view.y-margin
                || location.y > view.y+view.h+margin
            ) continue;

            const key = [
                Math.floor(location.x / cell),
                Math.floor(location.y / cell)
            ].join(":");

            let cluster = cells.get(key);

            if (!cluster) {
                cluster = {
                    x:0,y:0,count:0,members:[]
                };

                cells.set(key,cluster);
            }

            cluster.x += location.x * location.count;
            cluster.y += location.y * location.count;
            cluster.count += location.count;
            cluster.members.push(location);
        }

        const clusters = Array.from(cells.values());

        for (const cluster of clusters) {
            cluster.x /= cluster.count;
            cluster.y /= cluster.count;
        }

        return {clusters,scale};
    }

    function representatives(cluster) {
        // Never copy the entire image inventory during drawing.
        const members = cluster.members;
        const indexes = new Set([
            0,
            Math.floor(members.length / 2),
            members.length-1
        ]);

        const assets = [];

        if (members.length === 1) {
            const images = members[0].images;

            for (const index of new Set([
                0,
                Math.floor(images.length / 2),
                images.length-1
            ])) {
                if (images[index]) assets.push(images[index]);
            }
        } else {
            for (const index of indexes) {
                const member = members[index];

                if (member.images.length) {
                    assets.push(member.images[0]);
                }
            }
        }

        return assets.slice(0,3);
    }

    function drawCluster(cluster,index,scale,preview) {
        const marker = element("a",{
            class:"journey-map-location",
            href:"#"+cluster.members[0].target,
            "data-cluster":index,
            "data-count":cluster.count,
            "aria-label":cluster.members.length === 1
                ? cluster.members[0].title
                : `${cluster.count} images at ${cluster.members.length} locations`,
            transform:`translate(${cluster.x} ${cluster.y}) scale(${1/scale})`
        });

        marker.appendChild(element(
            "title",{},
            marker.getAttribute("aria-label")
        ));

        const assets = preview
            ? representatives(cluster)
            : [];

        if (assets.length) {
            const offsets = assets.length === 1
                ? [[0,0]]
                : assets.length === 2
                ? [[-5,-4],[4,2]]
                : [[-7,-5],[7,-3],[0,3]];

            assets.forEach((asset,i) => {
                const [dx,dy] = offsets[i];

                marker.appendChild(element("rect",{
                    class:"journey-thumbnail-frame",
                    x:-24+dx,y:-18+dy,
                    width:48,height:36,rx:3
                }));

                marker.appendChild(element("image",{
                    href:asset,
                    x:-22+dx,y:-16+dy,
                    width:44,height:32,
                    preserveAspectRatio:"xMidYMid slice"
                }));
            });
        } else {
            marker.appendChild(element("circle",{
                class:"journey-marker",
                cx:0,cy:0,
                r:style === "simple" ? 6 : 12
            }));
        }

        if (cluster.count > 1) {
            const label = cluster.count.toLocaleString("en-US");

            const width = Math.max(
                24,label.length*7+8
            );

            const x = assets.length ? 18 : 0;
            const y = assets.length ? 10 : -9;

            marker.appendChild(element("rect",{
                class:"journey-marker",
                x:x-width/2,y,
                width,height:18,rx:9
            }));

            marker.appendChild(element("text",{
                class:"journey-marker-number",
                x,y:y+12
            },label));
        } else if (!assets.length && style !== "simple") {
            marker.appendChild(element("text",{
                class:"journey-marker-number",
                x:0,y:3.5
            },String(cluster.members[0].number)));
        }

        return marker;
    }

    function showCluster(cluster) {
        if (cluster.members.length === 1) {
            const target = document.getElementById(
                cluster.members[0].target
            );

            if (target && target.tagName === "DETAILS") {
                target.open = true;
                target.scrollIntoView({block:"nearest"});
            }

            return;
        }

        groupList.replaceChildren();

        // Keep the popup inventory bounded. All member
        // locations remain available through their original
        // expandable galleries below the map.
        const maximum = 100;

        for (const location of cluster.members.slice(0,maximum)) {
            const item = document.createElement("li");
            const link = document.createElement("a");

            link.href = "#"+location.target;
            link.textContent = location.title;

            item.appendChild(link);
            groupList.appendChild(item);
        }

        if (cluster.members.length > maximum) {
            const item = document.createElement("li");

            item.textContent = (
                `${cluster.members.length-maximum} more locations. `
                + "Zoom in to explore smaller groups."
            );

            groupList.appendChild(item);
        }

        groupPanel.querySelector("summary").textContent = (
            `${cluster.count.toLocaleString("en-US")} images `
            + `at ${cluster.members.length.toLocaleString("en-US")} locations`
        );

        groupPanel.hidden = false;
        groupPanel.open = true;
    }

    groupList.addEventListener("click",event => {
        const link = event.target.closest("a");

        if (!link) return;

        const target = document.getElementById(
            link.getAttribute("href").slice(1)
        );

        if (target && target.tagName === "DETAILS") {
            target.open = true;
        }
    });

    const resizeObserver = new ResizeObserver(schedule);
    resizeObserver.observe(map);

    const status = controls.querySelector(".journey-map-status");

    function schedule() {
        if (frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            draw();
        });
    }

    function draw() {
        // The offline basemap contains a bounded region.
        // Prevent navigation into unlimited empty space.
        view.x = Math.max(
            -initial.w*2,
            Math.min(
                initial.w*3-view.w,
                view.x
            )
        );

        view.y = Math.max(
            -initial.h*2,
            Math.min(
                initial.h*3-view.h,
                view.y
            )
        );

        map.setAttribute(
            "viewBox",
            `${view.x} ${view.y} ${view.w} ${view.h}`
        );

        const zoom = initial.w / view.w;

        const {clusters,scale} = viewportClusters();
        activeClusters = clusters;

        const ranked = clusters.map((cluster,index) => ({
            index,
            distance:
                (cluster.x-view.x-view.w/2)**2
                +(cluster.y-view.y-view.h/2)**2
        })).sort((a,b) => a.distance-b.distance);

        const previews = new Set(
            style === "previews"
                ? ranked.slice(0,24).map(item => item.index)
                : []
        );

        const fragment = document.createDocumentFragment();

        clusters.forEach((cluster,index) => {
            fragment.appendChild(drawCluster(
                cluster,index,scale,previews.has(index)
            ));
        });

        // Retain map focus if its active marker is replaced.
        if (layer.contains(document.activeElement)) {
            map.focus({preventScroll:true});
        }

        layer.replaceChildren(fragment);

        status.textContent = `${zoom.toFixed(1)}×`;
    }

    function zoomBy(factor, x = .5, y = .5) {
        const width = Math.max(
            initial.w / 128,
            Math.min(initial.w * 3, view.w / factor)
        );

        const height = width * initial.h / initial.w;

        view.x += (view.w - width) * x;
        view.y += (view.h - height) * y;
        view.w = width;
        view.h = height;

        schedule();
    }

    controls.addEventListener("click", event => {
        const button = event.target.closest("button");
        if (!button) return;

        switch (button.dataset.action) {
            case "zoom-in": zoomBy(1.6); break;
            case "zoom-out": zoomBy(1 / 1.6); break;
            case "fit":
                view = {...initial};
                schedule();
                break;
        }
    });

    map.addEventListener("wheel", event => {
        if (!event.ctrlKey && document.activeElement !== map) return;
        event.preventDefault();

        const rect = map.getBoundingClientRect();

        zoomBy(
            event.deltaY < 0 ? 1.2 : 1 / 1.2,
            (event.clientX - rect.left) / rect.width,
            (event.clientY - rect.top) / rect.height
        );
    }, {passive:false});

    map.addEventListener("pointerdown", event => {
        if (event.button !== 0) return;

        drag = {
            id:event.pointerId,
            x:event.clientX,
            y:event.clientY,
            originX:view.x,
            originY:view.y,
            moved:false
        };
    });

    map.addEventListener("pointermove", event => {
        if (!drag || drag.id !== event.pointerId) return;

        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;

        if (!drag.moved && Math.hypot(dx, dy) < 5) return;

        if (!drag.moved) {
            drag.moved = true;
            map.setPointerCapture(event.pointerId);
            map.classList.add("journey-dragging");
        }

        const rect = map.getBoundingClientRect();
        view.x = drag.originX - dx * view.w / rect.width;
        view.y = drag.originY - dy * view.h / rect.height;

        schedule();
    });

    function endDrag(event) {
        if (!drag || drag.id !== event.pointerId) return;

        suppressClick = drag.moved;
        drag = null;
        map.classList.remove("journey-dragging");

        if (map.hasPointerCapture(event.pointerId)) {
            map.releasePointerCapture(event.pointerId);
        }

        setTimeout(() => { suppressClick = false; }, 0);
    }

    map.addEventListener("pointerup", endDrag);
    map.addEventListener("pointercancel", endDrag);

    map.addEventListener("keydown", event => {
        if (event.target !== map) return;

        switch (event.key) {
            case "+":
            case "=": zoomBy(1.6); break;
            case "-": zoomBy(1 / 1.6); break;
            case "ArrowLeft": view.x -= view.w * .12; break;
            case "ArrowRight": view.x += view.w * .12; break;
            case "ArrowUp": view.y -= view.h * .12; break;
            case "ArrowDown": view.y += view.h * .12; break;
            case "Home": view = {...initial}; break;
            default: return;
        }

        event.preventDefault();
        schedule();
    });

    map.addEventListener("click", event => {
        if (suppressClick) {
            event.preventDefault();
            return;
        }

        const anchor = event.target.closest(".journey-map-location");
        if (!anchor) return;

        const cluster = activeClusters[
            Number(anchor.dataset.cluster)
        ];

        if (!cluster) return;

        event.preventDefault();
        showCluster(cluster);
    });

    map.addEventListener("dblclick",event => {
        const anchor = event.target.closest(
            ".journey-map-location"
        );

        if (!anchor) return;

        const cluster = activeClusters[
            Number(anchor.dataset.cluster)
        ];

        if (!cluster) return;

        event.preventDefault();

        view.x = cluster.x-view.w/2;
        view.y = cluster.y-view.h/2;

        zoomBy(2);
    });

    controls.hidden = false;
    draw();
})();
</script>"""


def render_journey_map(presentation, groups=None):
    dataset = presentation.dataset
    project = _map_geometry(dataset)

    if project is None:
        return ""

    links = dict(presentation.image_links)
    pages = dict(presentation.image_pages)
    if groups is None:
        groups = _location_groups(dataset)

    coord_decimals = (
        dataset.privacy.precision
        if dataset.privacy.coordinates == "reduced"
        else 8
    )

    geometry = [render_offline_basemap(project)]

    # Render recorded track segments independently. Never
    # construct a recorded travel route from image locations.

    if dataset.track:
        for segment in dataset.track.segments:
            checkpoint()

            points = []

            # Deduplicate consecutive display pixels without
            # changing the underlying publication dataset.

            for position, _, _ in segment:
                x, y = project(position)
                point = (round(x, 1), round(y, 1))

                if not points or point != points[-1]:
                    points.append(point)

            if len(points) >= 2:
                coordinates = " ".join(
                    f"{x},{y}" for x, y in points
                )

                geometry.append(
                    '<polyline class="journey-track" '
                    f'points="{coordinates}"/>'
                )

    locations = []

    for index, (position, images) in enumerate(groups, 1):
        checkpoint()

        x, y = project(position)

        heading = next(
            (
                image.place
                for image in images if image.place
            ),
            f"Location {index}",
        )

        title = (
            f"{heading}: {len(images)} "
            f"{'image' if len(images) == 1 else 'images'}"
        )

        target = (
            presentation.anchor_prefix
            + f"journey-location-{images[0].identifier}"
        )

        marker_presentation = presentation

        if index > 24 and presentation.marker_style == "previews":
            from dataclasses import replace

            marker_presentation = replace(
                presentation, marker_style="numbered"
            )

        geometry.append(
            render_location_marker(
                marker_presentation, images, index,
                x, y, target, title,
            )
        )

        dates = sorted({
            image.capture_day
            for image in images
            if image.capture_day
        })

        description = ""

        if dates:
            description += (
                '<p class="journey-location-dates">'
                + escape(
                    dates[0] if len(dates) == 1
                    else dates[0] + " to " + dates[-1]
                )
                + '</p>'
            )

        entries = render_location_gallery(
            presentation, images, links, pages
        )

        latitude, longitude = position

        aliases = "".join(
            f'<span id="{escape(presentation.anchor_prefix, quote=True)}journey-location-{escape(image.identifier, quote=True)}"></span>'
            for image in images[1:]
        )

        locations.append(
            aliases
            + f'<details id="{target}" class="journey-location">'
            f'<summary>{index}. {escape(heading)} '
            f'({len(images):,})</summary>'
            f'<p>{latitude:.{coord_decimals}f}, {longitude:.{coord_decimals}f}</p>'
            f'{description}{entries}</details>'
        )

    return (
        '<section class="journey-section" aria-label="Journey map">'
        '<h2>Journey map</h2>'
        '<p class="journey-note">'
        'Explore image locations using the map controls. '
        'The map works entirely offline.'
        '</p>'
        '<div class="journey-map-controls" hidden>'
        '<button type="button" data-action="zoom-in" '
        'aria-label="Zoom in">+</button>'
        '<button type="button" data-action="zoom-out" '
        'aria-label="Zoom out">−</button>'
        '<button type="button" data-action="fit">'
        'Show all locations</button>'
        '<span class="journey-map-status" '
        'aria-live="polite">1.0×</span>'
        '</div>'
        '<svg class="journey-map" tabindex="0" viewBox="0 0 960 440" '
        f'data-marker-style="{escape(presentation.marker_style, quote=True)}" '
        'role="group" aria-label="Interactive journey locations">'
        '<rect class="journey-map-background" '
        'width="960" height="440" rx="12"/>'
        '<g class="journey-grid">'
        '<path d="M240 0V440 M480 0V440 M720 0V440 '
        'M0 110H960 M0 220H960 M0 330H960"/>'
        '</g>'
        '<text class="journey-north" x="928" y="27">N</text>'
        '<path class="journey-north-arrow" '
        'd="M928 34L922 47H934Z"/>'
        + "".join(geometry)
        + '</svg>'
        + '<p class="journey-map-credit">'
          'Made with Natural Earth · 1:110m · Public domain'
          '</p>'
        + (
            '<p class="journey-note">'
            'Green lines show the GPX track.'
            '</p>'
            if dataset.track else ""
        )
        + '<div class="journey-locations">'
        + "".join(locations)
        + '</div>'
        + '<details class="journey-visible-group" hidden>'
          '<summary>Images in this area</summary>'
          '<ul></ul></details>'
        + JOURNEY_MAP_SCRIPT
        + '</section>'
    )


def render_capture_timeline(presentation):
    counts = Counter(
        image.capture_day
        for image in presentation.dataset.images
        if image.capture_day
    )

    if not counts:
        return ""

    maximum = max(counts.values())

    rows = []

    for day, count in sorted(counts.items()):
        checkpoint()

        width = count / maximum * 100

        rows.append(
            '<div class="journey-timeline-row">'
            f'<span>{escape(day)}</span>'
            '<span class="journey-timeline-track">'
            f'<span style="width:{width:.3f}%"></span>'
            '</span>'
            f'<span>{count:,}</span></div>'
        )

    return (
        '<section class="journey-section">'
        '<h2>Capture timeline</h2>'
        '<div class="journey-timeline">'
        + "".join(rows)
        + '</div></section>'
    )


def render_itinerary(presentation):
    links = dict(presentation.image_links)
    pages = dict(presentation.image_pages)
    days = defaultdict(list)

    for image in presentation.dataset.images:
        checkpoint()
        days[image.capture_day or "Date unavailable"].append(image)

    if not days:
        return ""

    sections = []

    for day, images in sorted(days.items()):
        places = sorted({
            image.place
            for image in images
            if image.place
        })

        place_summary = (
            '<p>' + escape(", ".join(places)) + '</p>'
            if places else ""
        )

        entries = "".join(
            '<li><a href="'
            + escape(_anchor(image, links, pages), quote=True)
            + '">'
            + escape(image.name)
            + '</a></li>'
            for image in images
        )

        sections.append(
            '<details class="journey-day">'
            f'<summary>{escape(day)} '
            f'({len(images):,} images)</summary>'
            f'{place_summary}<ul>{entries}</ul></details>'
        )

    return (
        '<section class="journey-section">'
        '<h2>Daily itinerary</h2>'
        + "".join(sections)
        + '</section>'
    )


def render_journey_sections(presentation):
    if presentation is None:
        return ""

    dataset = presentation.dataset

    components = [
        '<section class="journey-summary" '
        'aria-label="Journey overview">',
        '<h2>Journey overview</h2>',
        '<div class="journey-metrics">',
        f'<span><strong>{len(dataset.images):,}</strong> Images</span>',
    ]

    groups = (
        _location_groups(dataset)
        if dataset.privacy.coordinates != "omit"
        else ()
    )

    if dataset.privacy.coordinates != "omit":
        components.extend([
            f'<span><strong>{dataset.mapped:,}</strong> Geotagged</span>',
            (
                '<span><strong>'
                f'{len(groups):,}'
                '</strong> Locations</span>'
            ),
        ])

    if dataset.privacy.capture_dates:
        components.append(
            f'<span><strong>{len(dataset.days):,}</strong> '
            'Capture days</span>'
        )

    components.append('</div></section>')

    if presentation.show_map:
        components.append(render_journey_map(presentation, groups=groups))

    if presentation.show_statistics:
        components.append(
            render_journey_statistics(presentation)
        )

    if presentation.show_elevation:
        components.append(
            render_journey_elevation(presentation)
        )

    if (
        presentation.show_timeline
        and dataset.privacy.capture_dates
    ):
        components.append(
            render_capture_timeline(presentation)
        )

    if (
        presentation.show_itinerary
        and dataset.privacy.capture_dates
    ):
        components.append(render_itinerary(presentation))

    return (
        '<div class="journey-content">'
        + "".join(components)
        + '</div>'
    )


JOURNEY_CSS = """
.journey-content {width:100%; max-width:1100px; margin:2rem auto;}
.journey-section,.journey-summary {margin:2rem 0;}
.journey-section h2,.journey-summary h2 {margin-bottom:.8rem;}
.journey-metrics {display:flex;flex-wrap:wrap;gap:.8rem;}
.journey-metrics span {
    flex:1 1 120px; padding:1rem;
    border:1px solid currentColor; border-radius:.6rem;
}
.journey-metrics strong {display:block;font-size:1.5em;}
.journey-map {display:block;width:100%;height:auto;}
.journey-map-background {fill:#e8edf0;}
.journey-grid {fill:none;stroke:#b4c3cc;stroke-width:.7;}
.journey-marker {fill:#2980b9;stroke:white;stroke-width:2;}
.journey-marker-number {
    fill:white;text-anchor:middle;
    font:600 9px sans-serif;pointer-events:none;
}
.journey-map a:hover .journey-marker,
.journey-map a:focus .journey-marker {
    fill:#16496b;stroke:#17242d;stroke-width:3;
}
.journey-track {
    fill:none;stroke:#218c4e;stroke-width:2.5;
    stroke-linecap:round;stroke-linejoin:round;
}
.journey-north {fill:#263d4c;text-anchor:middle;font:12px sans-serif;}
.journey-north-arrow {fill:#263d4c;}
.journey-note {font-size:.85em;opacity:.8;}
.journey-location,.journey-day {
    border-bottom:1px solid currentColor;
    padding:.6rem 0;
}
.journey-location:target {
    outline:2px solid #2980b9;
    outline-offset:4px;
}
.journey-location summary,.journey-day summary {cursor:pointer;}
.journey-location ul,.journey-day ul {columns:2;column-gap:2rem;}
.journey-timeline {display:grid;gap:.4rem;}
.journey-timeline-row {
    display:grid;grid-template-columns:100px 1fr 55px;
    align-items:center;gap:.7rem;font-size:.85em;
}
.journey-timeline-track {height:.7rem;background:#8495a633;}
.journey-timeline-track span {
    display:block;height:100%;background:#2980b9;
}
.journey-statistics {
    display:grid;grid-template-columns:1fr auto;
    gap:.4rem 1rem;
}
.journey-statistics dt,.journey-statistics dd {margin:0;}
.journey-elevation text {fill:#263d4c;font:12px sans-serif;}
.journey-thumbnail-frame {
    fill:white;stroke:#526b7b;stroke-width:1;
}
.journey-map-location image {
    pointer-events:none;
}
.journey-map-location:focus .journey-thumbnail-frame,
.journey-map-location:hover .journey-thumbnail-frame {
    stroke:#14628a;stroke-width:3;
}
.journey-location ul.journey-location-gallery {
    display:grid;
    grid-template-columns:repeat(auto-fill,minmax(116px,1fr));
    columns:auto;
    gap:10px;
    padding:0;
    list-style:none;
}
.journey-location-gallery > li a {
    display:flex;
    flex-direction:column;
    gap:4px;
    color:inherit;
    text-decoration:none;
}
.journey-location-gallery > li a:hover span {
    text-decoration:underline;
}
.journey-location-gallery > li img {
    display:block;
    width:100%;
    aspect-ratio:4/3;
    object-fit:cover;
    border-radius:5px;
}
.journey-location-gallery > li span {
    overflow-wrap:anywhere;
    font-size:.85em;
}
.journey-map-background {
    fill:#dbeaf2;
}
.journey-basemap path {
    fill:#e5e8d9;
    stroke:#9ba99e;
    stroke-width:.8;
    vector-effect:non-scaling-stroke;
}
.journey-map {
    touch-action:none;
    cursor:grab;
}
.journey-map.journey-dragging {
    cursor:grabbing;
}
.journey-map-location {
    cursor:pointer;
}
.journey-map-controls:not([hidden]) {
    display:flex;
    align-items:center;
    flex-wrap:wrap;
    gap:6px;
    margin:8px 0;
}
.journey-map-controls button {
    color:inherit;
    background:transparent;
    border:1px solid currentColor;
    border-radius:5px;
    padding:6px 12px;
    font:inherit;
    cursor:pointer;
}
.journey-map-status {
    margin-inline-start:auto;
    font-variant-numeric:tabular-nums;
}
.journey-map-credit {
    font-size:.75em;
    opacity:.75;
    text-align:right;
}
.journey-map:focus-visible {
    outline:2px solid #2980b9;
    outline-offset:3px;
}
.journey-map {
    background:#dbeaf2;
    overflow:hidden;
}
.journey-visible-group:not([hidden]) {
    margin:12px 0;
    padding:10px;
    border:1px solid currentColor;
    border-radius:6px;
}
.journey-visible-group summary {
    cursor:pointer;
    font-weight:600;
}
.journey-visible-group ul {
    max-height:240px;
    overflow:auto;
}
.journey-visible-group a {
    color:inherit;
}
.journey-map-location:focus-visible {
    outline:none;
}
.journey-map-location:focus-visible .journey-marker,
.journey-map-location:focus-visible .journey-thumbnail-frame {
    stroke:#14628a;
    stroke-width:3;
}
@media(max-width:600px) {
    .journey-location ul,.journey-day ul {columns:1;}
}
"""


def journey_disclosure_summary(presentation):
    """Describe the approved geographic disclosure policy."""
    if presentation is None:
        return ""

    policy = presentation.dataset.privacy

    lines = [
        f"Images: {len(presentation.dataset.images):,}",
        (
            "Coordinates: "
            + (
                "Omitted"
                if policy.coordinates == "omit"
                else "Exact"
                if policy.coordinates == "exact"
                else f"Approximate, {policy.precision} decimal places"
            )
        ),
    ]

    for key, label in (
        ("capture_dates", "Capture dates"),
        ("capture_times", "Capture times (UTC)"),
        ("place_names", "Place names"),
        ("filenames", "Image filenames"),
        ("altitude", "Elevation"),
        ("recorded_track", "GPX track"),
    ):
        lines.append(
            label + ": "
            + ("Included" if getattr(policy, key) else "Omitted")
        )

    return "\n".join(lines)


def make_journey_document(
    observations, privacy, title, introduction="",
    *, track=None, output_format="folder", presentation_options=None,
):
    """Adapt qualified observations to the existing website publisher."""
    from dataclasses import replace

    from kim_journey_publication import geographic_dataset
    from kim_process import identity
    from kim_story_publication import (
        StoryDocument,
        StoryElement,
        validate_document,
    )

    admitted = tuple(
        observation
        for observation in observations
        if not observation.error
    )

    if not admitted:
        raise ValueError("No qualified images to publish")

    for observation in admitted:
        checkpoint()

        if not observation.is_current():
            raise ValueError(
                "An image or its metadata changed. Refresh the journey."
            )

    dataset = geographic_dataset(
        admitted, privacy, track
    )

    elements = []
    links = []

    for number, (observation, public_image) in enumerate(
        zip(admitted, dataset.images, strict=True), 1
    ):
        checkpoint()

        element_id = public_image.identifier

        caption = " · ".join(
            value
            for value in (
                public_image.place,
                public_image.capture_day,
            )
            if value
        )

        elements.append(StoryElement(
            kind="image",
            id=element_id,
            caption=caption,
            source=observation.path,
            source_identity=tuple(identity(observation.path)),
            output_image=f"images/{number:04d}.jpg",
            thumb_image=f"thumbs/{number:04d}.jpg",
        ))

        links.append(
            (public_image.identifier, element_id)
        )

    # No geographic content is extracted by the existing
    # image encoder. Only the qualified dataset is rendered.

    document = StoryDocument(
        title=title.strip() or "Image journey",
        introduction=introduction,
        publication_type="travelogue",
        style="classic",
        hide_filenames=not privacy.filenames,
        elements=tuple(elements),
        show_captions=True,
        output_format=output_format,
        show_photo_metadata=False,
        journey_presentation=JourneyPresentation(
            dataset,
            image_links=tuple(links),
            **dict(presentation_options or {}),
            source_observations=admitted,
            track_source=(
                (str(track["path"]), track["identity"])
                if privacy.recorded_track else None
            ),
        ),
    )

    for observation in admitted:
        checkpoint()

        if not observation.is_current():
            raise ValueError(
                "An image or its metadata changed during preparation."
            )

    validate_document(document)
    return document


def attach_journey_presentation(
    document, observations, privacy, *,
    track=None, show_map=True, show_timeline=True,
    show_itinerary=True, show_location_captions=True,
):
    """Attach geographic content without changing editorial composition."""
    from dataclasses import replace
    from kim_journey_publication import geographic_dataset

    by_path = {
        observation.path: observation
        for observation in observations
    }

    admitted = []
    elements = []

    for element in document.elements:
        checkpoint()

        if element.kind != "image":
            continue

        observation = by_path.get(element.source)

        if observation is None or observation.error:
            continue

        if not observation.is_current():
            raise ValueError(
                "Image or metadata changed; refresh geographic content."
            )

        admitted.append(observation)
        elements.append(element)

    dataset = geographic_dataset(admitted, privacy, track)

    links = tuple(
        (image.identifier, element.id)
        for image, element in zip(
            dataset.images, elements, strict=True
        )
    )

    presentation = JourneyPresentation(
        dataset,
        show_map=show_map,
        show_timeline=show_timeline,
        show_itinerary=show_itinerary,
        show_location_captions=show_location_captions,
        image_links=links,
        source_observations=tuple(admitted),
        track_source=(
            (str(track["path"]), track["identity"])
            if privacy.recorded_track else None
        ),
    )

    return replace(
        document,
        journey_presentation=presentation,
        hide_filenames=not privacy.filenames,
    )


def presentation_image_details(presentation, element_id):
    if presentation is None:
        return ""

    image = presentation.images_by_element.get(element_id)

    if image is None:
        return ""

    parts = []

    if presentation.show_location_captions:
        values = [
            image.place,
            image.capture_day,
        ]

        caption = " · ".join(
            value for value in values if value
        )

        if caption:
            parts.append(
                '<p class="journey-image-caption">'
                + escape(caption)
                + '</p>'
            )

    if presentation.show_map and image.position is not None:
        parts.append(
            '<p class="journey-image-location">'
            '<a href="#'
            + escape(presentation.anchor_prefix, quote=True)
            + 'journey-location-'
            + escape(image.identifier, quote=True)
            + '">Show on journey map</a></p>'
        )

    return "".join(parts)


def render_journey_statistics(presentation):
    """Summarize only information approved for public disclosure."""
    from kim_statistics import distance_metres

    dataset = presentation.dataset
    units = _preferred_units(presentation)
    items = []

    if dataset.privacy.capture_dates and dataset.days:
        from datetime import date

        first = date.fromisoformat(dataset.days[0])
        last = date.fromisoformat(dataset.days[-1])

        items.extend([
            ("First capture date", first.isoformat()),
            ("Last capture date", last.isoformat()),
            ("Calendar span", f"{(last - first).days + 1:,} days"),
        ])

    if dataset.track:
        distance = 0.0
        count = 0

        for segment in dataset.track.segments:
            checkpoint()

            count += len(segment)

            distance += sum(
                distance_metres(first[0], second[0])
                for first, second in zip(
                    segment, segment[1:]
                )
            )

        items.extend([
            ("Track segments", f"{len(dataset.track.segments):,}"),
            ("Track points", f"{count:,}"),
            ("Track distance", _format_distance(distance, units)),
        ])

    if dataset.privacy.altitude:
        elevations = [
            image.altitude
            for image in dataset.images
            if image.altitude is not None
        ]

        if dataset.track:
            elevations.extend(
                altitude
                for segment in dataset.track.segments
                for _, altitude, _ in segment
                if altitude is not None
            )

        if elevations:
            items.extend([
                ("Lowest elevation", _format_elevation(min(elevations), units, decimals=1)),
                ("Highest elevation", _format_elevation(max(elevations), units, decimals=1)),
            ])

    if not items:
        return ""

    return (
        '<section class="journey-section">'
        '<h2>Journey statistics</h2>'
        '<dl class="journey-statistics">'
        + "".join(
            f'<dt>{escape(label)}</dt><dd>{escape(value)}</dd>'
            for label, value in items
        )
        + '</dl></section>'
    )


def render_journey_elevation(presentation):
    """Render bounded elevation geometry from disclosed recorded tracks."""
    from kim_statistics import distance_metres
    from kim_journey import elevation_display_bins

    dataset = presentation.dataset
    units = _preferred_units(presentation)

    if not dataset.privacy.altitude or not dataset.track:
        return ""

    segments = []
    elevations = []
    cumulative = 0.0

    for index, segment in enumerate(dataset.track.segments):
        checkpoint()

        samples = []
        previous = None

        for position, altitude, _ in segment:
            checkpoint()

            if previous is not None:
                cumulative += distance_metres(
                    previous, position
                )

            samples.append(
                (cumulative, altitude, None)
            )

            if altitude is not None:
                elevations.append(altitude)

            previous = position

        segments.append((str(index), tuple(samples)))

    if not elevations or cumulative <= 0:
        return ""

    low, high = min(elevations), max(elevations)
    span = max(high - low, 1.0)

    width, height = 960, 250
    left, top = 58, 20
    plot_width, plot_height = 870, 185

    def y(value):
        return top + plot_height * (
            1 - (value - low) / span
        )

    # Reuse the native elevation graph's bounded aggregation.
    _, bins = elevation_display_bins(tuple(segments), 870)

    geometry = []
    previous = None

    for column, minimum, maximum, last, _, connected in bins:
        x = left + column / 869 * plot_width

        if minimum is None or maximum is None:
            previous = None
            continue

        geometry.append(
            f'<path d="M{x:.2f} {y(minimum):.2f}'
            f'V{y(maximum):.2f}"/>'
        )

        if previous is not None and connected:
            old_x, old_y = previous

            geometry.append(
                f'<path d="M{old_x:.2f} {old_y:.2f}'
                f'L{x:.2f} {y(last):.2f}"/>'
            )

        previous = (x, y(last))

    zero_unit = (
        ("mi" if cumulative / 0.3048 >= 5280 else "ft")
        if units == "imperial"
        else ("km" if cumulative >= 1000 else "m")
    )

    return (
        '<section class="journey-section">'
        '<h2>Elevation profile</h2>'
        '<svg class="journey-map journey-elevation" '
        f'viewBox="0 0 {width} {height}" '
        'role="img" aria-label="GPX elevation profile">'
        f'<rect class="journey-map-background" width="{width}" '
        f'height="{height}" rx="12"/>'
        f'<g class="journey-grid"><path d="M{left} {top}'
        f'V{top + plot_height}H{left + plot_width}"/></g>'
        f'<text x="8" y="{top + 10}">{_format_elevation(high, units, decimals=0)}</text>'
        f'<text x="8" y="{top + plot_height}">{_format_elevation(low, units, decimals=0)}</text>'
        f'<text x="{left}" y="232">0 {zero_unit}</text>'
        f'<text x="{left + plot_width}" y="232" '
        f'text-anchor="end">{_format_distance(cumulative, units, compact=True)}</text>'
        '<g class="journey-track">'
        + "".join(geometry)
        + '</g></svg></section>'
    )



def prepare_geographic_presentation(
    paths, privacy, options=None, *,
    known=None, identifiers=None, progress=None,
):
    """Prepare shared geographic content using current observations."""
    from kim_statistics import inspect_images
    from kim_journey_publication import geographic_dataset

    paths = tuple(paths)
    known = known or {}
    options = dict(options or {})

    current = {}

    for path in paths:
        checkpoint()
        observation = known.get(path)

        if observation is not None and observation.is_current():
            current[path] = observation

    missing = tuple(
        path for path in paths if path not in current
    )

    if missing:
        reused = len(current)

        def report(done, total, detail):
            if progress is not None:
                progress(
                    reused + done, len(paths), detail
                )

        for observation in inspect_images(
            missing, progress=report
        ):
            current[observation.path] = observation

    admitted = []

    for path in paths:
        checkpoint()

        observation = current.get(path)

        if observation is None or observation.error:
            continue

        if not observation.is_current():
            raise ValueError(
                "Image or metadata changed during geographic preparation."
            )

        admitted.append(observation)

    dataset = geographic_dataset(admitted, privacy)

    if identifiers is None:
        identifiers = {
            path: f"gallery-image-{index}"
            for index, path in enumerate(paths, 1)
        }

    links = tuple(
        (image.identifier, identifiers[observation.path])
        for image, observation in zip(
            dataset.images, admitted, strict=True
        )
    )

    presentation = JourneyPresentation(
        dataset,
        image_links=links,
        source_observations=tuple(admitted),
        **options,
    )

    return presentation, current



def validate_journey_sources(presentation):
    """Reject stale geographic data at existing publication gates."""
    from kim_process import identity

    if presentation is None:
        return

    for observation in presentation.source_observations:
        checkpoint()

        if not observation.is_current():
            raise ValueError(
                "Geographic source or sidecar changed after review: "
                + observation.path
            )

    if presentation.track_source is not None:
        path, approved = presentation.track_source

        if identity(path) != approved:
            raise ValueError(
                "GPX track changed after review."
            )
