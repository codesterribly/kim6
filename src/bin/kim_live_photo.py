"""Read-only Apple Live Photo association within a caller-supplied MOV inventory."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
import json
import os
from pathlib import Path
import time
from typing import Iterable

from kim_heic_native import Container, LIMIT as HEIC_LIMIT, Unsupported
from kim_location import descriptor_identity, location_process, unique_object
from kim_metadata_reader import MetadataEntry, MetadataReadError, parse_exiftool_json
from kim_preview import identity, inspection_path
from kim_process import ProcessError

MAX_CANDIDATES = 32
MAX_RESOURCE_BYTES = 128 * 1024 * 1024
_MOV_KEY = "com.apple.quicktime.content.identifier"
_STILL_PATH = {"JPEG": "JPEG-APP1-IFD0-ExifIFD-MakerNotes",
               "HEIC": "MOV-Meta-ItemInformation-EXIF-IFD0-ExifIFD-MakerNotes"}
_MOV_PATHS = {"MOV-Movie-Meta-Keys", "MOV-Movie-UserData-Meta-Keys"}


@dataclass(frozen=True)
class Resource:
    path: str
    identity: tuple[int, ...] = ()
    file_type: str = ""
    identifiers: tuple[MetadataEntry, ...] = ()
    timing: tuple[MetadataEntry, ...] = ()
    status: str = ""
    reason: str = ""

    @property
    def identifier(self) -> str | None:
        return self.identifiers[0].value if self.identifiers and not self.status else None


@dataclass(frozen=True)
class Association:
    status: str
    reason: str
    still: Resource
    candidates: tuple[Resource, ...] = ()
    companion: Resource | None = None


def _probe(args: list[str], fd: int, deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("Live Photo inspection deadline elapsed.")
    os.lseek(fd, 0, os.SEEK_SET)
    response = location_process(args, stdin=fd, limit=256 * 1024, timeout=min(10, remaining))
    if response.returncode or response.stderr.strip():
        raise ValueError(response.stderr.strip()[:512] or "Resource inspection failed.")
    return response.stdout


def _primary_exif(fd: int) -> bool:
    size = os.fstat(fd).st_size
    if size > HEIC_LIMIT:
        return False
    try:
        inventory = Container(os.pread(fd, size, 0)).inventory
    except Unsupported:
        return False
    exif = [item.item_id for item in inventory.items if item.kind == b"Exif"]
    if len(exif) != 1:
        return False
    links = [targets for kind, src, targets in inventory.references
             if kind == b"cdsc" and src == exif[0]]
    return links == [(inventory.primary,)]


def _validate_movie(fd: int, deadline: float, ids: tuple[MetadataEntry, ...]) -> tuple[str, str]:
    # ExifTool normalizes QuickTime key prefixes. Require independent
    # evidence for the exact movie-level mdta key and a video stream.
    movie_info = json.loads(_probe([
        "ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "fd",
        "-enable_drefs", "0", "-threads", "1", "-err_detect", "explode",
        "-max_pixels", "32000000", "-count_frames", "-show_entries",
        f"format_tags={_MOV_KEY}:stream=codec_type,width,height,nb_frames,nb_read_frames:"
        "stream_disposition=attached_pic", "-of", "json", "fd:"
    ], fd, deadline), object_pairs_hook=unique_object)
    exact = movie_info.get("format", {}).get("tags", {}).get(_MOV_KEY)
    streams = movie_info.get("streams", [])
    if not any(s.get("codec_type") == "video" and s.get("width", 0) > 0
               and s.get("height", 0) > 0 and not s["disposition"]["attached_pic"]
               and int(s.get("nb_frames", 0)) > 0
               and s.get("nb_read_frames") == s.get("nb_frames") for s in streams):
        return "unsupported representation", "No qualified MOV video track."
    elif ids and exact is None:
        return "unverified candidate", "Exact movie-level Apple key is absent."
    elif ids and any(e.value != exact for e in ids):
        return "conflicting identifiers", "Movie identifier observations disagree."
    return "", ""


def _validate_still(fd: int, deadline: float, kind: str) -> None:
    # JPEG's decoder may synthesize an EOI. Treat its warnings as
    # incomplete-image evidence. HEIC codecs can emit benign warnings.
    demuxer = ["-f", "jpeg_pipe"] if kind == "JPEG" else ["-f", "mov", "-enable_drefs", "0"]
    decoded = _probe(["ffmpeg", "-v", "warning" if kind == "JPEG" else "error",
                      "-xerror", "-err_detect", "explode", "-max_pixels", "32000000",
                      "-threads", "1", "-protocol_whitelist", "fd", *demuxer,
                      "-i", "fd:", "-map", "0:v:0", "-frames:v", "1", "-threads", "1",
                      "-f", "framehash", "-"], fd, deadline)
    if not any(line.startswith("0,") for line in decoded.splitlines()):
        raise ValueError("Still resource has no decodable image.")


def _inspect(path: str, movie: bool, deadline: float) -> Resource:
    stamp = ()
    kind = ""
    ids = ()
    timing = ()
    try:
        stamp = tuple(identity(path))
        if stamp[2] > MAX_RESOURCE_BYTES:
            return Resource(path, stamp, status="unsupported representation",
                            reason="Resource exceeds 128 MiB inspection limit.")
        with inspection_path(path) as (_, fd):
            if tuple(descriptor_identity(fd)) != stamp:
                raise ValueError("Resource changed before inspection.")
            atime = os.fstat(fd).st_atime_ns
            args = ["exiftool", "-j", "-D", "-n", "-a", "-G0:1:3:4:5",
                    "-FileType", "-ContentIdentifier", "-ImageWidth", "-ImageHeight",
                    "-Warning", "-Error"]
            if movie:
                args.extend(["-ee", "-StillImageTime", "-SampleTime"])
            payload = _probe([*args, "--", "-"], fd, deadline)
            # Reject indistinguishable JSON keys before invoking the shared entry parser.
            json.loads(payload, object_pairs_hook=unique_object)
            meta = parse_exiftool_json(payload, source_aliases={"-": path})[path]
            if meta.error or meta.warnings:
                raise ValueError(meta.error or meta.warnings[0])
            types = [entry.value for entry in meta.values_for("FileType")
                     if "Main" in entry.groups and entry.groups[0] == "File"]
            if len(types) != 1:
                raise ValueError("Missing or ambiguous physical file type.")
            kind = types[0]
            status = reason = ""
            if (movie and kind != "MOV") or (not movie and kind not in _STILL_PATH):
                status, reason = "unsupported representation", f"Unsupported {kind} resource."
            elif movie:
                ids = tuple(e for e in meta.values_for("ContentIdentifier")
                            if e.groups[:3] == ("QuickTime", "Keys", "Main")
                            and e.groups[-1] in _MOV_PATHS and e.tag_id == "content.identifier")
                markers = [e for e in meta.values_for("StillImageTime")
                           if e.groups[0] == "QuickTime" and e.groups[-1].endswith("-mebx")
                           and e.tag_id == "still-image-time"]
                # ExifTool associates sample time with a track and embedded document.
                samples = {e.groups[:3] for e in markers}
                timing = tuple(markers + [e for e in meta.values_for("SampleTime")
                                          if e.groups[:3] in samples])
                status, reason = _validate_movie(fd, deadline, ids)
            else:
                ids = tuple(e for e in meta.values_for("ContentIdentifier")
                            if e.groups[:3] == ("MakerNotes", "Apple", "Main")
                            and e.groups[-1] == _STILL_PATH[kind] and e.tag_id == 17)
                if not all(any(isinstance(e.value, int) and e.value > 0 and "Main" in e.groups
                               and e.groups[0] == "File" for e in meta.values_for(tag))
                           for tag in ("ImageWidth", "ImageHeight")):
                    raise ValueError("Missing still-image dimensions.")
                _validate_still(fd, deadline, kind)
                if kind == "HEIC" and ids and not _primary_exif(fd):
                    status, reason = "unsupported representation", "Cannot bind the EXIF item to the primary HEIC image."
            if any(not isinstance(e.value, str) or not 1 <= len(e.value) <= 256
                   or not e.value.isprintable() or e.value.strip() != e.value for e in ids):
                raise ValueError("Invalid embedded content identifier.")
            if len({e.value for e in ids}) > 1:
                status, reason = "conflicting identifiers", "Distinct identifiers within one resource."
            if (tuple(descriptor_identity(fd)) != stamp or tuple(identity(path)) != stamp
                    or os.fstat(fd).st_atime_ns != atime):
                raise ValueError("Resource changed during inspection.")
        return Resource(path, stamp, kind, ids, timing, status, reason)
    except ProcessError:
        raise
    except FileNotFoundError as exc:
        status = "unsupported representation" if exc.filename in ("ffmpeg", "ffprobe", "exiftool") else "malformed resource"
        return Resource(path, stamp, kind, ids, timing, status, str(exc))
    except (ValueError, OSError, MetadataReadError, KeyError, TypeError) as exc:
        return Resource(path, stamp, kind, ids, timing, "malformed resource", str(exc))


def recognize_live_photo(still: str | Path, candidates: Iterable[str | Path]) -> Association:
    """Inspect only this explicit inventory. A match describes this observation, not publication authority."""
    if isinstance(candidates, (str, bytes, Path)):
        raise TypeError("Supply an iterable of candidate paths.")
    names = list(islice(candidates, MAX_CANDIDATES + 1))
    source_path = os.path.abspath(still)
    if len(names) > MAX_CANDIDATES:
        return Association("unsupported representation", "More than 32 supplied MOV candidates.",
                           Resource(source_path))
    deadline = time.monotonic() + 60
    source = _inspect(source_path, False, deadline)
    if source.status:
        return Association(source.status, source.reason, source)
    observations = tuple(_inspect(path, True, deadline)
                         for path in dict.fromkeys(os.path.abspath(p) for p in names))
    matches = {r.identity[:2]: r for r in observations
               if source.identifier and r.identifier == source.identifier}
    # Recheck pathname bindings across the complete inventory before a positive result.
    for r in (source, *observations):
        if not r.status:
            try:
                stable = tuple(identity(r.path)) == r.identity
            except (ValueError, OSError):
                stable = False
            if not stable:
                return Association("malformed resource", "Resource changed during candidate inspection.",
                                   source, observations)
    if len(matches) > 1:
        return Association("ambiguous association", "Multiple MOV resources share the still identifier.",
                           source, observations)
    for r in observations:
        if r.status:
            return Association(r.status, r.reason, source, observations)
    if len(matches) == 1:
        return Association("verified pair", "Matching embedded identifiers in the supplied inventory.",
                           source, observations, next(iter(matches.values())))
    if not observations:
        return Association("no companion", "No MOV resource supplied.", source)
    if source.identifier and all(r.identifier for r in observations):
        return Association("conflicting identifiers", "No supplied movie identifier matches the still.",
                           source, observations)
    return Association("unverified candidate", "Association lacks matching embedded identifiers.",
                       source, observations)
