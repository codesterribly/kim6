"""Self-contained authored Recipe data for editor and runner tests."""


def build_new_draft():
    return {
        'schema': 4, 'id': 'test-export', 'name': 'Test export',
        'description': 'JPEG export for the editor fixture.', 'media': 'image',
        'parameters': [],
        'steps': [
            {'op': 'image.auto_orient'},
            {'op': 'image.convert', 'format': 'jpeg', 'quality': 95},
            {'op': 'file.rename_output', 'pattern': '{filename}_export'},
        ],
        'destination': {'mode': 'beside'},
    }


DEMO_RECIPE = {
    **build_new_draft(),
    'id': 'test-client-export',
    'name': 'Parameterized Client Export',
    'parameters': [
        {'id': 'project_name', 'label': 'Client or project name', 'type': 'text',
         'required': True, 'help': 'Required. Used for the output folder and filename prefix.'},
        {'id': 'do_resize', 'label': 'Resize images to fit', 'type': 'boolean', 'default': True},
        {'id': 'max_edge', 'label': 'Maximum image dimension', 'type': 'integer',
         'minimum': 300, 'maximum': 8000, 'default': 1600,
         'help': 'Fits within this limit while keeping proportions. Smaller images are not enlarged.',
         'visible_when': {'param': 'do_resize', 'equals': True}},
        {'id': 'jpeg_quality', 'label': 'JPEG quality', 'type': 'integer', 'default': 95},
        {'id': 'strip_gps', 'label': 'Remove GPS metadata', 'type': 'boolean', 'default': True},
    ],
    'steps': [
        {'op': 'image.auto_orient'},
        {'op': 'image.resize', 'max_width': 1600, 'max_height': 1600, 'upscale': False,
         'enabled_when': {'param': 'do_resize', 'equals': True},
         'bindings': {'max_width': 'max_edge', 'max_height': 'max_edge'}},
        {'op': 'image.color', 'mode': 'srgb'},
        {'op': 'image.convert', 'format': 'jpeg', 'quality': 95, 'bindings': {'quality': 'jpeg_quality'}},
        {'op': 'metadata.strip_gps', 'enabled_when': {'param': 'strip_gps', 'equals': True}},
        {'op': 'file.rename_output', 'pattern': '{param:project_name}_{filename}'},
    ],
    'destination': {'mode': 'subfolder', 'folder': '{param:project_name}'},
}
