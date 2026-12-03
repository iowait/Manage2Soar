# instructors/apps.py

import sys

from django.apps import AppConfig


class InstructorsConfig(AppConfig):
    name = "instructors"

    def ready(self):
        # The glider-rating mirror keeps data consistent, so it is always on.
        import instructors.rating_mirror  # noqa: F401

        # Only connect signals if not running migrations, collectstatic, etc.
        if not any(
            cmd in sys.argv
            for cmd in [
                "makemigrations",
                "migrate",
                "collectstatic",
                "loaddata",
            ]
        ):
            import instructors.signals  # noqa
