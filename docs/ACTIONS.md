# KIMng Dolphin Menu Actions

KIMng integrates image and video operations into KDE Dolphin.
Its 13 service-menu definitions expose **96 executable static actions** across eight image-related submenu categories and four video-related categories. 5 additional desktop action blocks are visual separators, not executable menu actions. 8 menu-entry references point to separator blocks.

The action inventory below is derived directly from the current `.desktop.in` files in `src/`. These are the actual static Dolphin menu labels and dispatcher commands, not historical descriptions.

Saved recipes assigned to Root may also appear dynamically in the Recipes submenu. They are not part of the static service-menu definitions.

## Image menus

### KIMng - Convert/Compress

[View submenu screenshot](images/screenshots/02-convert-compress.png)

| Menu action | Command |
|---|---|
| Convert to AVIF | `python3 kim_convert.py --preview --format avif -- %F` |
| Convert to BMP | `python3 kim_convert.py --preview --format bmp --bmp5 -- %F` |
| Convert to GIF | `python3 kim_convert.py --preview --format gif -- %F` |
| Convert to HEIC/HEIF | `python3 kim_convert.py --preview --format heic -- %F` |
| Convert to JPEG | `python3 kim_convert.py --preview --format jpg -- %F` |
| Convert to JPEG 2000 | `python3 kim_convert.py --preview --format jp2 -- %F` |
| Convert to JPEG XL | `python3 kim_convert.py --preview --format jxl -- %F` |
| Convert to PDF | `python3 kim_convert.py --preview --format pdf -- %F` |
| Convert to PNG | `python3 kim_convert.py --preview --format png -- %F` |
| Convert to TIFF | `python3 kim_convert.py --preview --format tiff -- %F` |
| Convert to WebP | `python3 kim_convert.py --preview --format webp -- %F` |
| Convert custom… | `python3 kim_convert.py --preview --custom-format -- %F` |
| Convert PDF pages to images… | `python3 kim_pdf_pages.py -- %F` |
| Extract embedded images from PDF… | `python3 kim_pdf_extract.py -- %F` |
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
| Create a gallery… | `python3 kim_gallery_chooser.py -- %F` |
| Create a collage… | `python3 kim_composition.py collage -- %F` |
| Create a contact sheet… | `python3 kim_composition.py contactsheet -- %F` |
| Create a PDF album… | `python3 kim_composition.py album -- %F` |
| Create a print-layout PDF… | `python3 kim_composition.py print -- %F` |
| Create a video slideshow… | `python3 kim_composition.py slideshow --interactive -- %F` |
| Create an animated image… | `python3 kim_composition.py animate -- %F` |
| Create a multi-page TIFF… | `python3 kim_composition.py tiffjoin -- %F` |
| Create an icon set… | `python3 kim_icon_dialog.py -- %F` |
| Copy Live Photo pair… | `kim_all live-photo -- %F` |

Select a JPEG or HEIC still and its matching MOV together. The review shows both exact output paths before creating the pair.

### KIMng - Location/GPS

[View submenu screenshot](images/screenshots/04-location-gps.png)

| Menu action | Command |
|---|---|
| View GPS metadata | `python3 kim_location_dialog.py report -- %F` |
| Edit GPS metadata… | `python3 kim_location_dialog.py apply -- %F` |
| Remove GPS metadata… | `python3 kim_metadata_workflow.py stripmeta --mode gps --interactive -- %F` |
| Reduce exact GPS location… | `python3 kim_location_dialog.py reduce -- %F` |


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

| Menu action | Command |
|---|---|
| View metadata | `python3 kim_metadata_launch.py browser -- %F` |
| Compare metadata | `python3 kim_metadata_launch.py compare -- %F` |
| Edit metadata… | `python3 kim_metadata_launch.py editor -- %F` |
| Remove metadata… | `python3 kim_metadata_workflow.py stripmeta --interactive -- %F` |
| Set creator/copyright/usage… | `python3 kim_metadata_workflow.py copyright --interactive -- %F` |
| Rename images… | `python3 kim_rename.py interactive -- %F` |
| Set dates… | `python3 kim_date_dialog.py capturedate --mode unified --interactive -- %F` |
| Check extensions… | `python3 kim_extensions_dialog.py -- %F` |
| Add watermark… | `python3 kim_image_ops_dialog.py overlay -- %F` |

