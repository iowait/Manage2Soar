"""Project-wide pytest fixtures."""

import pytest


@pytest.fixture(autouse=True)
def _start_each_test_with_an_empty_cache():
    """Empty Django's cache before every test.

    The cache (the default in-memory backend in tests) outlives each test's
    database rollback, so values cached by one test, such as the deferred
    SiteConfiguration or role badges, would otherwise leak into whichever
    test runs next in the same worker and make results depend on test order.
    """
    from django.core.cache import caches

    for cache in caches.all():
        cache.clear()
    yield
