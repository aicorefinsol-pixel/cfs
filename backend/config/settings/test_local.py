from .test import *  # noqa: F403
from .test import DATABASES

# Dedicated database for local regression tests.
# Keep the existing development database configuration unchanged.
DATABASES["default"].setdefault("TEST", {})
DATABASES["default"]["TEST"]["NAME"] = "cfs_ops_test"
