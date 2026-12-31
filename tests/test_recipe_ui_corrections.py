"""Native Qt regression checks for Run and Crop review usability."""
import unittest
import test_recipes as base


class ReviewUsabilityTests(unittest.TestCase):
    run_gui = base.RecipeGuiTests.run_gui

    def test_selected_files_have_eight_visible_rows(self):
        self.run_gui('''
from PySide6.QtWidgets import QApplication
from kim_recipe_run import RunRecipeDialog
app = QApplication([])
d = RunRecipeDialog(None, [f'/tmp/photo{i}.jpg' for i in range(12)])
d.resize(1120, 680); d.show(); app.processEvents()
height = d.inputs.sizeHintForRow(0)
assert d.inputs.viewport().height() >= height * 8, (d.inputs.viewport().height(), height)
assert d.diagnostics.isHidden(), 'Empty diagnostics reserve space'
assert d.inputs.columnWidth(1) < 120, 'Status wastes filename space'
d.reject()
''')

    def test_crop_review_has_five_columns_and_plain_output_label(self):
        self.run_gui('''
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from kim_recipe_core import builtins
from kim_crop_standalone import CropReview
app = QApplication([])
with patch.object(CropReview, 'recheck'):
    d = CropReview(builtins()[0], ['/tmp/photo.jpg'])
    d.show(); app.processEvents()
    assert d.table.columnCount() == 5
    assert [d.table.horizontalHeaderItem(i).text() for i in range(5)] == ['Image', 'Original', 'Planned', 'Output', 'Status']
    assert not hasattr(d, 'output_path') and not hasattr(d, 'output_directory')
    d.reject()
''')

    def test_crop_validation_errors_keep_their_original_classification(self):
        self.run_gui('''
import time
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from kim_recipe_core import PreviewRow, builtins
from kim_crop_standalone import CropReview
app = QApplication([])
row = PreviewRow('/tmp/unsupported.img', problems=['Source format is unsupported'])
with patch('kim_crop_standalone.inspect_review_source', return_value=(row, False)):
    d = CropReview(builtins()[0], ['/tmp/unsupported.img']); d.show()
    end = time.monotonic()+5
    while (d.worker is not None or not d.review_rows) and time.monotonic()<end:
        app.processEvents(); time.sleep(.005)
    app.processEvents()
    assert d.status.text() == '0 Ready; 1 Blocked.', d.status.text()
    assert d.table.item(0, 4).text() == 'Blocked'
    assert not d.apply_button.isEnabled()
    assert d.details_button.isVisible()
    d.details_button.click()
    details = d.details.toPlainText()
    assert 'Source format is unsupported' in details
    assert 'already exists' not in details
    assert 'share a planned output' not in details
    d.reject()
''')

    def test_geometry_and_splitter_persistence(self):
        self.run_gui('''
from unittest.mock import patch
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication
from kim_recipe_run import RunRecipeDialog
from kim_review_ui import clamp_review_geometry, restore_splitter

app = QApplication([])

d = RunRecipeDialog(None, ['/tmp/example.jpg'])
d.show()
app.processEvents()

d.resize(700, 610)
d.splitter.setSizes([420, 240])
app.processEvents()

sizes = d.splitter.sizes()
size = d.size()
d.reject()

e = RunRecipeDialog(None, ['/tmp/example.jpg'])
e.show()
app.processEvents()

assert e.size() == size, (e.size(), size)
assert abs(e.splitter.sizes()[0] - sizes[0]) <= 5

for width, height in [(1366, 768), (1920, 1080)]:
    screen = type(
        'Screen',
        (),
        {'availableGeometry': lambda self: QRect(0, 0, width, height)},
    )()

    with patch.object(e, 'screen', return_value=screen):
        e.resize(9000, 9000)
        clamp_review_geometry(e)

        assert e.width() <= width - 24
        assert e.height() <= height - 40

        e.resize(min(1120, width-24), min(680, height-40))
        app.processEvents()

        assert e.inputs.viewport().height() >= (
            8 * e.inputs.sizeHintForRow(0)
        )

e.settings.setValue('splitter', ['broken'])
restore_splitter(
    e.splitter,
    e.settings,
    'splitter',
    [650, 430],
)

assert all(n > 0 for n in e.splitter.sizes())

e.reject()
''')

    def test_technical_disclosures_hide_empty_content(self):
        self.run_gui('''
from PySide6.QtWidgets import QApplication
from kim_recipe_core import PreviewRow
from kim_recipe_run import RunRecipeDialog

app = QApplication([])

d = RunRecipeDialog(None, [])
d.show()
app.processEvents()

view = d.warning_view

assert view.combined_details
assert d.diagnostics.isHidden()
assert d.technical_details_button.isHidden()
assert d.operations_panel.isHidden()
assert d.properties.isHidden()
assert d.operations_button.isHidden()
assert d.properties_button.isHidden()
assert view.isHidden()

# Technical diagnostics alone.
d.diagnostics.setPlainText('Detailed failure')

assert d.technical_details_button.isHidden()
assert d.diagnostics.isHidden()
assert view.technical_text == 'Detailed failure'
assert view.isVisible()
assert view.expand.isEnabled()
assert not view.expand.isChecked()
assert view.details.isHidden()

view.expand.click()
assert view.details.isVisible()
assert 'Detailed failure' in view.details.toPlainText()

view.expand.click()
assert view.details.isHidden()

d.diagnostics.clear()
assert not view.technical_text
assert view.isHidden()

# Preservation warnings alone.
row = PreviewRow(
    '/tmp/source.psd',
    warnings=[
        'PSD compatibility: best-effort reconstruction',
        'Unprofiled RGB/grayscale source assumed sRGB',
    ],
)

view.set_rows([row])

assert view.isVisible()
assert view.summary.isHidden()
assert view.summary.text() == ''
assert view.expand.isEnabled()
assert view.details.isHidden()

view.expand.click()

details = view.details.toPlainText()

assert 'PSD compatibility: best-effort reconstruction' in details, details
assert 'Unprofiled RGB/grayscale source assumed sRGB' in details, details
assert '/tmp/source.psd' in details, details
assert view.details.isVisible()

# Combined diagnostics and preservation warnings.
d.diagnostics.setPlainText('Additional technical failure')

details = view.details.toPlainText()

assert 'Additional technical failure' in details, details
assert 'best-effort reconstruction' in details, details
assert 'sRGB' in details, details
assert '/tmp/source.psd' in details, details

view.expand.click()
assert view.details.isHidden()

# Removing one category must retain the other.
d.diagnostics.clear()
assert view.isVisible()
assert view.expand.isEnabled()

view.set_rows([])
assert view.isHidden()

d.reject()
''')

    def test_crop_column_widths_persist(self):
        self.run_gui('''
from unittest.mock import patch
from PySide6.QtCore import QSettings, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHeaderView
from kim_recipe_core import builtins
from kim_crop_standalone import CropReview

app = QApplication([])
screen = type(
    'Screen', (),
    {'availableGeometry': lambda self: QRect(0, 0, 1920, 1080)}
)()

def settle():
    for _ in range(10):
        app.processEvents()
        QTest.qWait(10)

def share(table):
    return table.columnWidth(3) / (
        table.columnWidth(0) + table.columnWidth(3)
    )

with patch.object(CropReview, 'recheck'):
    d = CropReview(builtins()[0], [])

    with patch.object(d, 'screen', return_value=screen):
        d.resize(1050, 600)
        d.show()
        settle()

        before = share(d.table)

        d.table.setColumnWidth(3, 180)
        settle()

        after = share(d.table)
        assert after < before, (before, after)

        weights = list(d.table._adaptive_columns.weights)
        d.reject()

    settings = QSettings('KIMng', 'CropReviewColumnsV5')
    persisted = [
        int(value)
        for value in settings.value('columnWeightsV1')
    ]
    assert persisted == weights, (persisted, weights)

    e = CropReview(builtins()[0], [])

    with patch.object(e, 'screen', return_value=screen):
        e.resize(1050, 600)
        e.show()
        settle()

        assert e.table._adaptive_columns.weights == weights
        assert abs(share(e.table) - after) < .02

        assert sum(
            e.table.columnWidth(i) for i in range(5)
        ) <= e.table.viewport().width()

        assert not e.table.horizontalScrollBar().isVisible()

        assert all(
            e.table.horizontalHeader().sectionResizeMode(i)
            == QHeaderView.Interactive
            for i in range(5)
        )

        e.reject()
''')


