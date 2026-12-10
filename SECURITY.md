# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting (Security tab → "Report a vulnerability"). We aim to reply within 7 days.

## Threat model

- **Spec input is untrusted.** Ids are validated, run ids are server-generated, and every file access goes through `safe_join`. Path traversal or reading files outside a run's artifact folders is a vulnerability.
- **Generated code is untrusted.** By default it is only compiled (`-c`). Executing generated unit tests requires `FORGEMCU_ALLOW_TEST_EXECUTION=1` and runs them in a throwaway Docker container: no network, read-only filesystem, non-root user, all capabilities dropped, memory/CPU/PID limits, hard timeout. Any way to escape that sandbox, or to execute code outside it, is a vulnerability.
- **Secrets.** Provider API keys come from the environment or from a single request. They must never be written to disk, logged or included in traces.
