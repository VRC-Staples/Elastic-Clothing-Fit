"""Leave the add-on enabled in the profile selected by tools/deploy.py."""

from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_deployment_profile import Deployment


deployment = Deployment(bpy, allow_user=True)
if deployment.args.user_install:
    deployment.activate()
else:
    deployment.install()
    deployment.save()
print("@@ECF_COMPLETE@@ test_deployment_install.py")
