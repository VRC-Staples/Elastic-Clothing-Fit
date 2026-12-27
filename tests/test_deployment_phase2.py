"""Verify a clean reinstall after restarting Blender in the same disposable profile."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_deployment_profile import Deployment


deployment = Deployment(bpy)
deployment.install()
deployment.remove()
print("@@ECF_COMPLETE@@ test_deployment_phase2.py")
