"""Only an explicit user install can remove an existing add-on and save preferences."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_deployment_profile import Deployment


deployment = Deployment(bpy, allow_user=True, uninstall=True)
deployment.uninstall_existing()
print("@@ECF_COMPLETE@@ test_deployment_uninstall.py")