View metadata opens the read-only Metadata Browser with all selected
images in one window. Inspect available metadata representations and use
the Compare view for two selected images. Where GPS coordinates are
available, the Browser provides access to the shared map viewer.

Edit metadata opens the Metadata Editor with the complete selection.
The Editor retains drafts while navigating and supports GPS location
proposals. It remains a change planner: neither the Browser nor the
general Metadata Editor writes image metadata or XMP sidecars.

Dedicated metadata and GPS actions have their own separately reviewed
execution workflows.

### KIMng - Recipes

[View submenu screenshot](images/screenshots/06-recipes.png)

| Menu action | Dispatcher command |
|---|---|
| Run a recipe… | `python3 kim_recipe_core.py --choose -- %F` |
| Recipe editor… | `python3 kim_recipe_core.py --editor -- %F` |

### KIMng - Crop/Resize/Rotate

[View submenu screenshot](images/screenshots/07-resize-crop-rotate.png)

| Menu action | Command |
|---|---|
| Resize to fit 1600 × 1600 | `python3 kim_resize.py --size 1600x1600 -- %F` |
| Resize to fit 1280 × 1280 | `python3 kim_resize.py --size 1280x1280 -- %F` |
| Resize to fit 1024 × 1024 | `python3 kim_resize.py --size 1024x1024 -- %F` |
| Resize custom… | `python3 kim_resize.py --custom -- %F` |
| Crop image… | `python3 kim_image_ops_dialog.py crop -- %F` |
| Auto-rotate using EXIF | `python3 kim_transform.py rotate --preview --exif -- %F` |
| Rotate 90° clockwise | `python3 kim_transform.py rotate --preview --angle 90 -- %F` |
| Rotate 90° counterclockwise | `python3 kim_transform.py rotate --preview --angle 270 -- %F` |
| Rotate 180° | `python3 kim_transform.py rotate --preview --angle 180 -- %F` |
| Rotate custom… | `python3 kim_transform.py rotate --custom -- %F` |
| Flop horizontally | `python3 kim_transform.py flipflop flop -- %F` |
| Flip vertically | `python3 kim_transform.py flipflop flip -- %F` |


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
encoding choices, not promises of particular output sizes. Each preset opens editable Settings and mandatory Review Changes before creating a separate video.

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

**Remove metadata…** is the unified metadata-removal action. There is no separate Strip AI metadata menu action.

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
| `010ConvertAVIF` | Convert to AVIF | `python3 kim_convert.py --preview --format avif -- %F` |
| `020ConvertBMP` | Convert to BMP | `python3 kim_convert.py --preview --format bmp --bmp5 -- %F` |
| `030ConvertGIF` | Convert to GIF | `python3 kim_convert.py --preview --format gif -- %F` |
| `040ConvertHEIC` | Convert to HEIC/HEIF | `python3 kim_convert.py --preview --format heic -- %F` |
| `050ConvertJPEG` | Convert to JPEG | `python3 kim_convert.py --preview --format jpg -- %F` |
| `060ConvertJP2` | Convert to JPEG 2000 | `python3 kim_convert.py --preview --format jp2 -- %F` |
| `070ConvertJXL` | Convert to JPEG XL | `python3 kim_convert.py --preview --format jxl -- %F` |
| `080ConvertPDF` | Convert to PDF | `python3 kim_convert.py --preview --format pdf -- %F` |
| `090ConvertPNG` | Convert to PNG | `python3 kim_convert.py --preview --format png -- %F` |
| `100ConvertTIFF` | Convert to TIFF | `python3 kim_convert.py --preview --format tiff -- %F` |
| `110ConvertWebP` | Convert to WebP | `python3 kim_convert.py --preview --format webp -- %F` |
| `120ConvertCustom` | Convert custom… | `python3 kim_convert.py --preview --custom-format -- %F` |
| `130PDFPages` | Convert PDF pages to images… | `python3 kim_pdf_pages.py -- %F` |
| `140PDFExtract` | Extract embedded images from PDF… | `python3 kim_pdf_extract.py -- %F` |
| `150CompressRecommended` | Compress recommended | `python3 kim_compress.py --recommended --interactive -- %F` |
| `160CompressMaximum` | Compress maximum | `python3 kim_compress.py --maximum --interactive -- %F` |
| `170CompressCustom` | Compress custom… | `python3 kim_compress.py --custom -- %F` |

