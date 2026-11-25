# ADR 4: A guard around terraform runs

Status: accepted.

Context: `terraform validate` and `terraform test` start provider processes. A run that is killed part way can leave those processes behind. This was seen once on a development machine and is not reproduced by a script.

Options:

- Run terraform directly and look for leftover processes by hand afterwards.
- Run terraform through a small guard script that owns its process group and stops the group when the guard is gone (chosen).
- Wrap each run in the `timeout` command. It stops a slow run, but a run killed from outside is not covered.

Decision: `scripts/tf_guard.py` starts terraform in its own process group, passes SIGINT, SIGTERM and SIGHUP on and returns the exit code. A watcher process stops the group when the guard disappears: SIGTERM first, SIGKILL after 5 seconds. `make tf-init`, `make tf-validate` and `make tf-test` use the guard; `make tf-fmt` calls terraform directly.

Consequence: POSIX only. The guard has no timeout of its own. A child that leaves the process group is not stopped. `tests/test_tf_guard.py` checks the cases with a stand-in script, including the child that leaves the group, and `make tf-guard-check` kills the guard during a real `terraform test` and checks that no process of the group is left.