REAL = '''
import copy
import subprocess
import time
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QMessageBox
from kim_recipe_core import builtins, config_path, RecipeLibrary, save_library, load_library, execute
from kim_recipe_run import RunRecipeDialog
app = QApplication([])
root = config_path().parent.parent
first_dir = root/'first'; second_dir = root/'second'; shared = root/'shared'
for directory in (first_dir, second_dir, shared): directory.mkdir()
first = first_dir/'sample.png'; second = second_dir/'sample.png'
for source in (first, second):
    subprocess.run(['magick', '-size', '24x16', 'xc:red', str(source)], check=True)
files = [str(first), str(second)]
before = {source: (source.read_bytes(), source.stat().st_mtime_ns) for source in (first, second)}
def settle(d):
    end = time.monotonic()+18
    while time.monotonic()<end:
        app.processEvents()
        if d.worker is None and d.preflight_worker is None and d.editor_dialog is None: break
        time.sleep(.005)
    app.processEvents()
    assert d.worker is None and d.preflight_worker is None and d.editor_dialog is None

def unchanged():
    for source, value in before.items():
        assert (source.read_bytes(), source.stat().st_mtime_ns) == value
'''


class RealReviewUsabilityTests(unittest.TestCase):
    run_gui = base.RecipeGuiTests.run_gui

    def test_original_default_and_mixed_source_directories(self):
        self.run_gui(REAL + '''
recipe = builtins()[0]
stored = copy.deepcopy(recipe)

d = RunRecipeDialog(recipe, files)
d.show()
settle(d)

assert d.run_button.isEnabled()
assert recipe['destination'] == {'mode': 'beside'}
assert d.destination_controls.entry.text() == ''
assert 'Beside each source' in d.destination_controls.feedback.text()

assert [Path(d.rows[i].output).parent for i in range(2)] == [
    first_dir, second_dir
]

assert len({d.rows[i].output for i in range(2)}) == 2
assert not any(Path(d.rows[i].output).exists() for i in range(2))
assert not (first_dir/'Web').exists()
assert not (second_dir/'Web').exists()
assert d.recipe == recipe == stored == builtins()[0]

d.reject()
unchanged()
''')

    def test_beside_override_invalidates_plan_and_executes_reviewed_paths(self):
        self.run_gui(REAL + '''
recipe = copy.deepcopy(builtins()[0])
recipe['destination'] = {
    'mode': 'subfolder',
    'folder': 'Web',
}
stored = copy.deepcopy(recipe)

d = RunRecipeDialog(recipe, files)
d.show()
settle(d)

assert d.run_button.isEnabled()
assert [Path(d.rows[i].output).parent for i in range(2)] == [
    first_dir/'Web', second_dir/'Web'
]

previous = d.approved_plan
generation = d.generation

actions = d.destination_reset_menu.actions()
beside = next(
    action for action in actions
    if action.text() == 'Beside each source'
)
beside.trigger()

assert d.approved_plan is None
assert not d.run_button.isEnabled()
assert d.generation > generation

settle(d)

assert d.approved_plan != previous
assert d.run_button.isEnabled()
assert d.execution_recipe['destination'] == {'mode': 'beside'}
assert d.recipe == stored

outputs = [d.rows[i].output for i in range(2)]
assert [Path(p).parent for p in outputs] == [first_dir, second_dir]

assert not execute(
    d.execution_recipe,
    files,
    approved_plan=previous,
)[0]['ok']

d.start_execution()
settle(d)

assert d.execution_succeeded
assert [r['output'] for r in d.results] == outputs
assert all(Path(p).is_file() for p in outputs)
assert not (first_dir/'Web').exists()
assert not (second_dir/'Web').exists()
assert d.recipe == stored

d.reject()
unchanged()
''')

    def test_shared_override_binds_review_and_execution(self):
        self.run_gui(REAL + '''
renamed = second.with_name('different.png')
second.rename(renamed)

files[1] = str(renamed)
before[renamed] = before.pop(second)

d = RunRecipeDialog(builtins()[0], files)
d.show()
settle(d)

previous = d.approved_plan
generation = d.generation

with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value=str(shared),
):
    d.destination_controls.choose.click()

assert d.approved_plan is None
assert not d.run_button.isEnabled()
assert d.generation > generation

settle(d)

assert d.run_button.isEnabled()
assert d.chosen == str(shared)
assert d.approved_plan != previous

outputs = [d.rows[i].output for i in range(2)]

assert all(Path(p).parent == shared for p in outputs)
assert d.destination_controls.entry.text() == str(shared)

assert not execute(
    d.execution_recipe,
    files,
    approved_plan=previous,
)[0]['ok']

d.start_execution()
settle(d)

assert d.execution_succeeded
assert [r['output'] for r in d.results] == outputs
assert all(Path(p).is_file() for p in outputs)
assert d.recipe == builtins()[0]

d.reject()
unchanged()
''')

    def test_duplicate_batch_numbering_and_destination_recheck(self):
        self.run_gui(REAL + '''
d = RunRecipeDialog(builtins()[0], files)
d.show()
settle(d)

original = d.approved_plan

with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value=str(shared),
):
    d.destination_controls.choose.click()

assert d.approved_plan is None
assert not d.run_button.isEnabled()

settle(d)

assert d.run_button.isEnabled()
assert d.approved_plan is not None
assert d.approved_plan != original
assert d.problem_count == 0
assert d.ready_count == 2

outputs = [Path(d.rows[i].output) for i in range(2)]

assert len(set(outputs)) == 2
assert all(output.parent == shared for output in outputs)
assert outputs[1].stem == outputs[0].stem + '_1'
assert all(not row.problems for row in d.rows.values())

assert [item.output for item in d.approved_plan] == [
    str(output) for output in outputs
]

assert all(
    d.inputs.topLevelItem(i).text(1) == 'Ready'
    for i in range(2)
)
assert not any(output.exists() for output in outputs)

shared_plan = d.approved_plan

d.destination_controls.beside.click()
settle(d)

assert d.run_button.isEnabled()
assert d.approved_plan != shared_plan
assert d.destination_controls.entry.text() == ''
assert [Path(d.rows[i].output).parent for i in range(2)] == [
    first_dir, second_dir
]
assert not any(output.exists() for output in outputs)

d.reject()
unchanged()
''')

    def test_disk_collision_reviewed_numbering(self):
        self.run_gui(REAL + '''
d = RunRecipeDialog(builtins()[0], [files[0]])
settle(d)
output = Path(d.rows[0].output)
output.parent.mkdir(exist_ok=True)
output.write_bytes(b'occupied')

previous = d.approved_plan
d.start_preflight()
d.show()
settle(d)

numbered = output.with_name(output.stem + '_1' + output.suffix)
row = d.rows[0]

assert not row.problems, row.problems
assert row.output == str(numbered), row.output
assert d.run_button.isEnabled()
assert d.approved_plan is not None
assert d.approved_plan != previous
assert d.approved_plan[0].output == str(numbered)
assert output.read_bytes() == b'occupied'
assert not numbered.exists()

d.start_execution()
settle(d)

assert d.execution_succeeded, d.results
assert len(d.results) == 1
assert d.results[0]['ok'], d.results
assert d.results[0]['output'] == str(numbered)
assert numbered.is_file()
assert output.read_bytes() == b'occupied'

d.reject()
unchanged()
''')

    def test_user_recipe_editor_preserves_queue_and_invalidates_changed_plan(self):
        self.run_gui(REAL + '''
recipe = builtins()[0]; recipe.update(id='user-test', name='My export', dolphin_shortcut=False)
save_library(RecipeLibrary([recipe]))
d = RunRecipeDialog(recipe, files); settle(d)
d.inputs.setCurrentItem(d.inputs.topLevelItem(1)); selected = d.inputs.currentItem()
old_plan = d.approved_plan
assert d.edit_button.text() == 'Edit Recipe…'
d.edit_recipe(); app.processEvents()
editor = d.editor_dialog.widget
assert editor.recipe['id'] == recipe['id'] and not editor.immutable
assert not d.run_button.isEnabled()
editor.name.setText('Updated export'); editor.changed(); assert editor.save()
d.editor_dialog.accept(); settle(d)
assert d.files == files and d.inputs.currentItem() is selected
assert d.recipe['name'] == 'Updated export' and d.approved_plan != old_plan
assert d.worker is None and not d.results and d.run_button.isEnabled()
d.reject(); unchanged()
''')

    def test_builtin_customization_uses_unsaved_duplicate_workflow(self):
        self.run_gui(REAL + '''
stored = builtins()[0]
d = RunRecipeDialog(stored, files); settle(d)
old_plan = d.approved_plan
assert d.edit_button.text() == 'Edit Recipe…'
d.edit_recipe(); app.processEvents()
editor = d.editor_dialog.widget
assert editor.immutable and editor.recipe['id'] == stored['id']
assert load_library().recipes == [] and editor.saved_recipe_id is None
editor.management_buttons['Duplicate to Edit'].click()
assert not editor.immutable and editor.recipe['id'] != stored['id']
assert editor.recipe['destination'] == stored['destination']
assert editor.recipe['steps'] == stored['steps']
assert load_library().recipes == []
with patch('kim_recipe_dialog.QMessageBox.question', return_value=QMessageBox.Discard):
    d.editor_dialog.reject()
settle(d)
assert d.files == files and d.recipe == stored == builtins()[0]
assert d.approved_plan == old_plan and not d.results
assert load_library().recipes == []
d.reject(); unchanged()
''')

    def test_crop_output_label_shows_complete_filename_and_executes_approved_name(self):
        self.run_gui(REAL + '''
from kim_crop_standalone import CropReview
from kim_recipe_execution import RecipeWorker
from kim_image_ops import CROP_DEFAULTS
long_source = first.with_name('a_very_long_descriptive_source_filename_' * 3 + '.png')
first.rename(long_source); before[long_source] = before.pop(first)
recipe = {'schema': 4, 'id': 'crop-check', 'name': 'Crop', 'description': '', 'media': 'image',
          'steps': [dict(op='image.crop', **{**CROP_DEFAULTS, 'aspect': '1:1'}),
                    {'op': 'file.rename_output', 'pattern': '{stem}_crop'}],
          'destination': {'mode': 'beside'}}
d = CropReview(recipe, [str(long_source)]); d.show()
end = time.monotonic()+15
while (d.worker is not None or not d.review_rows) and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.worker is None and d.apply_button.isEnabled(), d.status.text()
output = d.review_rows[0].output
assert d.table.item(0, 3).text() == Path(output).name
assert d.table.item(0, 3).toolTip() == output
assert output in d.details.toPlainText()
assert not d.details.isVisible()
assert d.details_button.isVisible()
assert d.destination_entry.placeholderText() == ''
assert d.table.columnCount() == 5
from kim_review_ui import review_title
assert d.windowTitle() == review_title("Crop")
d.approve(); assert d.approved_plan
worker = RecipeWorker(d.approved, d.files, approved_plan=d.approved_plan, standalone_crop=True)
worker.run()
assert not worker.error and worker.results[0]['ok'], (worker.error, worker.results)
assert worker.results[0]['output'] == output and Path(output).is_file()
unchanged()
''')

    def test_crop_review_accepts_new_shared_web_directory(self):
        self.run_gui(REAL + '''
from kim_crop_standalone import CropReview
from kim_recipe_execution import RecipeWorker
from kim_image_ops import CROP_DEFAULTS
sources = []
for index in range(5):
    source = first_dir / (('long_descriptive_source_filename_' * 4) + f'{index}.png')
    subprocess.run(['magick', '-size', '24x16', 'xc:blue', str(source)], check=True)
    sources.append(str(source))
recipe = {'schema': 4, 'id': 'crop-check', 'name': 'Crop', 'description': '', 'media': 'image',
          'steps': [dict(op='image.crop', **{**CROP_DEFAULTS, 'aspect': '1:1'}),
                    {'op': 'file.rename_output', 'pattern': '{stem}_crop'}],
          'destination': {'mode': 'beside'}}
d = CropReview(recipe, sources); d.show()
end = time.monotonic()+15
while (d.worker is not None or not d.review_rows) and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
web = first_dir/'Web'; web.mkdir()
occupied = web/(('long_descriptive_source_filename_' * 4) + '0_crop.png')
occupied.write_bytes(b'occupied')
d.destination_entry.setText(str(web)); d.destination_controls.submit()
end = time.monotonic()+15
while d.worker is not None and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.apply_button.isEnabled(), d.status.text()
assert '5 Ready; 0 Blocked' in d.status.text()
assert Path(d.review_rows[0].output).name == occupied.stem + '_1' + occupied.suffix
assert occupied.read_bytes() == b'occupied'
web2 = first_dir/'Web2'
d.destination_entry.setText(str(web2)); d.destination_controls.submit()
end = time.monotonic()+15
while d.worker is not None and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.apply_button.isEnabled(), d.status.text()
outputs = [row.output for row in d.review_rows]
assert len(outputs) == 5 and all(Path(path).parent == web2 for path in outputs)
from PySide6.QtCore import QRect
for width, height in [(1366, 768), (1920, 1080)]:
    screen = type('Screen', (), {'availableGeometry': lambda self, w=width, h=height: QRect(0, 0, w, h)})()
    with patch.object(d, 'screen', return_value=screen):
        d.resize(width-24, min(680, height-40)); app.processEvents()
        assert sum(d.table.columnWidth(i) for i in range(5)) <= d.table.viewport().width()
        assert not d.table.horizontalScrollBar().isVisible()
d.table.setCurrentCell(3, 3)
assert d.table.item(3, 3).text() == Path(outputs[3]).name
assert d.table.item(3, 3).toolTip() == outputs[3]
d.approve(); assert d.approved_plan
worker = RecipeWorker(d.approved, d.files, approved_plan=d.approved_plan, standalone_crop=True)
worker.run()
assert not worker.error and len(worker.results) == 5, (worker.error, worker.results)
assert [result['output'] for result in worker.results] == outputs
assert all(result['ok'] and Path(result['output']).is_file() for result in worker.results)
''')



    def test_crop_cancel_returns_to_settings_without_execution(self):
        self.run_gui(REAL + '''
from PySide6.QtWidgets import QDialog
from kim_crop_standalone import run_standalone_crop

recipe = {
    'schema': 4,
    'id': 'crop-cancel-check',
    'name': 'Crop',
    'description': '',
    'media': 'image',
    'steps': [
        {'op': 'file.rename_output', 'pattern': '{stem}_crop'}
    ],
    'destination': {'mode': 'beside'},
}

for result in (QDialog.Rejected, 131):
    with patch('kim_crop_standalone.CropReview') as review:
        with patch('kim_crop_standalone.RecipeWorker') as execution:
            review.return_value.exec.return_value = result
            status = run_standalone_crop(recipe, [files[0]])
            assert status == 131, status
            execution.assert_not_called()

with patch('kim_crop_standalone.CropReview') as review:
    with patch('kim_crop_standalone.RecipeWorker') as execution:
        review.return_value.exec.return_value = QDialog.Accepted
        review.return_value.approved = None
        review.return_value.approved_plan = None

        status = run_standalone_crop(recipe, [files[0]])
        assert status == 1, status
        execution.assert_not_called()

unchanged()
''')

    def test_crop_preserves_directory_alias_destination(self):
        self.run_gui(REAL + '''
from kim_crop_standalone import CropReview
from kim_recipe_execution import RecipeWorker

alias = shared.with_name("crop-destination-alias")
alias.symlink_to(shared, target_is_directory=True)

recipe = {
    'schema': 4,
    'id': 'crop-alias-check',
    'name': 'Crop',
    'description': '',
    'media': 'image',
    'steps': [
        {'op': 'file.rename_output', 'pattern': '{stem}_crop'}
    ],
    'destination': {'mode': 'beside'},
}

d = CropReview(recipe, [files[0]])
d.show()

def wait_for_review():
    end = time.monotonic() + 15
    while time.monotonic() < end:
        app.processEvents()
        if d.worker is None and d.review_rows:
            return
        time.sleep(.005)
    raise AssertionError("Crop review did not complete")

wait_for_review()
assert d.apply_button.isEnabled(), d.status.text()

# Manually entered symbolic destination.
d.destination_entry.setText(str(alias))
d.destination_controls.submit()
wait_for_review()

assert d.apply_button.isEnabled(), d.status.text()
assert d.destination_entry.text() == str(alias)
assert d.recipe['destination']['path'] == str(alias)
assert Path(d.review_rows[0].output).parent == alias

# Directory chooser must preserve the same logical path.
with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value=str(alias)
):
    d.change_destination()

wait_for_review()
assert d.apply_button.isEnabled(), d.status.text()
assert d.destination_entry.text() == str(alias)

expected = d.review_rows[0].output
assert Path(expected).parent == alias

# Approval and actual publication.
d.approve()
assert d.approved_plan
assert d.approved_plan[0].output == expected

worker = RecipeWorker(
    d.approved, d.files, approved_plan=d.approved_plan,
    standalone_crop=True
)
worker.run()

assert not worker.error, worker.error
assert worker.results[0]['ok'], worker.results
assert worker.results[0]['output'] == expected
assert (shared / Path(expected).name).is_file()

unchanged()
''')

    def test_crop_duplicate_batch_summary_and_destination_recheck(self):
        self.run_gui(REAL + '''
from kim_crop_standalone import CropReview
recipe = {'schema': 4, 'id': 'duplicate-crop', 'name': 'Crop', 'description': '', 'media': 'image',
          'steps': [{'op': 'file.rename_output', 'pattern': '{stem}_copy'}],
          'destination': {'mode': 'directory', 'ask': False, 'path': str(shared)}}
d = CropReview(recipe, files); d.show()
end = time.monotonic()+15
while (d.worker is not None or not d.review_rows) and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.apply_button.isEnabled(), d.status.text()
assert '2 Ready; 0 Blocked.' in d.status.text()
shared_outputs = [row.output for row in d.review_rows]
assert len(set(shared_outputs)) == 2
assert all(Path(path).parent == shared for path in shared_outputs)
assert not any(row.problems for row in d.review_rows)
d.destination_entry.clear(); d.destination_controls.submit()
end = time.monotonic()+15
while d.worker is not None and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.apply_button.isEnabled(), d.status.text()
assert '2 Ready; 0 Blocked.' in d.status.text()
d.reject(); unchanged()
''')

    def test_cancelled_directory_choice_preserves_reviewed_destination(self):
        self.run_gui(REAL + '''
d = RunRecipeDialog(builtins()[0], [files[0]])
d.show()
settle(d)

assert d.run_button.isEnabled()

previous = d.approved_plan
generation = d.generation
output = d.rows[0].output

with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value='',
):
    d.destination_controls.choose.click()

settle(d)

assert d.approved_plan == previous
assert d.generation == generation
assert d.rows[0].output == output
assert d.run_button.isEnabled()
assert d.destination_controls.entry.text() == ''
assert d.worker is None
assert not Path(output).exists()

with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value=str(shared),
):
    d.destination_controls.choose.click()

settle(d)

assert d.run_button.isEnabled()
assert d.approved_plan != previous
assert Path(d.rows[0].output).parent == shared

shared_plan = d.approved_plan
shared_output = d.rows[0].output

with patch(
    'kim_review_ui.QFileDialog.getExistingDirectory',
    return_value='',
):
    d.destination_controls.choose.click()

settle(d)

assert d.approved_plan == shared_plan
assert d.rows[0].output == shared_output
assert d.destination_controls.entry.text() == str(shared)
assert d.run_button.isEnabled()

d.destination_controls.beside.click()
settle(d)

assert d.run_button.isEnabled()
assert Path(d.rows[0].output).parent == first_dir
assert d.recipe == builtins()[0]
assert not Path(output).exists()
assert not Path(shared_output).exists()

d.reject()
unchanged()
''')

    def test_crop_disk_collision_summary_and_details_disable_apply(self):
        self.run_gui(REAL + '''
from kim_crop_standalone import CropReview
recipe = {'schema': 4, 'id': 'crop-check', 'name': 'Crop', 'description': '', 'media': 'image',
          'steps': [{'op': 'file.rename_output', 'pattern': '{stem}_crop'}],
          'destination': {'mode': 'beside'}}
output = first.with_name('sample_crop.png'); output.write_bytes(b'occupied')
d = CropReview(recipe, [files[0]]); d.show()
end = time.monotonic()+15
while (d.worker is not None or not d.review_rows) and time.monotonic()<end:
    app.processEvents(); time.sleep(.005)
assert d.worker is None and d.apply_button.isEnabled(), d.status.text()
numbered = output.with_name(output.stem + '_1' + output.suffix)
assert d.table.item(0, 3).text() == numbered.name
assert d.table.item(0, 3).toolTip() == str(numbered)
assert d.table.item(0, 4).text() == 'Ready'
assert '1 Ready; 0 Blocked.' in d.status.text()
assert d.review_rows[0].output == str(numbered)
assert not numbered.exists()
d.approve()
assert d.approved_plan is not None
assert d.approved_plan[0].output == str(numbered)
assert output.read_bytes() == b'occupied'
d.reject(); unchanged()
''')

    def test_saved_customization_selects_user_copy_without_mutating_builtin(self):
        self.run_gui(REAL + '''
stored = builtins()[0]
d = RunRecipeDialog(stored, files); settle(d)
d.edit_recipe(); app.processEvents()
editor = d.editor_dialog.widget
editor.management_buttons['Duplicate to Edit'].click()
new_id = editor.recipe['id']
editor.name.setText('My customized export'); editor.changed()
assert editor.save()
d.editor_dialog.accept(); settle(d)
assert d.selected_id == new_id and d.edit_button.text() == 'Edit Recipe…'
assert d.files == files and builtins()[0] == stored
assert load_library().recipes[0]['id'] == new_id
assert d.worker is None and not d.results
d.reject(); unchanged()
''')

    def test_crop_default_columns_fit_desktop_widths_and_remain_resizable(self):
        self.run_gui('''
from unittest.mock import patch
from PySide6.QtCore import QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from kim_recipe_core import builtins
from kim_crop_standalone import CropReview
app = QApplication([])
with patch.object(CropReview, 'recheck'):
    d = CropReview(builtins()[0], ['/tmp/photo.jpg'])
    screen = type('Screen', (), {'availableGeometry': lambda self: QRect(0, 0, 1920, 1080)})()
    with patch.object(d, 'screen', return_value=screen):
        d.resize(1050, 600); d.show(); app.processEvents()
        ratio = d.table.columnWidth(0) / d.table.columnWidth(3)
        assert .8 <= ratio <= 1.2, (ratio, [d.table.columnWidth(i) for i in range(5)])
        assert sum(d.table.columnWidth(i) for i in range(5)) <= d.table.viewport().width()
        assert d.table.columnWidth(1) < 160 and d.table.columnWidth(4) < 120, [d.table.columnWidth(i) for i in range(5)]
        d.resize(1400, 650); app.processEvents()
        assert sum(d.table.columnWidth(i) for i in range(5)) <= d.table.viewport().width()
        def output_share(table):
            return table.columnWidth(3) / (
                table.columnWidth(0) + table.columnWidth(3)
            )

        original_share = output_share(d.table)

        d.table.setColumnWidth(3, 280)
        for _ in range(3):
            app.processEvents()

        adjusted_share = output_share(d.table)
        assert adjusted_share < original_share, (
            original_share, adjusted_share
        )

        d.resize(1100, 650)
        for _ in range(3):
            app.processEvents()

        assert abs(output_share(d.table) - adjusted_share) < .10
        assert sum(d.table.columnWidth(i) for i in range(5)) <= d.table.viewport().width()
        assert not d.table.horizontalScrollBar().isVisible()
        saved_share = output_share(d.table)
    d.close()
    e = CropReview(builtins()[0], ['/tmp/photo.jpg'])

    with patch.object(e, 'screen', return_value=screen):
        e.resize(1100, 650)
        e.show()

        for _ in range(10):
            app.processEvents()
            QTest.qWait(10)

        widths = [
            e.table.columnWidth(i) for i in range(5)
        ]

        assert sum(widths) <= e.table.viewport().width(), (
            widths, e.table.viewport().width()
        )

        assert abs(output_share(e.table) - saved_share) < .03
        assert e.table.columnWidth(3) > 0
        assert not e.table.horizontalScrollBar().isVisible(), (
            widths,
            e.table.viewport().width(),
            e.table.horizontalScrollBar().maximum(),
        )
        e.reject()
''')
