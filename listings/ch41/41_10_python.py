finally:
    cleanup = CancelScope(CancelToken(), time.monotonic() + 5.0)   # NOT the cancelled scope
    await cleanup.run(release(lease))
