def on_rate_limited(retry_after: float | None, bucket: TokenBucket) -> float:
    bucket._refill()
    bucket.available = min(bucket.available, 0.0)   # trust the provider, not us
    return 5.0 if retry_after is None else float(retry_after)   # no jitter
