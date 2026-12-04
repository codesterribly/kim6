# KIMng Dolphin Menu Actions

KIMng integrates image and video operations into KDE Dolphin.
Its 13 service-menu definitions expose **95 executable static actions** across eight image-related submenu categories and four video-related categories. 5 additional desktop action blocks are visual separators, not executable menu actions. 8 menu-entry references point to separator blocks.

The action inventory below is derived directly from the current `.desktop.in` files in `src/`. These are the actual static Dolphin menu labels and dispatcher commands, not historical descriptions.

Saved recipes assigned to Root may also appear dynamically in the Recipes submenu. They are not part of the static service-menu definitions.

## Image menus

### KIMng - Convert/Compress

[View submenu screenshot](images/screenshots/02-convert-compress.png)

| Menu action | Dispatcher command |
|---|---|
| Convert to JPEG | `kim_all convert --preview --format jpg -- %F` |
| Convert to PNG | `kim_all convert --preview --format png -- %F` |
| Convert to WebP | `kim_all convert --preview --format webp -- %F` |
| Convert to AVIF | `kim_all convert --preview --format avif -- %F` |
| Convert to TIFF | `kim_all convert --preview --format tiff -- %F` |
| Convert to GIF | `kim_all convert --preview --format gif -- %F` |
| Convert to HEIC/HEIF | `kim_all convert --preview --format heic -- %F` |
| Convert to PDF | `kim_all convert --preview --format pdf -- %F` |
| Convert to JPEG XL | `kim_all convert --preview --format jxl -- %F` |
| Convert to JPEG 2000 (lossless) | `kim_all convert --preview --format jp2 --jp2-mode lossless -- %F` |
| Convert to JPEG 2000 (lossy) | `kim_all convert --preview --format jp2 --jp2-mode lossy -- %F` |
| Convert to BMP | `kim_all convert --preview --format bmp --bmp5 -- %F` |
| Convert custom… | `kim_all convert --preview --custom-format -- %F` |
| Convert PDF pages to images… | `kim_all pdf-pages -- %F` |
| Extract embedded images from PDF… | `kim_all pdf-extract -- %F` |
| Compress recommended | `python3 kim_compress.py --recommended --interactive -- %F` |
| Compress maximum | `python3 kim_compress.py --maximum --interactive -- %F` |
| Compress custom… | `python3 kim_compress.py --custom -- %F` |


Compression settings include image thumbnails and format-specific
encoding controls. Review Changes displays the planned filenames,
selected-image comparisons and estimated output sizes. The default
destination is beside each source; a shared destination may be
selected before applying the reviewed plan. Estimated sizes may
increase or decrease depending on the source and selected settings.

### KIMng - Create/Publish

[View submenu screenshot](images/screenshots/03-create-publish.png)

