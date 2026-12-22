GIT = ProgramRule(
    subcommands={
        "log": Allow(), "diff": Allow(), "status": Allow(), "show": Allow(),
        "add": Allow(), "commit": Allow(), "branch": Allow(),
        "checkout": Allow(deny_flags={"-f", "--force"}),
        "push": Approve(deny_flags={"-f", "--force", "--force-with-lease"},
                        deny_refs={"main", "master", "release/*"}),
        "reset": Approve(deny_flags={"--hard"}),
        "clean": Approve(),
    },
    default=Deny("unknown git subcommand"))
