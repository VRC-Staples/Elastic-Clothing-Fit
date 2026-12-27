"""Import a single avatar and its resources without keeping a temporary directory alive."""

from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper

from . import avatar_import
from .avatar_mesh import InputConflict, _AvatarOperation


def _unpack(archive, folder, member):
    files = {}
    models = []
    total = 0
    if len(archive.filelist) > 4096:
        raise ValueError('Use an archive with at most 4096 entries.')
    for entry in archive.infolist():
        name = entry.filename.replace('\\', '/')
        parts = name.rstrip('/').split('/')
        if (entry.flag_bits & 1 or any(not part or part in ('.', '..') or ':' in part or part.endswith((' ', '.'))
                                      or PureWindowsPath(part).is_reserved() for part in parts)):
            raise ValueError('Use an unencrypted ZIP with relative file names and no parent paths.')
        if entry.is_dir():
            continue
        if entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise ValueError('Use a ZIP with stored or deflated files.')
        total += entry.file_size
        if total > 512 * 1024**2:
            raise ValueError('Use a ZIP smaller than 512 MiB after extraction.')
        if name.casefold() in files:
            raise ValueError(f'Duplicate archive path: {name}')
        path = folder.joinpath(*parts)
        files[name.casefold()] = (entry, path)
        if path.suffix.lower() in avatar_import.EXTENSIONS:
            models.append(name)
    if not models:
        raise ValueError('No supported avatar in this ZIP. Choose a model ending in ' + ', '.join(avatar_import.EXTENSIONS))
    if not member and len(models) == 1:
        member = models[0]
    if member not in models:
        raise InputConflict('Enter a Model path from the ZIP: ' + ', '.join(models[:6]), members=models)
    # Stream into new ordinary files only. Never recreate links or executable modes.
    for entry, path in files.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as source, path.open('xb') as output:
            copyfileobj(source, output, 128 * 1024)
    return files[member.casefold()][1]


class EFIT_OT_import_avatar_zip(_AvatarOperation, Operator, ImportHelper):
    bl_idname = 'efit.import_avatar_zip'
    bl_label = 'Import Avatar ZIP'
    bl_description = 'Import a model from a ZIP and pack its textures into the Blender file'
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = '.zip'
    filter_glob: StringProperty(default='*.zip', options={'HIDDEN'})
    member: StringProperty(name='Model path', description='For multiple models, enter the exact path inside the ZIP, for example avatar/body.obj')

    def run(self, context):
        path = Path(bpy.path.abspath(self.filepath))
        if not path.is_file() or path.suffix.lower() != '.zip':
            raise ValueError('Choose an existing ZIP archive.')
        with TemporaryDirectory(prefix='ecf-model-') as temp:
            try:
                with ZipFile(path) as archive:
                    model = _unpack(archive, Path(temp), self.member)
            except (BadZipFile, EOFError, NotImplementedError, OSError, zlib.error) as exc:
                raise ValueError('Use a readable ZIP with supported compression.') from exc
            return avatar_import.import_model(context, model, pack=True)
