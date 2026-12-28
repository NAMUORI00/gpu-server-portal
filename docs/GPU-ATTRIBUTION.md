# Per-account GPU observations

With each of its samples the existing collector adds read-only nvidia-smi process queries and one pmon sample. It does not execute anything inside a container, generate a GPU workload, change GPU settings, or collect process arguments/environment variables.

Attribution requires a stable host PID/start time, Docker cgroup identity, UID namespace mapping and exactly one matching configured account. Container identity and UID are both required; the owner of a dedicated container is not assumed to own every process inside it. Processes that appear/disappear during sampling or whose identity cannot be verified stay unassigned.

GPU memory is the sum of the driver's per-process memory observations for verified processes on each GPU. SM activity is the **maximum** measured process activity for that account/GPU, not the account's exclusive fraction of the device. Concurrent percentages are not summed. A missing metric is not converted to zero. A successful observation with no processes is shown as idle; a failed observation is unavailable.

MPS server detection conservatively excludes all process observations on that GPU from individual totals for that sample. MPS accounting can represent shared resources, so those rows remain **Shared / unattributed** and are not summed together. Root, unknown or ambiguous UIDs and unverified PIDs also remain unassigned. MIG memory observations may be shown if available, but per-process SM activity is unavailable. These distinctions describe observation confidence, not access control or enforcement.

The operations page shows per-account values and a global unassigned list, including processes outside registered laboratories. The account page filters unassigned rows to the lab's GPU allocation. Shared-container CPU and disk I/O per-user statistics remain unavailable; GPU attribution is a separate path. How memory and network use are told apart is described in [OBSERVABILITY.md](OBSERVABILITY.md).

Existing history requires no schema migration. Old samples without this field display unavailable. Archived views show the snapshot retained for the selected time, not a reconstructed per-account GPU history. Collection failures do not turn historical values into current values.

Deployment must not use the general installer while administrative work is active. Stage and test first, verify no active management job and acquire the management lock before reloading the broker/web services. Preserve the policy and all container IDs, start times, restart counts and configurations. A broker reload invalidates dashboard logins; it must not interrupt a research container. Fresh authentication is required afterwards. Retain an application backup for rollback.
