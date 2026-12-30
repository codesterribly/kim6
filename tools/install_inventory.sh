#!/usr/bin/env bash
# Authoritative KIMng installation inventory, sourced by install/uninstall.
# Rows are checkout source | runtime destination | installed mode.
# Menus are rendered separately. Never recursively copy source directories.
menu_names=(
  kim_convertcompress.desktop
  kim_createpublish.desktop
  kim_cropresizerotateflipflop.desktop
  kim_livephoto.desktop
  kim_locationgps.desktop
  kim_metadataorganize.desktop
  kim_recipes.desktop
  kim_settingsabout.desktop
  kim_video_av1.desktop
  kim_video_h264.desktop
  kim_video_h265.desktop
  kim_video_utilities.desktop
  kim_webexport.desktop
)
legacy_names=(kim_album kim_compress kim_convert kim_flipflop kim_galery kim_multiburst
  kim_other kim_collage kim_print kim_rename kim_resize kim_resizeandsend kim_rotate
  kim_rotatewithexif kim_sortbydate kim_stripmeta kim_treatment kim_video)
obsolete_menu_names=(
  kim_compress.desktop
  kim_compressandresize.desktop
  kim_compressandresizevideo.desktop
  kim_convertandrotate.desktop
  kim_information.desktop
  kim_location.desktop
  kim_metadata.desktop
  kim_organize.desktop
  kim_publication.desktop
  kim_publication_icons.desktop
  kim_videoutilities.desktop
  kim_webemail.desktop
)
runtime_sources=()
runtime_files=()
runtime_modes=()
while IFS='|' read -r source destination mode; do
  runtime_sources+=("$source")
  runtime_files+=("$destination")
  runtime_modes+=("$mode")
