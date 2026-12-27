"""Screenshot failures must preserve older output without reporting completion."""

import datetime
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'blender_screenshot.py'
TIMESTAMP = '20000126_010203'
VIEWS = ('front', 'back', 'left', 'right', 'top', 'bottom')


class _Vector(tuple):
    x = property(lambda self: self[0])
    y = property(lambda self: self[1])
    z = property(lambda self: self[2])

    def __add__(self, other):
        return _Vector(a + b for a, b in zip(self, other))

    def __sub__(self, other):
        return _Vector(a - b for a, b in zip(self, other))

    def __mul__(self, scale):
        return _Vector(a * scale for a in self)

    def to_track_quat(self, _track, _up):
        return SimpleNamespace(to_euler=lambda: (0, 0, 0))


@pytest.fixture
def run_screenshot(tmp_path, monkeypatch):
    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2000, 1, 26, 1, 2, 3, tzinfo=tz)

    blend = tmp_path / 'input.blend'
    blend.touch()
    monkeypatch.setattr(datetime, 'datetime', Clock)
    monkeypatch.setattr(sys, 'argv', ['blender', '--', '--blend-file', str(blend), '--out-dir', str(tmp_path)])
    monkeypatch.setitem(sys.modules, 'mathutils', SimpleNamespace(Vector=_Vector))

    def invoke(scene, *, data=None, render=None):
        wm = SimpleNamespace(open_mainfile=lambda **kwargs: {'FINISHED'})
        ops = SimpleNamespace(wm=wm, render=SimpleNamespace(render=render))
        monkeypatch.setitem(sys.modules, 'bpy', SimpleNamespace(ops=ops, data=data, context=SimpleNamespace(scene=scene)))
        runpy.run_path(str(SCRIPT), run_name='__main__')

    return invoke


def test_screenshot_failure_preserves_old_and_same_second_directories(tmp_path, run_screenshot, capsys):
    root = tmp_path / 'fit-test'
    for day in range(1, 27):
        folder = root / f'200001{day:02}_010203'
        folder.mkdir(parents=True)
        (folder / 'front.png').write_bytes(b'not owned by this run')
    previous = set(root.iterdir())

    class Scene:
        render = SimpleNamespace()

        @property
        def objects(self):
            raise RuntimeError('cannot evaluate scene')

    with pytest.raises(RuntimeError, match='cannot evaluate scene'):
        run_screenshot(Scene())
    assert '[SCREENSHOTS]' not in capsys.readouterr().out
    for folder in previous:
        assert (folder / 'front.png').read_bytes() == b'not owned by this run'
    new_folder, = set(root.iterdir()) - previous
    assert new_folder.is_dir() and not list(new_folder.iterdir())


@pytest.mark.parametrize('collision', [False, True], ids=['fresh-second', 'same-second'])
@pytest.mark.parametrize('outcome', ['cancelled', 'raised', 'no-file', 'empty-file', 'success'])
def test_screenshot_receipt_requires_all_views_after_first_write(tmp_path, run_screenshot, capsys, collision, outcome):
    root = tmp_path / 'fit-test'
    old_names = ['20000125_010203']
    if collision:
        old_names.append(TIMESTAMP)
    previous = {}
    for name in old_names:
        path = root / name / 'front.png'
        path.parent.mkdir(parents=True)
        previous[path] = f'prior render: {name}'.encode()
        path.write_bytes(previous[path])

    scene = SimpleNamespace(
        objects=(),
        collection=SimpleNamespace(objects=SimpleNamespace(link=lambda _obj: None)),
        render=SimpleNamespace(image_settings=SimpleNamespace()),
        eevee=SimpleNamespace(),
    )
    datablocks = SimpleNamespace(new=SimpleNamespace, remove=lambda _item: None)
    data = SimpleNamespace(
        cameras=datablocks,
        lights=datablocks,
        objects=SimpleNamespace(
            new=lambda *, name, object_data: SimpleNamespace(name=name, data=object_data),
            remove=lambda _obj, *, do_unlink: None,
        ),
    )
    attempts = []

    def render(*, write_still):
        assert write_still
        path = Path(scene.render.filepath)
        attempts.append(path)
        if path.name == 'back.png':
            assert path.with_name('front.png').read_bytes() == b'rendered: front'
            if outcome in ('cancelled', 'raised'):
                path.write_bytes(b'partial render')
                if outcome == 'raised':
                    raise RuntimeError('renderer interrupted')
                return {'CANCELLED'}
            if outcome == 'no-file':
                return {'FINISHED'}
            if outcome == 'empty-file':
                path.touch()
                return {'FINISHED'}
        path.write_bytes(f'rendered: {path.stem}'.encode())
        return {'FINISHED'}

    with pytest.raises(SystemExit) as exc:
        run_screenshot(scene, data=data, render=render)

    new_folder, = set(root.iterdir()) - {path.parent for path in previous}
    if collision:
        assert new_folder.name.startswith(f'{TIMESTAMP}_')
    else:
        assert new_folder.name == TIMESTAMP
    assert attempts == [new_folder / f'{view}.png' for view in VIEWS]
    for path, old_bytes in previous.items():
        assert list(path.parent.iterdir()) == [path]
        assert path.read_bytes() == old_bytes
    expected_files = {f'{view}.png': f'rendered: {view}'.encode() for view in VIEWS}
    details = {
        'cancelled': 'CANCELLED',
        'raised': 'renderer interrupted',
        'no-file': 'back.png',
        'empty-file': 'render did not write a non-empty PNG file',
    }
    if outcome in ('cancelled', 'raised'):
        expected_files['back.png'] = b'partial render'
    elif outcome == 'no-file':
        del expected_files['back.png']
    elif outcome == 'empty-file':
        expected_files['back.png'] = b''
    assert {path.name: path.read_bytes() for path in new_folder.iterdir()} == expected_files

    captured = capsys.readouterr()
    receipts = [line for line in captured.out.splitlines() if line.startswith('[SCREENSHOTS]')]
    if outcome == 'success':
        assert exc.value.code == 0
        assert receipts == [f'[SCREENSHOTS] {new_folder}']
    else:
        assert exc.value.code == 1
        assert not receipts
        assert 'render failed for back:' in captured.err
        assert details[outcome] in captured.err