### `kim_createpublish.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010GalleryChooser` | Create a gallery… | `python3 kim_gallery_chooser.py -- %F` |
| `020Collage` | Create a collage… | `python3 kim_composition.py collage -- %F` |
| `030ContactSheet` | Create a contact sheet… | `python3 kim_composition.py contactsheet -- %F` |
| `040Album` | Create a PDF album… | `python3 kim_composition.py album -- %F` |
| `050Print` | Create a print-layout PDF… | `python3 kim_composition.py print -- %F` |
| `060Slideshow` | Create a video slideshow… | `python3 kim_composition.py slideshow --interactive -- %F` |
| `070Animation` | Create an animated image… | `python3 kim_composition.py animate -- %F` |
| `080TiffJoin` | Create a multi-page TIFF… | `python3 kim_composition.py tiffjoin -- %F` |
| `090IconSet` | Create an icon set… | `python3 kim_icon_dialog.py -- %F` |

### `kim_cropresizerotateflipflop.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Resize1600` | Resize to fit 1600 × 1600 | `python3 kim_resize.py --size 1600x1600 -- %F` |
| `020Resize1280` | Resize to fit 1280 × 1280 | `python3 kim_resize.py --size 1280x1280 -- %F` |
| `030Resize1024` | Resize to fit 1024 × 1024 | `python3 kim_resize.py --size 1024x1024 -- %F` |
| `040ResizeCustom` | Resize custom… | `python3 kim_resize.py --custom -- %F` |
| `050Crop` | Crop image… | `python3 kim_image_ops_dialog.py crop -- %F` |
| `060RotateExif` | Auto-rotate using EXIF | `python3 kim_transform.py rotate --preview --exif -- %F` |
| `070Rotate90` | Rotate 90° clockwise | `python3 kim_transform.py rotate --preview --angle 90 -- %F` |
| `080Rotate270` | Rotate 90° counterclockwise | `python3 kim_transform.py rotate --preview --angle 270 -- %F` |
| `090Rotate180` | Rotate 180° | `python3 kim_transform.py rotate --preview --angle 180 -- %F` |
| `100RotateCustom` | Rotate custom… | `python3 kim_transform.py rotate --custom -- %F` |
| `110FlopHorizontal` | Flop horizontally | `python3 kim_transform.py flipflop flop -- %F` |
| `120FlipVertical` | Flip vertically | `python3 kim_transform.py flipflop flip -- %F` |

### `kim_livephoto.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `100CopyLivePhotoPair` | Copy Live Photo pair… | `kim_all live-photo -- %F` |

### `kim_locationgps.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ViewGPS` | View GPS metadata | `python3 kim_location_dialog.py report -- %F` |
| `020EditGPS` | Edit GPS metadata… | `python3 kim_location_dialog.py apply -- %F` |
| `030RemoveGPS` | Remove GPS metadata… | `python3 kim_metadata_workflow.py stripmeta --mode gps --interactive -- %F` |
| `040ReduceGPS` | Reduce exact GPS location… | `python3 kim_location_dialog.py reduce -- %F` |
| `050Journey` | Image journey map… | `python3 kim_metadata_launch.py journey -- %F` |

