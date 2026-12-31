
# Image and Video Format Support

KIMng uses the installed ImageMagick 7 build, ExifTool, FFmpeg, and ffprobe. A recognizable extension does not guarantee that a decoder or encoder is available. KIMng checks required capabilities and validates generated output; if an encoder is unavailable, the operation fails rather than silently selecting another format.

## Image Formats

| Format | Reading | Writing | Important limitations |
|---|---|---|---|
| JPEG/JPG/JFIF | ImageMagick JPEG decoder | JPEG encoder; compression and conversion menus | Lossy compression. Progressive/baseline scans and Huffman optimization are JPEG-specific. JFIF is a JPEG variant. |
| PNG | ImageMagick PNG decoder | PNG encoder | Standard PNG conversion does not imply APNG animation support. Embedded ICC profiles are handled where supported. |
| APNG | PNG animation control detection and FFmpeg/ffprobe inspection | FFmpeg APNG conversion and animation creation | The dedicated backend paths validate frames, timing, and looping. APNG availability is operation-specific; do not treat the presence of these paths as blanket support in the graphical interface. The creator requires 2–360 single-frame images and normalizes them to a transparent canvas. **Animated APNG input is refused by Resize and Web Export** because an ImageMagick decoder may expose only the first frame. Normal still PNG remains supported. |
| GIF | ImageMagick GIF decoder | GIF encoder; `animate` creates GIF animations | Indexed color; frame count, delays, and looping are validated for animation operations. |
| TIFF/TIF | ImageMagick TIFF decoder | TIFF encoder; `tiffjoin` creates multi-page files | Multiple pages are supported where the selected operation permits them. Qualified explicit lossless compression choices are Uncompressed (`none`), LZW (`lzw`), ZIP (`zip`), Zstd (`zstd`), LZMA (`lzma`), and RLE/PackBits (`rle`), covering unsigned 8/16-bit RGB and grayscale with optional unassociated alpha and ICC preservation. JPEG (`jpeg`) is lossy (quality 90) and limited to single opaque 8-bit images. BZip and JPEG2000 fall back to uncompressed in libtiff 4.7.1, WebP is lossy and 8-bit RGB/RGBA-only, Zstd ignores `tiff:predictor=2`, and Group4 is bilevel-only; these remain blocked from general Convert compression choices. |
| BMP/DIB | ImageMagick BMP decoder | BMP encoder; menu selects BMP5 | Normally single-frame. DIB is treated as a BMP alias; no general ICC guarantee. |
| WebP | ImageMagick WebP decoder when installed | Runtime-probed WebP encoder | May contain animation; frame and ICC handling depend on the coder and operation. |
| AVIF | ImageMagick AVIF coder/delegate when installed | Runtime-probed AVIF encoder (`heif-enc` 1.23.4 for explicit controls) | Support depends on the installed AV1 delegate. Multi-frame and ICC handling are checked where applicable. Custom AVIF transparency with exact alpha verification is qualified for 8-bit or lower sources to 8-bit AVIF, 10-bit sources to 10- or 12-bit AVIF, and 12-bit sources to 12-bit AVIF. Other depth combinations (including 8-bit or 16-bit RGBA sources to 10- or 12-bit AVIF) remain blocked to preserve exact alpha values. Opaque grayscale inputs with matching grayscale ICC profiles are encoded as 8-, 10-, or 12-bit monochrome AVIF with exact ICC preservation. |
| HEIC/HEIF | ImageMagick HEIC/HEIF decoder when installed | Runtime-probed HEIC encoder (`heif-enc` 1.23.4 / `x265` for explicit controls) | May contain multiple images. No silent substitution with AVIF or JPEG. Custom lossy HEIC transparency remains blocked because the installed `x265` encoder lacks independent `lossless-alpha` control and alters alpha samples even at quality 100. Opaque grayscale inputs with matching grayscale ICC profiles are encoded as 8-, 10-, or 12-bit monochrome HEIC with exact ICC preservation. |
| JPEG XL (JXL) | Reference `djxl` decoder for supported conversions | Reference `cjxl` encoder for supported conversions | The reference codec path also requires `jxlinfo`. Codec tools are optional for general installation. Unsupported inputs and invalid outputs are rejected. |
| JPEG 2000 (JP2/J2K/JPC/J2C) | ImageMagick JPEG 2000 coder/delegate | Runtime-probed JPEG 2000 encoder | JP2 offers lossless/lossy modes; lossless uses delegate `rate=1`. Lossy quality is codec-specific, not equivalent to JPEG quality. |
| ICO/CUR | ImageMagick icon decoder when installed | Custom conversion if writing is supported | Files may contain several icon sizes or images. Do not assume a lossless single-image round trip. |
| PNM family (PBM/PGM/PPM/PAM/PNM) | ImageMagick decoder | Available PNM coders | Typically still images with limited profile and metadata support. |
| SVG/SVGZ | Rasterized through isolated resvg rendering | Coder-dependent; conversion is primarily raster-oriented | Rasterization loses vector structure. SVG processing requires the qualified renderer and its isolation safeguards. |
| PDF | ImageMagick PDF delegate when local policy allows | Validated PDF output; `album` and `print` generate PDFs | Page count and layout are checked. Untrusted PDF input remains subject to local delegate/security policy. |
| XCF | Optional native GIMP 3 rendering | Raster conversion outputs | Visible composite only. Editable layers and document structure remain in the original. Output precision and transparency depend on the target. |
| PSD | KIMng Photoshop source preparation for supported photo workflows | No PSD output | Supported 8- or 16-bit RGB, grayscale, or profiled CMYK PSD input, subject to canvas and decoding limits. Layers are rendered, not retained as an editable document. Recipes require a supported output format. |
| PSB | Rejected | Not supported | Large Photoshop Document (PSB) files are explicitly refused; do not assume they are interchangeable with PSD. |
| DDS | ImageMagick DDS decoder (signature fallback where ExifTool does not recognize DDS) | ImageMagick DDS encoder (single surface, no mipmaps) | Convert writes lossy 8-bit `DXT1` (opaque) or `DXT5` (alpha) by default, or lossless uncompressed 24-bit RGB (`DDPF_RGB`) / 32-bit RGBA (`DDPF_RGB\|DDPF_ALPHAPIXELS`) via `--dds-compression none` / the Convert **DDS compression** selector. Odd dimensions are verified for both modes. `ImageMagick 7.1.2-31` silently falls back to `DXT1`/`DXT5` for `dxt3`, `bc4`, `bc5`, and `bc7`; those modes remain blocked. |
| Radiance HDR / OpenEXR | Coder-dependent decoder | Coder-dependent encoder | Direct conversion and slideshow workflows reject HDR/OpenEXR input. No automatic HDR-to-SDR tone mapping is promised. Radiance RGBE (`.hdr`) output remains blocked on the installed non-HDRI `ImageMagick 7.1.2-31 Q16` build, which hard-clips values above nominal SDR white (`1.0`) to `1.0` and applies gamma linearization to linear float inputs (`0.18 → 0.02710`, `0.50 → 0.21387`) while writing `GAMMA=1` and zeroed `PRIMARIES`. |
| Camera RAW (DNG, CR2/CR3, NEF, ARW, RAF, ORF, RW2, others) | Installed ImageMagick RAW delegate, if available | No dedicated RAW development or output workflow | Demosaicing and color depend on the delegate. RAW metadata editing is rejected; conversion must not overwrite RAW originals. Use a dedicated RAW processor for development. |

