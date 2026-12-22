def run_sandboxed(tool, args: dict, *, timeout: float, env: dict) -> str:
    proc = subprocess.Popen(
        ["/usr/local/bin/limited", sys.executable, "-m", "toolrunner", tool.name],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env,                       # constructed, never inherited
        start_new_session=True,        # its own group, so kill reaches children
        cwd=tool.workdir or "/tmp/empty")
    try:
        out, err = proc.communicate(json.dumps(args).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)   # the group, not the process
        proc.communicate()
        raise Timeout(tool.name)
    if proc.returncode != 0:
        raise ToolProcessError(err.decode()[-2000:])
    return out.decode()
