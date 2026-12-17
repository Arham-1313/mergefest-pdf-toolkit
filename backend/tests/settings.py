"""The demo settings, plus a made-up app that registers its own models' PDFs."""

from demo.settings import *  # noqa: F403

INSTALLED_APPS = [*INSTALLED_APPS, "tests.testapp"]  # noqa: F405
