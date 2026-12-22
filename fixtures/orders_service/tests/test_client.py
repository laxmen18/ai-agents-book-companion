from net.client import retry_policy, DEFAULT_RETRIES


def test_backoff_doubles():
    assert [retry_policy(a) for a in (1, 2, 3)] == [0.25, 0.5, 1.0]


def test_default_retries():
    assert DEFAULT_RETRIES == 4