done <<'KIMNG_RUNTIME_FILES'
src/bin/kim_all|bin/kim_all|0755
src/bin/kim_health_model.py|bin/kim_health_model.py|0644
src/bin/kim_health_policy.py|bin/kim_health_policy.py|0644
src/bin/kim_health_scan.py|bin/kim_health_scan.py|0644
src/bin/kim_image_encoding.py|bin/kim_image_encoding.py|0644
src/bin/kim_image_encoding.tsv|bin/kim_image_encoding.tsv|0644
src/bin/kim_image_ops.py|bin/kim_image_ops.py|0644
src/bin/kim_image_ops_dialog.py|bin/kim_image_ops_dialog.py|0644
src/bin/kim_crop_standalone.py|bin/kim_crop_standalone.py|0644
src/bin/kim_annotations.py|bin/kim_annotations.py|0644
src/bin/kim_extensions_dialog.py|bin/kim_extensions_dialog.py|0644
src/bin/kim_health_properties.py|bin/kim_health_properties.py|0644
src/bin/kim_health_cache.py|bin/kim_health_cache.py|0644
src/bin/kim_health_findings.py|bin/kim_health_findings.py|0644
src/bin/kim_health_correction.py|bin/kim_health_correction.py|0644
src/bin/kim_health_inspection.py|bin/kim_health_inspection.py|0644
src/bin/kim_health_formats.py|bin/kim_health_formats.py|0644
src/bin/kim_health_sidecars.py|bin/kim_health_sidecars.py|0644
src/bin/kim_file_copy.py|bin/kim_file_copy.py|0644
src/bin/kim_filename_execution.py|bin/kim_filename_execution.py|0644
src/bin/kim_rename.py|bin/kim_rename.py|0644
src/bin/kim_preview.py|bin/kim_preview.py|0644
src/bin/kim_preview_ui.py|bin/kim_preview_ui.py|0644
src/bin/kim_plan_validation.py|bin/kim_plan_validation.py|0644
src/bin/kim_filename.py|bin/kim_filename.py|0644
src/bin/kim_settings_privacy.py|bin/kim_settings_privacy.py|0644
src/bin/kim_ui.py|bin/kim_ui.py|0644
src/bin/kim_translation.py|bin/kim_translation.py|0644
src/bin/kim_date_tools.py|bin/kim_date_tools.py|0644
src/bin/kim_date_dialog.py|bin/kim_date_dialog.py|0644
src/bin/kim_date_execution.py|bin/kim_date_execution.py|0644
src/bin/kim_metadata_publication.py|bin/kim_metadata_publication.py|0644
src/bin/kim_metadata_execution.py|bin/kim_metadata_execution.py|0644
src/bin/kim_selection.py|bin/kim_selection.py|0644
src/bin/kim_metadata_workflow.py|bin/kim_metadata_workflow.py|0644
src/bin/kim_dates_unified.py|bin/kim_dates_unified.py|0644
src/bin/kim_location.py|bin/kim_location.py|0644
src/bin/kim_location_dialog.py|bin/kim_location_dialog.py|0644
src/bin/kim_location_ui.py|bin/kim_location_ui.py|0644
src/bin/kim_photo_selection.py|bin/kim_photo_selection.py|0644
src/bin/kim_location_map.py|bin/kim_location_map.py|0644
src/bin/kim_job.py|bin/kim_job.py|0644
src/bin/kim_action_dialog.py|bin/kim_action_dialog.py|0644
src/bin/kim_transform_inventory.py|bin/kim_transform_inventory.py|0644
src/bin/kim_dialog_buttons.py|bin/kim_dialog_buttons.py|0644
src/bin/kim_compress.py|bin/kim_compress.py|0644
src/bin/kim_compress_core.py|bin/kim_compress_core.py|0644
src/bin/kim_compress_review.py|bin/kim_compress_review.py|0644
src/bin/kim_compress_preview.py|bin/kim_compress_preview.py|0644
src/bin/kim_compress_artifact.py|bin/kim_compress_artifact.py|0644
src/bin/kim_image_cache.py|bin/kim_image_cache.py|0644
src/bin/kim_metadata_browser.py|bin/kim_metadata_browser.py|0644
src/bin/kim_metadata_inspection_ui.py|bin/kim_metadata_inspection_ui.py|0644
src/bin/kim_metadata_gps_actions.py|bin/kim_metadata_gps_actions.py|0644
src/bin/kim_metadata_compare.py|bin/kim_metadata_compare.py|0644
src/bin/kim_metadata_editor.py|bin/kim_metadata_editor.py|0644
src/bin/kim_metadata_execution_plan.py|bin/kim_metadata_execution_plan.py|0644
src/bin/kim_metadata_reader.py|bin/kim_metadata_reader.py|0644
src/bin/kim_collection_ui.py|bin/kim_collection_ui.py|0644
src/bin/kim_journey.py|bin/kim_journey.py|0644
src/bin/kim_journey_publication.py|bin/kim_journey_publication.py|0644
src/bin/kim_journey_html.py|bin/kim_journey_html.py|0644
src/bin/kim_journey_export_dialog.py|bin/kim_journey_export_dialog.py|0644
src/bin/kim_journey_map.py|bin/kim_journey_map.py|0644
src/bin/kim_journey_dialog.py|bin/kim_journey_dialog.py|0644
src/bin/kim_journey_widgets.py|bin/kim_journey_widgets.py|0644
src/bin/kim_statistics.py|bin/kim_statistics.py|0644
src/bin/kim_statistics_dialog.py|bin/kim_statistics_dialog.py|0644
src/bin/kim_metadata_launch.py|bin/kim_metadata_launch.py|0644
src/bin/kim_metadata_sources.py|bin/kim_metadata_sources.py|0644
src/bin/kim_metadata_profiles.py|bin/kim_metadata_profiles.py|0644
src/bin/kim_metadata_audit.py|bin/kim_metadata_audit.py|0644
src/bin/kim_recipe_menu.py|bin/kim_recipe_menu.py|0644
src/bin/kim_desktop_exec.py|bin/kim_desktop_exec.py|0644
src/bin/kim_recipe_run.py|bin/kim_recipe_run.py|0644
src/bin/kim_recipe_execution.py|bin/kim_recipe_execution.py|0644
src/bin/kim_icon_core.py|bin/kim_icon_core.py|0644
src/bin/kim_icon_dialog.py|bin/kim_icon_dialog.py|0644
src/bin/kim_icon_formats.py|bin/kim_icon_formats.py|0644
src/bin/kim_svg.py|bin/kim_svg.py|0644
src/bin/kim_icon_widgets.py|bin/kim_icon_widgets.py|0644
src/bin/kim_review_ui.py|bin/kim_review_ui.py|0644
src/bin/kim_review_classification.py|bin/kim_review_classification.py|0644
src/bin/kim_destination.py|bin/kim_destination.py|0644
src/bin/kim_recipe_core.py|bin/kim_recipe_core.py|0644
src/bin/kim_recipe_params.py|bin/kim_recipe_params.py|0644
src/bin/kim_recipe_param_ui.py|bin/kim_recipe_param_ui.py|0644
src/bin/kim_recipe_author_ui.py|bin/kim_recipe_author_ui.py|0644
src/bin/kim_recipe_image.py|bin/kim_recipe_image.py|0644
src/bin/kim_recipe_dates.py|bin/kim_recipe_dates.py|0644
src/bin/kim_psd_source.py|bin/kim_psd_source.py|0644
src/bin/kim_xcf_source.py|bin/kim_xcf_source.py|0644
src/bin/kim_source_advisories.py|bin/kim_source_advisories.py|0644
src/bin/kim_recipe_dialog.py|bin/kim_recipe_dialog.py|0644
src/recipes/builtins.json|recipes/builtins.json|0644
src/bin/kim_png_metadata.py|bin/kim_png_metadata.py|0644
src/bin/kim_jpeg_webp_metadata.py|bin/kim_jpeg_webp_metadata.py|0644
src/bin/kim_jpeg_lossless.py|bin/kim_jpeg_lossless.py|0644
src/bin/kim_jpeg_gainmap.py|bin/kim_jpeg_gainmap.py|0644
src/bin/kim_jpeg_descriptive.py|bin/kim_jpeg_descriptive.py|0644
src/bin/kim_live_photo.py|bin/kim_live_photo.py|0644
src/bin/kim_live_photo_dialog.py|bin/kim_live_photo_dialog.py|0644
src/bin/kim_live_photo_plan.py|bin/kim_live_photo_plan.py|0644
src/bin/kim_live_photo_publication.py|bin/kim_live_photo_publication.py|0644
src/bin/kim_live_photo_stage.py|bin/kim_live_photo_stage.py|0644
src/bin/kim_samsung_sef.py|bin/kim_samsung_sef.py|0644
src/bin/kim_gif_metadata.py|bin/kim_gif_metadata.py|0644
src/bin/kim_tiff_verify.py|bin/kim_tiff_verify.py|0644
src/bin/kim_isobmff_verify.py|bin/kim_isobmff_verify.py|0644
src/bin/kim_heic_native.py|bin/kim_heic_native.py|0644
src/gallery/index.part1|gallery/index.part1|0644
src/gallery/index.part2|gallery/index.part2|0644
src/gallery/natural-earth-110m.json|gallery/natural-earth-110m.json|0644
ABOUT|ABOUT|0644
CHANGELOG.md|CHANGELOG.md|0644
docs/images/kimng-icon.svg|docs/images/kimng-icon.svg|0644
LICENSE.md|LICENSE.md|0644
src/bin/kim_collage_dialog.py|bin/kim_collage_dialog.py|0644
src/bin/kim_contactsheet_dialog.py|bin/kim_contactsheet_dialog.py|0644
src/bin/kim_video_dialog.py|bin/kim_video_dialog.py|0644
src/bin/kim_video_contactsheet.py|bin/kim_video_contactsheet.py|0644
src/bin/kim_video_process.py|bin/kim_video_process.py|0644
src/bin/kim_video_frames.py|bin/kim_video_frames.py|0644
src/bin/kim_video_workflow.py|bin/kim_video_workflow.py|0644
src/bin/kim_video_audio.py|bin/kim_video_audio.py|0644
src/bin/kim_video_gif.py|bin/kim_video_gif.py|0644
src/bin/kim_video_workflow_ui.py|bin/kim_video_workflow_ui.py|0644
src/bin/kim_album_dialog.py|bin/kim_album_dialog.py|0644
src/bin/kim_settings_dialog.py|bin/kim_settings_dialog.py|0644
src/bin/kim_settings_checkpoints.py|bin/kim_settings_checkpoints.py|0644
src/bin/kim_settings_pages.py|bin/kim_settings_pages.py|0644
src/bin/kim_settings_reporting.py|bin/kim_settings_reporting.py|0644
src/bin/kim_diagnostics.py|bin/kim_diagnostics.py|0644
src/bin/kim_dependencies.sh|bin/kim_dependencies.sh|0644
src/bin/kim_manual_viewer.py|bin/kim_manual_viewer.py|0644
src/bin/kim_create_dialog.py|bin/kim_create_dialog.py|0644
src/bin/kim_composition.py|bin/kim_composition.py|0644
src/bin/kim_composition_planning.py|bin/kim_composition_planning.py|0644
INSTALL.md|INSTALL.md|0644
README.md|README.md|0644
docs/ACTIONS.md|docs/ACTIONS.md|0644
docs/FORMATS.md|docs/FORMATS.md|0644
docs/RECIPES.md|docs/RECIPES.md|0644
docs/DEVELOPMENT.md|docs/DEVELOPMENT.md|0644
docs/commandconfig.md|docs/commandconfig.md|0644
docs/index.html|docs/index.html|0644
docs/images/kimng-brand-icon.png|docs/images/kimng-brand-icon.png|0644
docs/images/kimng-guide-icon.png|docs/images/kimng-guide-icon.png|0644
docs/images/crew-picard.png|docs/images/crew-picard.png|0644
docs/images/crew-crusher.png|docs/images/crew-crusher.png|0644
docs/images/crew-worf.png|docs/images/crew-worf.png|0644
docs/images/crew-data.png|docs/images/crew-data.png|0644
docs/work.css|docs/work.css|0644
docs/reference/ABOUT.html|docs/reference/ABOUT.html|0644
docs/reference/ACTIONS.html|docs/reference/ACTIONS.html|0644
docs/reference/commandconfig.html|docs/reference/commandconfig.html|0644
docs/reference/DEVELOPMENT.html|docs/reference/DEVELOPMENT.html|0644
docs/reference/FORMATS.html|docs/reference/FORMATS.html|0644
docs/reference/INSTALL.html|docs/reference/INSTALL.html|0644
docs/reference/LICENSE.html|docs/reference/LICENSE.html|0644
docs/reference/README.html|docs/reference/README.html|0644
docs/reference/RECIPES.html|docs/reference/RECIPES.html|0644
src/bin/kim_process.py|bin/kim_process.py|0644
src/bin/kim_trace.py|bin/kim_trace.py|0644
src/bin/kim_trace_qt.py|bin/kim_trace_qt.py|0644
src/bin/kim_settings_file.py|bin/kim_settings_file.py|0644
docs/images/screenshots/01-main-menu.png|docs/images/screenshots/01-main-menu.png|0644
docs/images/screenshots/02-convert-compress.png|docs/images/screenshots/02-convert-compress.png|0644
docs/images/screenshots/03-create-publish.png|docs/images/screenshots/03-create-publish.png|0644
docs/images/screenshots/04-location-gps.png|docs/images/screenshots/04-location-gps.png|0644
docs/images/screenshots/05-organize-metadata.png|docs/images/screenshots/05-organize-metadata.png|0644
docs/images/screenshots/06-recipes.png|docs/images/screenshots/06-recipes.png|0644
docs/images/screenshots/07-resize-crop-rotate.png|docs/images/screenshots/07-resize-crop-rotate.png|0644
docs/images/screenshots/08-settings-about.png|docs/images/screenshots/08-settings-about.png|0644
docs/images/screenshots/09-web-export.png|docs/images/screenshots/09-web-export.png|0644
docs/images/screenshots/10-settings-menu.png|docs/images/screenshots/10-settings-menu.png|0644
docs/images/screenshots/11-run-recipe.png|docs/images/screenshots/11-run-recipe.png|0644
docs/images/screenshots/12-recipe-editor.png|docs/images/screenshots/12-recipe-editor.png|0644
docs/images/screenshots/13-preview-changes.png|docs/images/screenshots/13-preview-changes.png|0644
docs/images/screenshots/14-check-extensions.png|docs/images/screenshots/14-check-extensions.png|0644
docs/images/screenshots/15-modify-gps.png|docs/images/screenshots/15-modify-gps.png|0644
docs/images/screenshots/16-reduce-gps-precision.png|docs/images/screenshots/16-reduce-gps-precision.png|0644
docs/images/screenshots/17-crop-image.png|docs/images/screenshots/17-crop-image.png|0644
docs/images/screenshots/18-set-dates.png|docs/images/screenshots/18-set-dates.png|0644
docs/images/screenshots/19-create-collage.png|docs/images/screenshots/19-create-collage.png|0644
docs/images/screenshots/20-review-web-export.png|docs/images/screenshots/20-review-web-export.png|0644
docs/images/screenshots/21-video-menu-overview.png|docs/images/screenshots/21-video-menu-overview.png|0644
docs/images/screenshots/22-video-av1-presets.png|docs/images/screenshots/22-video-av1-presets.png|0644
docs/images/screenshots/23-video-utilities.png|docs/images/screenshots/23-video-utilities.png|0644
src/bin/kim_gallery_chooser.py|bin/kim_gallery_chooser.py|0644
src/bin/kim_photo_story_dialog.py|bin/kim_photo_story_dialog.py|0644
src/bin/kim_photo_story_preview.py|bin/kim_photo_story_preview.py|0644
src/bin/kim_story_publication.py|bin/kim_story_publication.py|0644
src/bin/kim_gallery_viewer.py|bin/kim_gallery_viewer.py|0644
src/bin/kim_story_publish.py|bin/kim_story_publish.py|0644
src/bin/kim_video_convert.py|bin/kim_video_convert.py|0644
src/bin/kim_pdf_pages.py|bin/kim_pdf_pages.py|0644
src/bin/kim_pdf_extract.py|bin/kim_pdf_extract.py|0644
src/bin/kim_convert.py|bin/kim_convert.py|0644
src/bin/kim_resize.py|bin/kim_resize.py|0644
src/bin/kim_transform.py|bin/kim_transform.py|0644
src/bin/kim_cli.py|bin/kim_cli.py|0644
src/bin/kim_privacy.py|bin/kim_privacy.py|0644
KIMNG_RUNTIME_FILES

