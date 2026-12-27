"""Install and remove the candidate in a fresh profile created by tools/deploy.py."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_deployment_profile import Deployment


deployment = Deployment(bpy)
deployment.install()
deployment.remove()
print("@@ECF_COMPLETE@@ test_deployment_phase1.py")