**Create a gallery…** opens a chooser with two different workflows. **Image gallery** uses the classic gallery creator; **Photo story** opens the three-panel Gallery Publishing editor. It supports five image arrangements, named **Sections**, single-page and multiple-page websites, a local gallery folder or ZIP archive, and mandatory **Review Changes**. See [Publishing your image gallery](commandconfig.md#publishing-your-image-gallery) for static web hosting instructions and [Gallery Publishing in the User Guide](index.html#gallery-publishing). The `kim_all gallery` command remains available directly and is also invoked by the Image gallery choice.

| Menu action | Dispatcher command |
|---|---|
| Create a gallery… | `kim_all gallery-choose -- %F` |
| Create a collage… | `kim_all collage -- %F` |
| Create a contact sheet… | `kim_all contactsheet -- %F` |
| Create a PDF album… | `kim_all album -- %F` |
| Create a print-layout PDF… | `kim_all print -- %F` |
| Create a video slideshow… | `kim_all slideshow --interactive -- %F` |
| Create an animated image… | `kim_all animate -- %F` |
| Create a multi-page TIFF… | `kim_all tiffjoin -- %F` |

### KIMng - Location/GPS

[View submenu screenshot](images/screenshots/04-location-gps.png)

| Menu action | Dispatcher command |
|---|---|
| View GPS metadata | `kim_all location-report -- %F` |
| Edit GPS metadata… | `kim_all location-apply -- %F` |
| Remove GPS metadata… | `kim_all stripmeta --mode gps --interactive -- %F` |
| Reduce exact GPS location… | `kim_all location-reduce -- %F` |


View GPS metadata appears before Edit GPS metadata in
Dolphin. The viewer is read-only; its editing action opens
the dedicated GPS editor.

Point on Map supports independent proposals for individual
images. Review Changes lists unchanged images separately
from images with requested GPS changes. Optional altitude
and image direction controls are available under Advanced
GPS settings.

See the [GPS editing walkthrough](index.html#gps-workflow).

### KIMng - Metadata/Organize

[View submenu screenshot](images/screenshots/05-organize-metadata.png)

| Menu action | Dispatcher command |
|---|---|
| View metadata | `kim_all metadata-view -- %F` |
| Compare metadata | `kim_all metadata-compare -- %F` |
| Edit metadata… | `kim_all metadata-edit -- %F` |
| Strip metadata… | `kim_all stripmeta --interactive -- %F` |
| Set creator/copyright/usage… | `kim_all copyright --interactive -- %F` |
| Rename images… | `kim_all rename interactive -- %F` |
| Set dates… | `kim_all capturedate --mode unified --interactive -- %F` |
| Check extensions… | `kim_all checkextensions -- %F` |
| Add watermark… | `kim_all overlay -- %F` |

View metadata opens the existing read-only Metadata Browser with all selected images in one window. Select exactly two images inside Browser to use its Compare view. Edit metadata opens the existing Metadata Editor with the complete selection; it retains drafts while navigating and only plans changes. Neither action writes image metadata or XMP sidecars.

### KIMng - Recipes

[View submenu screenshot](images/screenshots/06-recipes.png)

| Menu action | Dispatcher command |
|---|---|
| Run a recipe… | `python3 kim_recipe_core.py --choose -- %F` |
| Recipe editor… | `python3 kim_recipe_core.py --editor -- %F` |

### KIMng - Resize/Crop/Rotate

[View submenu screenshot](images/screenshots/07-resize-crop-rotate.png)

| Menu action | Dispatcher command |
|---|---|
| Resize to fit 1600 × 1600 | `kim_all resize --size 1600x1600 -- %F` |
| Resize to fit 1280 × 1280 | `kim_all resize --size 1280x1280 -- %F` |
| Resize to fit 1024 × 1024 | `kim_all resize --size 1024x1024 -- %F` |
| Resize custom… | `kim_all resize --custom -- %F` |
| Crop image… | `kim_all crop -- %F` |
| Auto-rotate using EXIF | `kim_all rotate --preview --exif -- %F` |
| Rotate 90° clockwise | `kim_all rotate --preview --angle 90 -- %F` |
| Rotate 90° counterclockwise | `kim_all rotate --preview --angle 270 -- %F` |
| Rotate 180° | `kim_all rotate --preview --angle 180 -- %F` |
| Rotate custom… | `kim_all rotate --custom -- %F` |
| Flip horizontally | `kim_all flipflop flop -- %F` |
| Flip vertically | `kim_all flipflop flip -- %F` |


Resize settings display source thumbnails and original and planned
dimensions. Review Changes displays exact output filenames, Ready,
Skipped and Blocked classifications, and a side-by-side visual
comparison of the selected image. Unchanged dimensions can be
skipped without generating another copy.

Visual previews are scaled approximations; the dimensions shown
in the review are authoritative. Final processing uses the selected
resampling algorithm.

### KIMng - Settings/About

[View submenu screenshot](images/screenshots/08-settings-about.png)

| Menu action | Dispatcher command |
|---|---|
| Settings… | `kim_all settings -- %F` |
| About KIMng | `kim_all about -- %F` |
| License | `kim_all license -- %F` |
| User Guide | `kim_all manual -- %F` |

### KIMng - Web Export

[View submenu screenshot](images/screenshots/09-web-export.png)

| Menu action | Dispatcher command |
|---|---|
| JPEG · Large (2048 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 2048 -- %F` |
| JPEG · Medium (1200 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 1200 -- %F` |
| JPEG · Small (640 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 640 -- %F` |
| PNG · Large (2048 px) | `python3 kim_recipe_core.py --web-export png --web-size 2048 -- %F` |
| PNG · Medium (1200 px) | `python3 kim_recipe_core.py --web-export png --web-size 1200 -- %F` |
| PNG · Small (640 px) | `python3 kim_recipe_core.py --web-export png --web-size 640 -- %F` |
| WebP · Large (2048 px) | `python3 kim_recipe_core.py --web-export webp --web-size 2048 -- %F` |
| WebP · Medium (1200 px) | `python3 kim_recipe_core.py --web-export webp --web-size 1200 -- %F` |
| WebP · Small (640 px) | `python3 kim_recipe_core.py --web-export webp --web-size 640 -- %F` |
| AVIF · Large (2048 px) | `python3 kim_recipe_core.py --web-export avif --web-size 2048 -- %F` |
| AVIF · Medium (1200 px) | `python3 kim_recipe_core.py --web-export avif --web-size 1200 -- %F` |
| AVIF · Small (640 px) | `python3 kim_recipe_core.py --web-export avif --web-size 640 -- %F` |

## Video menus

KIMng shows video-specific actions when a supported video is selected
in Dolphin. The video menu set comprises three codec conversion
submenus, **AV1**, **H.264**, and **H.265**, plus **Video Utilities**.
The shared **Settings/About** submenu remains available.

![KIMng video actions in Dolphin](images/screenshots/21-video-menu-overview.png)

### Conversion presets

Each video codec submenu provides six MP4 presets: 1080p or 720p
combined with High quality, Balanced, or Smallest file. These are
encoding choices, not promises of particular output sizes.

H.264 generally provides the broadest compatibility. H.265 and AV1
can provide greater compression efficiency, subject to source
content, codec implementation, encoding speed, and playback support.
Available encoders depend on the installed FFmpeg configuration.

![AV1 video conversion presets](images/screenshots/22-video-av1-presets.png)

### Video Utilities

The six utilities are:

- **Extract audio…**
- **Extract frame at timestamp…**
- **Extract automatic thumbnail**
- **Remove audio (copy video)**
- **Create video contact sheet…**
- **Create animated GIF from video…**

![KIMng Video Utilities menu](images/screenshots/23-video-utilities.png)

The conversion actions and utilities are also documented in the
complete executable action inventory below, including their actual
commands and options.

## File handling and safety

KIMng distinguishes operations that create derivatives from operations that can replace selected originals. Where overwriting is supported, it requires explicit authorization.

Derivative-producing actions must use their applicable output review and filename collision protections. Canceled or blocked operations must not be reported as successful publication.

Recipes never overwrite selected source images.

Image format and codec support are checked at runtime. A visible menu action does not guarantee that every selected input format supports the corresponding transformation.

### Metadata and location privacy

**Edit GPS metadata…** is the main GPS-editing action. Copying coordinates from a reference image and GPX-based geotagging are workflow options rather than separate Dolphin submenu entries.

**Strip metadata…** is the unified metadata-removal action. There is no separate Strip AI metadata menu action.

Removing GPS or AI-related metadata does not guarantee complete anonymity. Other metadata, signed credentials, or visible content may still disclose information.

### Web Export and Recipes

The top-level Web Export submenu provides twelve format-and-size presets (JPEG, PNG, WebP, and AVIF at 2048, 1200, or 640 pixels on the longest edge). JPEG, WebP, and AVIF quality settings are independently configurable, with shipped defaults of 95; a screenshot may show the user's saved quality instead. The **KIMng - Recipes** submenu provides eight built-in multi-step Recipes across **Common** (**Web Export**, **Share Privately**), **Adventure** (**Protect Sensitive Locations**), and **Asset Management** (**Create Client Proofs**, **Prepare Client Delivery**, **Prepare Editorial Submission**, **Organize by Capture Date**, and **Apply Photographer Attribution**), plus 30 operations for custom Recipes. See [Recipes](RECIPES.md) for full details.

## Related documentation

- [User Guide](index.html)
- [Recipes](RECIPES.md)
- [Supported formats](FORMATS.md)
- [Commands and configuration](commandconfig.md)
- [Installation](../INSTALL.md)

## Authoritative static action inventory

The following inventory is derived from the current KDE
service-menu definitions. It records the exact action IDs,
labels and dispatcher commands.

### `kim_convertcompress.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ConvertJPEG` | Convert to JPEG | `kim_all convert --preview --format jpg -- %F` |
| `020ConvertPNG` | Convert to PNG | `kim_all convert --preview --format png -- %F` |
| `030ConvertWebP` | Convert to WebP | `kim_all convert --preview --format webp -- %F` |
| `040ConvertAVIF` | Convert to AVIF | `kim_all convert --preview --format avif -- %F` |
| `050ConvertTIFF` | Convert to TIFF | `kim_all convert --preview --format tiff -- %F` |
| `060ConvertGIF` | Convert to GIF | `kim_all convert --preview --format gif -- %F` |
| `070ConvertHEIC` | Convert to HEIC/HEIF | `kim_all convert --preview --format heic -- %F` |
| `080ConvertPDF` | Convert to PDF | `kim_all convert --preview --format pdf -- %F` |
| `090ConvertJXL` | Convert to JPEG XL | `kim_all convert --preview --format jxl -- %F` |
| `100ConvertJP2Lossless` | Convert to JPEG 2000 (lossless) | `kim_all convert --preview --format jp2 --jp2-mode lossless -- %F` |
| `110ConvertJP2Lossy` | Convert to JPEG 2000 (lossy) | `kim_all convert --preview --format jp2 --jp2-mode lossy -- %F` |
| `120ConvertBMP` | Convert to BMP | `kim_all convert --preview --format bmp --bmp5 -- %F` |
| `130ConvertCustom` | Convert custom… | `kim_all convert --preview --custom-format -- %F` |
| `140PDFPages` | Convert PDF pages to images… | `kim_all pdf-pages -- %F` |
| `150PDFExtract` | Extract embedded images from PDF… | `kim_all pdf-extract -- %F` |
| `160CompressRecommended` | Compress recommended | `python3 kim_compress.py --recommended --interactive -- %F` |
| `170CompressMaximum` | Compress maximum | `python3 kim_compress.py --maximum --interactive -- %F` |
| `180CompressCustom` | Compress custom… | `python3 kim_compress.py --custom -- %F` |

### `kim_createpublish.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010GalleryChooser` | Create a gallery… | `kim_all gallery-choose -- %F` |
| `020Collage` | Create a collage… | `kim_all collage -- %F` |
| `030ContactSheet` | Create a contact sheet… | `kim_all contactsheet -- %F` |
| `040Album` | Create a PDF album… | `kim_all album -- %F` |
| `050Print` | Create a print-layout PDF… | `kim_all print -- %F` |
| `060Slideshow` | Create a video slideshow… | `kim_all slideshow --interactive -- %F` |
| `070Animation` | Create an animated image… | `kim_all animate -- %F` |
| `080TiffJoin` | Create a multi-page TIFF… | `kim_all tiffjoin -- %F` |
| `090IconSet` | Create an icon set… | `kim_all icons -- %F` |

### `kim_cropresizerotateflipflop.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Resize1600` | Resize to fit 1600 × 1600 | `kim_all resize --size 1600x1600 -- %F` |
| `020Resize1280` | Resize to fit 1280 × 1280 | `kim_all resize --size 1280x1280 -- %F` |
| `030Resize1024` | Resize to fit 1024 × 1024 | `kim_all resize --size 1024x1024 -- %F` |
| `040ResizeCustom` | Resize custom… | `kim_all resize --custom -- %F` |
| `050Crop` | Crop image… | `kim_all crop -- %F` |
| `060RotateExif` | Auto-rotate using EXIF | `kim_all rotate --preview --exif -- %F` |
| `070Rotate90` | Rotate 90° clockwise | `kim_all rotate --preview --angle 90 -- %F` |
| `080Rotate270` | Rotate 90° counterclockwise | `kim_all rotate --preview --angle 270 -- %F` |
| `090Rotate180` | Rotate 180° | `kim_all rotate --preview --angle 180 -- %F` |
| `100RotateCustom` | Rotate custom… | `kim_all rotate --custom -- %F` |
| `110FlopHorizontal` | Flop horizontally | `kim_all flipflop flop -- %F` |
| `120FlipVertical` | Flip vertically | `kim_all flipflop flip -- %F` |

### `kim_locationgps.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ViewGPS` | View GPS metadata | `kim_all location-report -- %F` |
| `020EditGPS` | Edit GPS metadata… | `kim_all location-apply -- %F` |
| `030RemoveGPS` | Remove GPS metadata… | `kim_all stripmeta --mode gps --interactive -- %F` |
| `040ReduceGPS` | Reduce exact GPS location… | `kim_all location-reduce -- %F` |

### `kim_metadataorganize.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ViewMetadata` | View metadata | `kim_all metadata-view -- %F` |
| `020CompareMetadata` | Compare metadata | `kim_all metadata-compare -- %F` |
| `030EditMetadata` | Edit metadata… | `kim_all metadata-edit -- %F` |
| `040StripMetadata` | Strip metadata… | `kim_all stripmeta --interactive -- %F` |
| `050SetCopyright` | Set creator/copyright/usage… | `kim_all copyright --interactive -- %F` |
| `060Rename` | Rename images… | `kim_all rename interactive -- %F` |
| `070SetDates` | Set dates… | `kim_all capturedate --mode unified --interactive -- %F` |
| `080CheckExtensions` | Check extensions… | `kim_all checkextensions -- %F` |
| `090Overlay` | Add watermark… | `kim_all overlay -- %F` |

### `kim_recipes.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `990RunRecipe` | Run a recipe… | `python3 kim_recipe_core.py --choose -- %F` |
| `999RecipeEditor` | Recipe editor… | `python3 kim_recipe_core.py --editor -- %F` |

### `kim_settingsabout.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Settings` | Settings… | `kim_all settings -- %F` |
| `020About` | About KIMng | `kim_all about -- %F` |
| `030License` | License | `kim_all license -- %F` |
| `040Manual` | User Guide | `kim_all manual -- %F` |

### `kim_video_av1.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Video1080High` | 1080p • High quality • MP4 | `kim_all video --size hd1080 --codec av1 --av1-quality high --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `kim_all video --size hd1080 --codec av1 --av1-quality balanced --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `kim_all video --size hd1080 --codec av1 --av1-quality smallest --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `kim_all video --size hd720 --codec av1 --av1-quality high --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `kim_all video --size hd720 --codec av1 --av1-quality balanced --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `kim_all video --size hd720 --codec av1 --av1-quality smallest --container mp4 -- %F` |

### `kim_video_h264.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Video1080High` | 1080p • High quality • MP4 | `kim_all video --size hd1080 --crf 17 --codec libx264 --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `kim_all video --size hd1080 --crf 23 --codec libx264 --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `kim_all video --size hd1080 --crf 29 --codec libx264 --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `kim_all video --size hd720 --crf 17 --codec libx264 --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `kim_all video --size hd720 --crf 23 --codec libx264 --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `kim_all video --size hd720 --crf 29 --codec libx264 --container mp4 -- %F` |

### `kim_video_h265.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Video1080High` | 1080p • High quality • MP4 | `kim_all video --size hd1080 --crf 17 --codec libx265 --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `kim_all video --size hd1080 --crf 23 --codec libx265 --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `kim_all video --size hd1080 --crf 29 --codec libx265 --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `kim_all video --size hd720 --crf 17 --codec libx265 --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `kim_all video --size hd720 --crf 23 --codec libx265 --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `kim_all video --size hd720 --crf 29 --codec libx265 --container mp4 -- %F` |

### `kim_video_utilities.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ExtractVideoAudio` | Extract audio… | `kim_all videoaudio --mode extract --format m4a --interactive -- %F` |
| `020ExtractVideoFrame` | Extract frame at timestamp… | `kim_all videoframes --mode single --format png --interactive -- %F` |
| `030ExtractVideoThumbnail` | Extract automatic thumbnail | `kim_all videoframes --mode thumbnail --format jpg -- %F` |
| `040RemoveVideoAudio` | Remove audio (copy video) | `kim_all videoaudio --mode mute -- %F` |
| `050VideoContactSheet` | Create video contact sheet… | `kim_all videoframes --mode contact --format jpg --interactive -- %F` |
| `060VideoToGIF` | Create animated GIF from video… | `kim_all videogif --interactive -- %F` |

### `kim_webexport.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010WebExportJPEG2048` | JPEG · Large (2048 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 2048 -- %F` |
| `020WebExportJPEG1200` | JPEG · Medium (1200 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 1200 -- %F` |
| `030WebExportJPEG640` | JPEG · Small (640 px) | `python3 kim_recipe_core.py --web-export jpeg --web-size 640 -- %F` |
| `040WebExportPNG2048` | PNG · Large (2048 px) | `python3 kim_recipe_core.py --web-export png --web-size 2048 -- %F` |
| `050WebExportPNG1200` | PNG · Medium (1200 px) | `python3 kim_recipe_core.py --web-export png --web-size 1200 -- %F` |
| `060WebExportPNG640` | PNG · Small (640 px) | `python3 kim_recipe_core.py --web-export png --web-size 640 -- %F` |
| `070WebExportWebP2048` | WebP · Large (2048 px) | `python3 kim_recipe_core.py --web-export webp --web-size 2048 -- %F` |
| `080WebExportWebP1200` | WebP · Medium (1200 px) | `python3 kim_recipe_core.py --web-export webp --web-size 1200 -- %F` |
| `090WebExportWebP640` | WebP · Small (640 px) | `python3 kim_recipe_core.py --web-export webp --web-size 640 -- %F` |
| `100WebExportAVIF2048` | AVIF · Large (2048 px) | `python3 kim_recipe_core.py --web-export avif --web-size 2048 -- %F` |
| `110WebExportAVIF1200` | AVIF · Medium (1200 px) | `python3 kim_recipe_core.py --web-export avif --web-size 1200 -- %F` |
| `120WebExportAVIF640` | AVIF · Small (640 px) | `python3 kim_recipe_core.py --web-export avif --web-size 640 -- %F` |
