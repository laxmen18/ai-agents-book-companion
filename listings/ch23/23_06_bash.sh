# in the child, before exec
ulimit -v 2097152      # 2 GB address space
ulimit -t 30           # 30 s CPU
ulimit -n 64           # file descriptors
ulimit -u 64           # processes, against accidental fork storms
exec "$@"