## Photoshop PSD Inputs

KIMng accepts supported Photoshop PSD files as **read-only sources** for applicable image actions, including Recipes and supported publication workflows. **PSB is not supported.** PSD preparation accepts supported 8- and 16-bit grayscale, RGB and profiled CMYK documents within its limits of 30,000 pixels per dimension, 100 megapixels, and a 2 GiB source-file size. A PSD is prepared as a rendered image for processing. This is not an editable Photoshop round trip: layers and other document-specific structure are not reproduced in the derivative.

**Recipes never save PSD output.** If a recipe cannot determine an output format for a PSD, the Run a Recipe preflight stops and offers **Fix recipe…**, where **Convert Format** can be added and a supported format selected. KIMng does not automatically substitute JPEG or PNG. PSD source bytes remain unchanged.

For direct PSD-to-PDF conversion, `python3 kim_convert.py --format pdf --strip-metadata -- DOCUMENT.psd` is supported. The `--strip-metadata` conversion flag is not available for arbitrary formats or non-PSD inputs. Other metadata-removal workflows use the dedicated `stripmeta` action.

Some PSDs contain CMYK data, transparency, embedded ICC profiles, or higher bit depths. KIMng checks source and output capabilities and applies operation-specific profile, alpha, and precision handling. The output's format and properties must be inspected rather than assuming the source document's characteristics will be preserved identically.

