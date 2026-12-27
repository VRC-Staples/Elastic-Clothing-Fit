"""Guard the Blender deployment entry points. Only deploy.py install may replace a user add-on."""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import sys


def check(ok, label):
    if not ok:
        print(f"  [FAIL] {label}")
        raise RuntimeError(label)
    print(f"  [PASS] {label}")


def _plain_path(path):
    # Compare the original path, not two resolved paths that may share a redirect.
    if not path.is_absolute() or path.resolve() != path:
        raise RuntimeError(f"Refusing a linked or noncanonical deployment path: {path}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError(f"Refusing a link or Windows reparse point: {path}")
    return info


def _origin(origin, directory):
    if not origin or Path(origin) != directory / "__init__.py":
        raise RuntimeError(f"Unexpected elastic_fit import origin: {origin}")


class Deployment:
    def __init__(self, bpy, *, allow_user=False, uninstall=False):
        parser = argparse.ArgumentParser(allow_abbrev=False)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--profile", type=Path)
        if allow_user:
            mode.add_argument("--user-install", action="store_true")
        if not uninstall:
            parser.add_argument("--zip", required=True)
        self.args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
        self.bpy = bpy
        self.ops = bpy.ops.preferences
        self.addons = bpy.context.preferences.addons
        self.directory = self._target()
        self.existing = os.path.lexists(self.directory)
        if self.existing:
            if not uninstall or self.args.profile is not None:
                raise RuntimeError(f"The add-on directory already exists: {self.directory}")
        elif "elastic_fit" in self.addons or "elastic_fit" in sys.modules:
            raise RuntimeError("Blender already loaded elastic_fit. Expected a clean profile.")

    def _target(self):
        resource = self.bpy.utils.user_resource
        scripts = Path(resource("SCRIPTS"))
        profile = self.args.profile
        if profile is not None:
            config = Path(resource("CONFIG"))
            if (not profile.name.startswith("ecf-deploy-") or profile != Path(os.environ["TEMP"])
                    or scripts != profile / "scripts" or config != profile / "config"
                    or scripts != Path(os.environ["BLENDER_USER_SCRIPTS"]) or config != Path(os.environ["BLENDER_USER_CONFIG"])
                    or not scripts.is_dir() or not config.is_dir()):
                raise RuntimeError("Blender is not using the disposable deployment profile.")
            _plain_path(config)
        _plain_path(scripts)
        addons = scripts / "addons"
        if Path(resource("SCRIPTS", path="addons")) != addons:
            raise RuntimeError("Blender selected an add-ons directory outside the deployment profile.")
        _plain_path(addons)
        directory = addons / "elastic_fit"
        _plain_path(directory)
        return directory

    def _identity(self):
        if self._target() != self.directory:
            raise RuntimeError("The deployment directory changed.")
        source = _plain_path(self.directory / "__init__.py")
        if source is None or not stat.S_ISREG(source.st_mode) or source.st_nlink != 1:
            raise RuntimeError(f"Expected an independent add-on package at {self.directory}")
        return self.directory.stat(), source

    def _check_import(self):
        importlib.invalidate_caches()
        spec = importlib.util.find_spec("elastic_fit")
        _origin(spec.origin if spec else None, self.directory)

    def install(self):
        check(self.ops.addon_install(filepath=self.args.zip, overwrite=False) == {"FINISHED"}, "Installed the add-on")
        self.identity = self._identity()
        self._check_import()
        check(self.ops.addon_enable(module="elastic_fit") == {"FINISHED"}, "Enabled the add-on")
        self._check_loaded()
        check("elastic_fit" in self.addons, "elastic_fit in addons after enable")
        scene = self.bpy.context.scene
        check(hasattr(scene, "efit_props"), "efit_props registered on scene")
        check(scene.efit_props.ui_tab == "FULL", "ui_tab default is FULL")
        check(scene.efit_props.fit_mode == "FULL", "fit_mode default is FULL")
        check(hasattr(self.bpy.types, "SVRC_PT_elastic_fit"), "panel class registered")

    def _check_loaded(self):
        _origin(getattr(sys.modules.get("elastic_fit"), "__file__", None), self.directory)
        self._check_identity()

    def _check_identity(self):
        if not all(os.path.samestat(a, b) for a, b in zip(self.identity, self._identity())):
            raise RuntimeError("The installed package changed. Refusing to remove it.")

    def save(self):
        check(self.bpy.ops.wm.save_userpref() == {"FINISHED"}, "Preferences saved")

    def uninstall_existing(self):
        if not self.existing:
            print("  [PASS] No previous installation")
            return
        import addon_utils

        self.identity = self._identity()
        self._check_import()
        if "elastic_fit" in sys.modules:
            self._check_loaded()
        if not any(
            getattr(module, "__file__", None) and Path(module.__file__) == self.directory / "__init__.py"
            and module.bl_info.get("name") == ".Staples. Elastic Clothing Fit"
            for module in addon_utils.modules()
        ):
            raise RuntimeError(f"Cannot identify the previous Elastic Clothing Fit installation: {self.directory}")
        self.remove()

    def remove(self):
        if "elastic_fit" in self.addons:
            self._check_loaded()
            check(self.ops.addon_disable(module="elastic_fit") == {"FINISHED"}, "Disabled the add-on")
            check("elastic_fit" not in self.addons, "elastic_fit removed from addons after disable")
            check(not hasattr(self.bpy.context.scene, "efit_props"), "efit_props unregistered from scene")
            if self.args.profile is None:
                self.save()
        # Blender's addon_remove can delete files and then fail without a redraw area.
        self._check_identity()
        shutil.rmtree(self.directory)
        check(not os.path.lexists(self.directory), "Removed the add-on directory")