### `kim_metadataorganize.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ViewMetadata` | View metadata | `python3 kim_metadata_launch.py browser -- %F` |
| `020EditMetadata` | Edit metadata… | `python3 kim_metadata_launch.py editor -- %F` |
| `030CompareMetadata` | Compare metadata | `python3 kim_metadata_launch.py compare -- %F` |
| `040StripMetadata` | Remove metadata… | `python3 kim_metadata_workflow.py stripmeta --interactive -- %F` |
| `050SetCopyright` | Set creator/copyright/usage… | `python3 kim_metadata_workflow.py copyright --interactive -- %F` |
| `055CheckExtensions` | Check image health… | `kim_all inspectintegrity -- %F` |
| `056Statistics` | Image statistics… | `python3 kim_metadata_launch.py statistics -- %F` |
| `060Rename` | Rename images… | `python3 kim_rename.py interactive -- %F` |
| `070SetDates` | Set dates… | `python3 kim_date_dialog.py capturedate --mode unified --interactive -- %F` |
| `090Overlay` | Add watermark… | `python3 kim_image_ops_dialog.py overlay -- %F` |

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
| `010Video1080High` | 1080p • High quality • MP4 | `python3 kim_video_convert.py --size hd1080 --codec av1 --av1-quality high --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `python3 kim_video_convert.py --size hd1080 --codec av1 --av1-quality balanced --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd1080 --codec av1 --av1-quality smallest --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `python3 kim_video_convert.py --size hd720 --codec av1 --av1-quality high --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `python3 kim_video_convert.py --size hd720 --codec av1 --av1-quality balanced --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd720 --codec av1 --av1-quality smallest --container mp4 -- %F` |

### `kim_video_h264.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Video1080High` | 1080p • High quality • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 17 --codec libx264 --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 23 --codec libx264 --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 29 --codec libx264 --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `python3 kim_video_convert.py --size hd720 --crf 17 --codec libx264 --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `python3 kim_video_convert.py --size hd720 --crf 23 --codec libx264 --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd720 --crf 29 --codec libx264 --container mp4 -- %F` |

### `kim_video_h265.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010Video1080High` | 1080p • High quality • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 17 --codec libx265 --container mp4 -- %F` |
| `020Video1080Balanced` | 1080p • Balanced • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 23 --codec libx265 --container mp4 -- %F` |
| `030Video1080Smallest` | 1080p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd1080 --crf 29 --codec libx265 --container mp4 -- %F` |
| `040Video720High` | 720p • High quality • MP4 | `python3 kim_video_convert.py --size hd720 --crf 17 --codec libx265 --container mp4 -- %F` |
| `050Video720Balanced` | 720p • Balanced • MP4 | `python3 kim_video_convert.py --size hd720 --crf 23 --codec libx265 --container mp4 -- %F` |
| `060Video720Smallest` | 720p • Smallest file • MP4 | `python3 kim_video_convert.py --size hd720 --crf 29 --codec libx265 --container mp4 -- %F` |

### `kim_video_utilities.desktop.in`

| Action ID | Label | Exec |
|---|---|---|
| `010ExtractVideoAudio` | Extract audio… | `python3 kim_video_audio.py --mode extract --format m4a --interactive -- %F` |
| `020ExtractVideoFrame` | Extract frame at timestamp… | `python3 kim_video_frames.py --mode single --format png --interactive -- %F` |
| `030ExtractVideoThumbnail` | Extract automatic thumbnail | `python3 kim_video_frames.py --mode thumbnail --format jpg -- %F` |
| `040RemoveVideoAudio` | Remove audio (copy video) | `python3 kim_video_audio.py --mode mute -- %F` |
| `050VideoContactSheet` | Create video contact sheet… | `python3 kim_video_frames.py --mode contact --format jpg --interactive -- %F` |
| `060VideoToGIF` | Create animated GIF from video… | `python3 kim_video_gif.py --interactive -- %F` |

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


### Check image health

Inspect selected images or a selected directory in Dolphin.
Choose Check everything, an individual inspection, or Custom checks.

Available diagnostics include filename extensions, supported container
structures, raster decoding, ICC profiles, embedded metadata, image
properties, JPEG previews, JPEG HDR and Motion Photos, animation,
and adjacent XMP sidecars.

