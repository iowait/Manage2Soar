"""Static files on GCS use content-hashed names, so browsers get new versions.

The GCS static backend serves files with a one-year "immutable" cache, so
{% static %} must point at a hashed name that changes with the content.
"""

import json
from unittest.mock import patch

from django.test import override_settings
from google.auth.credentials import AnonymousCredentials

from manage2soar.storage_backends import StaticRootGCS

MANIFEST = json.dumps(
    {
        "version": "1.1",
        "paths": {"css/site.css": "css/site.3f2a9c1b.css"},
        "hash": "x",
    }
)


def _storage():
    with patch.object(StaticRootGCS, "read_manifest", return_value=MANIFEST):
        # Anonymous credentials and a fixed endpoint: no network access.
        return StaticRootGCS(
            bucket_name="test-bucket",
            project_id="test-project",
            credentials=AnonymousCredentials(),
            custom_endpoint="https://storage.example.test/test-bucket",
        )


@override_settings(DEBUG=False)
def test_static_url_uses_the_hashed_name():
    storage = _storage()
    assert storage.stored_name("css/site.css") == "css/site.3f2a9c1b.css"
    assert storage.url("css/site.css").endswith("/css/site.3f2a9c1b.css")


@override_settings(DEBUG=False)
def test_file_missing_from_manifest_falls_back_to_its_name_without_reading_it():
    storage = _storage()
    with patch.object(StaticRootGCS, "open") as opened:
        assert storage.stored_name("js/new.js") == "js/new.js"
        assert storage.url("js/new.js").endswith("/js/new.js")
    opened.assert_not_called()


def test_storage_is_manifest_backed_and_immutable():
    assert StaticRootGCS.manifest_strict is False
    assert "immutable" in StaticRootGCS.object_parameters["cache_control"]
