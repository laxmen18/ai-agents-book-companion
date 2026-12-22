def run(cmd: str, cwd: str, timeout: int = 120) -> ShellResult:
    proc = subprocess.Popen(shlex.split(cmd), cwd=cwd,
                            stdin=subprocess.DEVNULL,          # never blocks
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=NONINTERACTIVE_ENV,
                            start_new_session=True)            # own process group
    try:
        out = read_capped(proc.stdout, head=8000, tail=8000, cap=2_000_000)
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)                    # the GROUP
        time.sleep(2)
        os.killpg(proc.pid, signal.SIGKILL)
        return ShellResult.timeout(out, timeout)
    return ShellResult(code, out)