Limited checks mean the available tools cannot establish a complete
result. They do not imply that the image is damaged.

Use the summary counters or result filters to inspect problems,
warnings and incomplete coverage. Select multiple rows and use
the context menu to recheck those images.

Eligible incorrect filename extensions can be corrected by creating
byte-identical copies through Review Changes. Original files are kept.
Individual corrections may be excluded before review.

Export inspection results as CSV, JSON or HTML using the
kimng-imagehealth filename stem. Existing reports are not overwritten.

## Image Health inspection and coverage

Image Health inspects selected images for filename-extension
discrepancies, structural damage and other technical problems.

Depending on the selected inspection options and supported
image formats, it can also examine decoding, metadata,
color profiles, animation, embedded previews, auxiliary image
representations and associated sidecars.

A warning is not necessarily evidence of a damaged image.
An incomplete inspection means that some checks could not
establish a result. A successful structural inspection is
not equivalent to a complete pixel decode.

Use the available filters and technical details to investigate
individual findings. Collection summaries provide an overview
by directory, format, camera manufacturer or camera model.
Exported reports retain diagnostic evidence for later review.

Eligible images selected in Metadata Browser can be opened
in Image Health using "Check image health...".

Persistent inspection caching is optional and disabled by
default. It can be enabled through Settings. Fresh inspection
remains available when previous observations should not be
reused.

Inspection does not modify image content or metadata.

Incorrect filename extensions may be corrected through the
reviewed extension-correction workflow. This does not convert
the image or rewrite its contents.

Automatic image repair, fingerprint manifests and archive
verification are not provided by the current Image Health
implementation.

## Image statistics

**Image statistics…** is available under KIMng - Metadata/Organize
and from Metadata Browser.

Image Statistics provides read-only collection analysis:

- Camera manufacturers, models, lenses and equipment combinations.
- Focal lengths, apertures, shutter speeds, ISO and exposure compensation.
- Detected formats, dimensions, qualified sample depths and storage.
- Capture dates grouped by year, month or day.
- Shooting sessions, GPS availability and geographic coverage.
- Recorded city, state or region and country information.
- Qualified GPX track statistics.
- Inspection warnings, failures and excluded files.

Select a statistical value to display the corresponding images.
Search and sort the linked image inventory, select an image to preview
it, or open selected images in Metadata Browser or GPS Browser.

Relevant specialized actions open existing KIMng workflows, including
Set dates, Edit GPS metadata, conversion, resize, compression and
Image Health. Image Statistics does not itself modify source images.

Refresh statistics reinspects the original selection after external
changes. Portable HTML and JSON reports never overwrite existing files.

The native launcher accepts explicitly selected image files and
nonrecursive directory contents:

    python3 kim_metadata_launch.py statistics -- <images-or-directories>

## Collection analysis workflows

KIMng provides three complementary collection-analysis tools:

- **Check Image Health:** Inspect image integrity, metadata consistency,
  format compatibility and inspection coverage.
- **Image Statistics:** Explore equipment, exposure, storage, capture
  dates, location and other photographic characteristics.
- **Image Journey:** Explore geotagged images geographically and
  chronologically.

Use the related-tool buttons and inventory context menus to investigate
selected images in another collection tool.

### Investigating collection health

The Image Health workspace includes an Overview, camera distributions,
image-format distributions, recurring findings, inspection coverage and
processing performance. Directory analysis is available when inspected
images span multiple parent directories.

Select an analytical row to show its associated images. Use Clear
collection filter to remove the analytical restriction.

Percentage bars display the share of images represented by a group.
Recurring finding counts represent affected images, not the number of
individual diagnostic messages. An image can belong to multiple
finding categories.

Limited individual inspection coverage is distinct from the overall
Not fully checked status. Processing-time totals may exceed elapsed
time because multiple workers operate concurrently.

Available analytical results are presented during inspection.
Provisional results represent the inspected subset and are replaced
by final results when inspection finishes.

Inspect individual image findings and technical diagnostics in the
details pane. Report export and correction review remain separate
operations. Corrections require explicit review and approval.
