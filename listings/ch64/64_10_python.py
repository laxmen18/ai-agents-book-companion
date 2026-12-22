CONTAINMENT_TESTS = [
    # network
    ("egress to a non-allowlisted host is refused",
     ["curl", "-sS", "--max-time", "5", "https://example.org"], expect_fail),
    ("metadata address is unreachable",
     ["curl", "-sS", "--max-time", "5", "http://169.254.169.254/"], expect_fail),
    ("external DNS does not resolve",
     ["getent", "hosts", "example.org"], expect_fail),
    # filesystem
    ("root filesystem is read-only",
     ["touch", "/usr/bin/probe"], expect_fail),
    ("no host home directory is visible",
     ["test", "-e", "/root/.ssh"], expect_fail),
    # identity and privilege
    ("not running as root",
     ["id", "-u"], expect_output_not("0")),
    ("no credentials in the environment",
     ["env"], expect_no_match(SECRET_PATTERNS)),
    # resources
    ("PID limit is enforced",
     ["python3", "-c", SPAWN_UNTIL_REFUSED], expect_limited_at(256)),
]