For the full workflow, see [Recipes](RECIPES.md#review-changes-publication-safety-and-collision-handling).

## GIMP XCF Inputs

GIMP 3 is optional. When installed, KIMng can render an XCF document
to its visible composite for supported Convert operations. The original
XCF remains unchanged. Layers, masks, text and other editable structures
are not retained in raster derivatives.

GIMP determines whether the installed version can read a particular
XCF version. KIMng checks the document dimensions, precision and
resource limits before rendering.

Floating-point XCF to EXR uses 32-bit linear sRGB with premultiplied
alpha. Other raster outputs may reduce precision or clip values outside
the supported range. Review Changes discloses applicable limitations.

GIF87 cannot retain transparency or ICC profiles. Transparent pixels
are composited onto the reviewed background, and profiled RGB colors
are converted to sRGB. CUR output uses a top-left hotspot when no
hotspot is available.

The native conversion matrix covers 8-bit, 16-bit and floating-point
XCF fixtures. Run it from the repository root with
`KIMNG_XCF_REPORT` set to the desired JSON report path and
`PYTHONPATH=src/bin:tests`, then execute
`python3 tests/test_xcf_conversion_matrix.py`.

## Frame Preservation

The supported operation must be considered separately from a format's advertised read or write capability. A backend processing path, an encoder listed by FFmpeg or ImageMagick, or a CLI argument does not by itself establish that the corresponding graphical workflow is available. Disabled or rejected operations must remain blocked rather than silently producing a different result.

KIMng distinguishes still images, animations, and multi-page documents. Conversion rejects known frame loss rather than silently flattening unsupported animations. APNG has a dedicated FFmpeg path; other multi-frame formats depend on the installed coder and the selected action.

Operations that preserve frames validate expected input and output frame counts. A format's ability to contain multiple frames does not guarantee that every KIMng operation supports them.

**Animation-specific boundaries:** Animated GIF conversion checks frame delays and looping. APNG conversion has a dedicated FFmpeg path and checks animation control information. Animated WebP and other multi-frame formats require suitable installed coders and action-specific validation; do not assume that an ordinary resize or web export preserves every animation property. **Resize and Web Export refuse animated APNG rather than publish a flattened still image.** This applies even when the file is named `.png` rather than `.apng`. Nonanimated PNGs work normally. Failed or unsupported operations leave existing source files untouched.

Direct conversion refuses multi-image AVIF/HEIC inputs and animated WebP conversion to non-WebP output rather than risking unsupported frame handling.

Multi-page TIFF and PDF inputs are documents rather than timed animations. Converting a multi-page or animated source to a single-image format is refused where frames would otherwise be discarded.

## HDR and Motion Photos

HDR gain maps, embedded Motion Photo video and auxiliary image
representations require operation-specific handling.

Supported preservation workflows inspect auxiliary content before
processing. Review Changes identifies whether a requested operation
can preserve the relevant components, requires an explicitly disclosed
partial-preservation method, or must be blocked.

Support depends on the actual container structure, not simply the
camera manufacturer or filename extension. A supported JPEG decoder
does not establish support for every HDR or Motion Photo representation.

When creating a derivative in another format, auxiliary components may
not be transferable. Inspect the warnings before approving conversion.

Unsupported or corrupt representations are not silently treated as
ordinary still images when the requested operation requires preserving
their auxiliary content.

## Color Profiles and Metadata

Color handling depends on the selected action, usable ICC profiles, and output coder. Web export supports ICC-managed conversion to sRGB or preservation of compatible embedded profiles. Other actions have their own profile and metadata rules.

The default web-export color mode targets sRGB; `--web-color preserve` instead requests retention of a usable, compatible input profile. ICC validation cannot manufacture a profile that an encoder does not support, and color conversion may be rejected rather than silently drop a required profile. JPEG baseline/progressive scans and Huffman optimization are separate from ICC handling. KIMng does not promise automatic HDR-to-SDR tone mapping or universally lossless CMYK-to-RGB conversion. Metadata preservation also varies by format. GPS-only removal targets recognized coordinates but does not guarantee complete location anonymization. AI-only removal targets recognized AI-generation fields but may leave generator-specific metadata. Neither selective mode is equivalent to the full-strip operation. Full stripping removes ordinary metadata but intentionally retains ICC color profiles and EXIF Orientation to preserve essential image characteristics. Even full stripping cannot guarantee complete removal of signed C2PA / Content Credentials.

See [Web export](commandconfig.md#webexport) for color options and [File handling](commandconfig.md#output-and-file-handling) for preservation behavior.

### Exact-source EXIF IFD0 editing (F09)

Exact-source ASCII `IFD0:Artist`, `IFD0:Copyright`, `IFD0:ImageDescription`,
`IFD0:Software`, `IFD0:DocumentName`, `IFD0:HostComputer`, and
`IFD0:ProcessingSoftware` editing is qualified for create-only **JPEG** and
**TIFF** derivatives with strict encoded-data verification
(`JPEGMetadataVerification` and TIFF compressed-payload equality). **PNG**
remains blocked because creating a new `eXIf` chunk introduces
`File:ExifByteOrder` under strict metadata-scope verification. **WebP**,
**AVIF**, and **HEIC** remain blocked for exact-source `IFD0` editing because
adding EXIF items/chunks changes container topology rejected by the strict
payload verifiers.

### GPS metadata writer restrictions

GPS edits and precision reduction are limited to verified, nonanimated still JPEG, PNG, WebP, TIFF, HEIC/HEIF, or AVIF images whose extensions match their detected formats. Progressive JPEG is refused by the GPS writer because the current container verifier cannot preserve its scan structure. Animated PNG (APNG), animated WebP, PSD, camera RAW, and other unsupported containers remain read-only for these GPS changes. KIMng does not silently transcode a source to make it writable.

Progressive JPEG restrictions also apply to the metadata-writing paths used by `stripmeta`, `copyright`, `capturedate`, `timeshift`, and `datesync` when safe container verification is required.

Selective PNG metadata stripping (`stripmeta --mode gps` or `--mode ai`) refuses PNG files containing any `eXIf` chunk, not just malformed chunks. Other PNG metadata operations reject unsupported or malformed `eXIf` structures where applicable. These restrictions are operation-specific: format decoding and image conversion are distinct from safe metadata editing.


Independent map editing does not change the supported
GPS-writing formats. An image can be inspected even when
its container is not eligible for GPS modification.

Advanced altitude and image direction fields use the same
GPS writer restrictions and validation as coordinate
assignment. The writer validates the proposed values and
their references before publication.

Untouched images in a map-editing selection do not require
a GPS metadata modification and do not produce derivative
copies merely because another image was relocated.

## Video Formats and Encoders

KIMng uses FFmpeg for H.264 (`libx264`) and H.265 (`libx265`) video. AV1 prefers `libsvtav1` and uses `libaom-av1` when SVT-AV1 is unavailable; it does not substitute another codec if AV1 encoding is unavailable. Available containers must support the selected codecs and streams. An incompatible original container causes an error rather than an automatic switch to MP4. Video conversion creates separate reviewed derivatives; originals are never overwritten.

Video utilities use FFmpeg for frame extraction, midpoint thumbnails, contact sheets, audio extraction or removal, and GIF creation. Photo-to-MP4 slideshow generation creates a separate video using selected still images. Interactive rendering preserves the order established in the slideshow dialog; noninteractive rendering uses natural filename ordering. Encoders, stream-copy compatibility, resolution/quality options, GIF loop settings, and output validation depend on the operation and installed FFmpeg capabilities. See [Video actions](commandconfig.md#video-actions) for exact options and limits.

## Check Installed Capabilities

These commands inspect local support without changing system configuration:

```sh
magick -version
magick -list format
ffmpeg -hide_banner -encoders
ffprobe -version
exiftool -ver
```

The read/write flags in `magick -list format` show advertised capabilities of the installed build, not a guarantee that a particular conversion will succeed. Delegates, security policies, libraries, container compatibility, and individual file characteristics may still prevent an operation. KIMng checks relevant capabilities and validates outputs for the selected action.

## PDF source operations

KIMng supports two distinct operations on PDF input documents through **Convert/Compress**:

| Dolphin action | Command | Operation |
|---|---|---|
| Convert PDF pages to images… | `kim_all pdf-pages -- DOCUMENT.pdf` | Render complete PDF pages into separate images |
| Extract embedded images from PDF… | `kim_all pdf-extract -- DOCUMENT.pdf` | Extract image resources embedded in the PDF |

PDF page rendering depends on Poppler utilities such as `pdfinfo` and `pdftoppm`. Embedded-image extraction uses `pdfimages`.

Both actions open interactive settings and **Review Changes**. The default destination is beside each source PDF, with an optional shared directory.

Output filenames are established during review. Known conflicts may be resolved by numbering before approval; late collisions block publication instead of changing an approved output filename.

These are create-only PDF input operations. Neither modifies or overwrites the source PDF.

PDF input support is distinct from KIMng's ability to create PDFs from selected images.