# Retired runtime artifacts from earlier KIMng installations.
# These exact paths are removed only inside an owned runtime.
retired_runtime_files=(
  bin/kim_job_process.py
  bin/kim_icon_svg.py
  bin/kim_webexport_review.py
  docs/images/screenshots/kim6-animated-gif-dialog.png
  docs/images/screenshots/kim6-collage-dialog.png
  docs/images/screenshots/kim6-convert-menu.png
  docs/images/screenshots/kim6-metadata-menu.png
  docs/images/screenshots/kim6-photo-actions.png
  docs/images/screenshots/kim6-recipe-editor.png
  docs/images/screenshots/kim6-recipes-menu.png
  docs/images/screenshots/kim6-settings-dialog.png
  docs/images/screenshots/kim6-settings-general.png
  docs/images/screenshots/kim6-video-conversion.png
  docs/images/screenshots/kim6-video-utilities.png
  docs/reference/STEP2_IMPLEMENTATION.html
)

# Shared ownership contract for installed static service menus.
# Both installer and uninstaller use the same exact runtime paths.
menu_is_kimng() {
  [ -f "$1" ] && [ ! -L "$1" ] || return 1

  python3 -B - "$1" "$RUNTIME" "$SOURCE_DIR/src/bin" <<'KIMNG_MENU_OWNERSHIP'
from pathlib import Path
import sys

path = Path(sys.argv[1])
runtime = Path(sys.argv[2])

sys.path.insert(0, sys.argv[3])

from kim_desktop_exec import DIRECT_MODULES, exec_argument

try:
    lines = path.read_text(encoding="utf-8").splitlines()

    # Ownership must be declared in the Desktop Entry group.
    section = None
    managed = []
    commands = []

    for line in lines:
        if line.startswith("[") and line.endswith("]"):
            section = line

        if (
            section == "[Desktop Entry]"
            and line.startswith("X-KIMng-Managed=")
        ):
            managed.append(line.split("=", 1)[1])

        if line.startswith("Exec="):
            commands.append(line.split("=", 1)[1])

    if managed != ["true"] or not commands:
        sys.exit(1)

    dispatcher = exec_argument(str(runtime / "bin/kim_all"))

    allowed = (
        dispatcher,
        *(
            "python3 " + exec_argument(str(runtime / "bin" / module))
            for module in sorted(DIRECT_MODULES)
        ),
    )

    def valid(command):
        return any(
            command == prefix
            or command.startswith(prefix + " ")
            or command.startswith(prefix + "\t")
            for prefix in allowed
        )

    if not all(valid(command) for command in commands):
        sys.exit(1)

except (OSError, UnicodeError, ValueError):
    sys.exit(1)
KIMNG_MENU_OWNERSHIP
}
