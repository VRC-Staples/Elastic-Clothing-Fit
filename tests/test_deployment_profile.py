"""Guard the Blender deployment entry points. Only deploy.py install may replace a user add-on."""

import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys
from tempfile import mkdtemp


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


def _node(path, kind, *, optional=False):
    info = _plain_path(path)
    if info is None and optional:
        return None
    if info is None or not kind(info.st_mode) or (kind is stat.S_ISREG and info.st_nlink != 1):
        raise RuntimeError(f"Unexpected deployment file or directory: {path}")
    return info


def _id(info):
    return [info.st_dev, info.st_ino]


def _package_id(directory):
    info = _node(directory, stat.S_ISDIR, optional=True)
    if info is None:
        return None
    return [_id(info), _id(_node(directory / "__init__.py", stat.S_ISREG))]


def _prefs_stamp(path):
    info = _node(path, stat.S_ISREG, optional=True)
    return None if info is None else [*_id(info), info.st_size, info.st_mtime_ns]


class UserInstall:
    """The host owns the only live renames; Blender saves to a private config."""

    def __init__(self, manifest):
        self.manifest = manifest
        self.plan = json.loads(manifest.read_text(encoding="utf-8"))
        self.directory = Path(self.plan["addons"]) / "elastic_fit"
        self.config = Path(self.plan["config"])
        self.prefs = self.config / "userpref.blend"

    def _check_roots(self):
        if (_id(_node(self.directory.parent, stat.S_ISDIR)) != self.plan["addons_id"]
                or _id(_node(self.config, stat.S_ISDIR)) != self.plan["config_id"]):
            raise RuntimeError("The Blender profile changed during installation.")

    def _check_prefs(self):
        if _prefs_stamp(self.prefs) != self.plan["prefs"]:
            raise RuntimeError("Blender preferences changed during installation.")

    @contextmanager
    def replace_package(self, source):
        self._check_roots()
        self._check_prefs()
        if _package_id(self.directory) != self.plan["previous"]:
            raise RuntimeError("The previous add-on changed after inspection.")
        if _package_id(source) is None:
            raise RuntimeError("No staged add-on was installed.")

        workspace = Path(mkdtemp(prefix=".ecf-install-", dir=self.directory.parent))
        workspace_id = _id(_node(workspace, stat.S_ISDIR))
        config = config_id = None
        clean = True
        try:
            config = Path(mkdtemp(prefix=".ecf-install-", dir=self.config))
            config_id = _id(_node(config, stat.S_ISDIR))
            candidate = workspace / "candidate"
            backup = workspace / "previous"
            saved = config / self.prefs.name
            if self.plan["prefs"] is not None:
                shutil.copyfile(self.prefs, saved)
            initial_staged_prefs = _prefs_stamp(saved)
            shutil.copytree(source, candidate, symlinks=True)
            candidate_id = _package_id(candidate)
            self.plan.update(candidate=candidate_id, activation_config=str(config), activation_config_id=config_id)
            self.manifest.write_text(json.dumps(self.plan), encoding="utf-8")

            self._check_roots()
            self._check_prefs()
            if _package_id(self.directory) != self.plan["previous"]:
                raise RuntimeError("The previous add-on changed before replacement.")
            # The private sibling stays available if the host itself is killed.
            print(f"User-install recovery directory: {workspace}", flush=True)
            committed_prefs = None
            try:
                if self.plan["previous"] is not None:
                    self.directory.rename(backup)
                candidate.rename(self.directory)
                yield config
                self._check_roots()
                self._check_prefs()
                if (_package_id(self.directory) != candidate_id
                        or _id(_node(workspace, stat.S_ISDIR)) != workspace_id
                        or _package_id(backup) != self.plan["previous"]
                        or _id(_node(config, stat.S_ISDIR)) != config_id):
                    raise RuntimeError("The installer workspace or add-on changed before commit.")
                new_prefs = _prefs_stamp(saved)
                if new_prefs is None or new_prefs == initial_staged_prefs:
                    raise RuntimeError("Blender did not write staged preferences.")
                committed_prefs = new_prefs
                saved.replace(self.prefs)
            except BaseException:
                clean = False
                self._check_roots()
                # If interrupted just after the atomic preference commit, keep
                # the now-committed candidate instead of rolling it back.
                if committed_prefs is None or _prefs_stamp(self.prefs) != committed_prefs:
                    for path, identity, label in ((workspace, workspace_id, "workspace"), (config, config_id, "configuration")):
                        current = _node(path, stat.S_ISDIR, optional=True)
                        if current is None or _id(current) != identity:
                            raise RuntimeError(f"Installer {label} changed; refusing rollback at {workspace}")
                    live = _package_id(self.directory)
                    expected = self.plan["previous"]
                    previous = _package_id(backup)
                    if previous not in (None, expected) or live not in (None, expected, candidate_id):
                        raise RuntimeError(f"Deployment paths changed; recovery files preserved at {workspace}")
                    if expected is not None and live != expected and previous != expected:
                        raise RuntimeError(f"Previous package moved; recovery files preserved at {workspace}")
                    if live == candidate_id:
                        self.directory.rename(candidate)
                    if previous is not None:
                        backup.rename(self.directory)
                clean = True
                raise
        finally:
            if clean:
                for path, identity in ((workspace, workspace_id), (config, config_id)):
                    if path is not None:
                        try:
                            if _id(_node(path, stat.S_ISDIR)) != identity:
                                raise RuntimeError("Installer directory changed")
                            shutil.rmtree(path)
                        except (OSError, RuntimeError) as exc:
                            print(f"[WARN] Could not clean installation scratch directory {path}: {exc}")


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
            parser.add_argument("--transaction", type=Path)
        if not uninstall:
            parser.add_argument("--zip")
        self.args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
        user = allow_user and self.args.user_install
        if allow_user and bool(self.args.transaction) != user:
            parser.error("--transaction is required for --user-install only")
        if not uninstall and bool(self.args.zip) == user:
            parser.error("--zip is required for disposable installs only")
        self.bpy = bpy
        self.ops = bpy.ops.preferences
        self.addons = bpy.context.preferences.addons
        self.directory = self._target()
        self.existing = os.path.lexists(self.directory)
        if self.existing:
            if not user:
                raise RuntimeError(f"The add-on directory already exists: {self.directory}")
        elif user and not uninstall:
            raise RuntimeError(f"The staged user add-on does not exist: {self.directory}")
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
        return _node(self.directory, stat.S_ISDIR), _node(self.directory / "__init__.py", stat.S_ISREG)

    def _check_import(self):
        importlib.invalidate_caches()
        spec = importlib.util.find_spec("elastic_fit")
        _origin(spec.origin if spec else None, self.directory)

    def install(self):
        check(self.ops.addon_install(filepath=self.args.zip, overwrite=False) == {"FINISHED"}, "Installed the add-on")
        self._enable()

    def _enable(self):
        self.identity = self._identity()
        self._check_import()
        # A user preference copied from the old profile may have enabled the
        # candidate during this fresh Blender process's startup.
        if not ("elastic_fit" in self.addons and getattr(sys.modules.get("elastic_fit"), "__addon_enabled__", False)):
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

    def prepare(self):
        if self.existing:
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
            self._disable()  # In memory only; do not change saved preferences.
            self._check_identity()
            check(True, "Identified the previous installation")
        else:
            check(not self.directory.exists(), "No previous installation")
        if self.args.profile is not None:
            return

        config = Path(self.bpy.utils.user_resource("CONFIG"))
        _plain_path(config)
        config.mkdir(parents=True, exist_ok=True)
        addons = self.directory.parent
        addons.mkdir(parents=True, exist_ok=True)
        plan = {
            "addons": str(addons),
            "addons_id": _id(_node(addons, stat.S_ISDIR)),
            "config": str(config),
            "config_id": _id(_node(config, stat.S_ISDIR)),
            "prefs": _prefs_stamp(config / "userpref.blend"),
            "previous": _package_id(self.directory),
        }
        if plan["previous"] != ([_id(info) for info in self.identity] if self.existing else None):
            raise RuntimeError("The previous add-on changed after inspection.")
        manifest = self.args.transaction
        _plain_path(manifest)
        with manifest.open("x", encoding="utf-8") as file:
            json.dump(plan, file)

    def activate(self):
        transaction = UserInstall(self.args.transaction)
        config = Path(transaction.plan["activation_config"])

        def check_profile():
            transaction._check_roots()
            if (_id(_node(config, stat.S_ISDIR)) != transaction.plan["activation_config_id"]
                    or config.parent != transaction.config or Path(self.bpy.utils.user_resource("CONFIG")) != config
                    or self.directory != transaction.directory
                    or _package_id(self.directory) != transaction.plan["candidate"]):
                raise RuntimeError("Blender is not using the staged user-install profile.")

        check_profile()
        self._enable()
        check_profile()
        self.save()

    def _disable(self):
        if "elastic_fit" in self.addons:
            self._check_loaded()
            check(self.ops.addon_disable(module="elastic_fit") == {"FINISHED"}, "Disabled the add-on")
            check("elastic_fit" not in self.addons, "elastic_fit removed from addons after disable")
            check(not hasattr(self.bpy.context.scene, "efit_props"), "efit_props unregistered from scene")

    def remove(self):
        self._disable()
        # Blender's addon_remove can delete files and then fail without a redraw area.
        self._check_identity()
        shutil.rmtree(self.directory)
        check(not os.path.lexists(self.directory), "Removed the add-on directory")
