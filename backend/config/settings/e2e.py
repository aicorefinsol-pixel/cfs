"""Settings for the browser (Playwright) end-to-end run ONLY - never production.

Development settings with the Redemption module switched ON and its recording window opened, so a
test run on a throw-away database can record an execution today. The defaults of every other
settings module are unchanged (REDEMPTIONS_ENABLED is off by default everywhere else). Use it
with a DATABASE_URL whose database name contains "e2e" (the seed script refuses anything else):

    DJANGO_SETTINGS_MODULE=config.settings.e2e DATABASE_URL=postgres://.../cfs_ops_e2e
"""

from datetime import date

from .dev import *  # noqa: F403

REDEMPTIONS_ENABLED = True
OUTFLOW_RECORDING_START = date(2020, 1, 1)  # the production default is 6 Nov 2026
