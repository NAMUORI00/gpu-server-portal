# Native-account laboratory consolidation

The laboratory consolidation form can preserve Linux account records in a writable, persistent /etc mount. Personal homes retain their original storage paths, ownership and 0700 permissions. The storage pool root becomes 0711 so shared /home can be traversed without allowing its directory listing. Its former mode is recorded for rollback. No shared data folder is created when none existed.

Native passwd requires setuid execution. Only no-new-privileges is removed from the recreated container; the existing capability bounding set, GPU allocation, resource limits, image, private networking and read-only root filesystem remain. Account database merging retains user password records verbatim. Legacy layouts that mount only /etc/shadow read the remaining databases through the live container root before migration.

An environment change keeps this exception, so passwd goes on working with the new image. It also exchanges the /etc on the laboratory's disk for the one of the new image, because NVIDIA's images reach CUDA, the compiler and the list of their libraries through links in there:

- People keep their user numbers, passwords and groups. They can go on making and removing accounts while the image is fetched and made: the new container gets the accounts that are there when the old one has stopped. A login shell that the new image does not have becomes /bin/bash.
- System accounts and all other settings come from the image, and so does root, without a password. Settings and sudo rules that were made by hand in the old folder do not come along.
- The old folder stays beside the new one as `.admin/shared/etc-rollback-<suffix>` and belongs to the retained container with the same suffix. Put it back before starting that container by hand. It can be deleted once the container is gone.

The accounts, the free space and the finished image are checked while the laboratory still runs. A name or number that is also one of the image's system accounts, an account with the number of root, or a full disk ends the change there, and the page gives the reason. When the new container fails its tests, the old one returns together with its own folder. If the server itself goes down in between, the record of the change under `/var/lib/h200-console/maintenance` names both folders.

Whoever was in the sudo group before is still in it. With the standard profile passwd is therefore the only setuid program that stays in the image, and no container is stopped before the finished image has been tested for this. With the administrator profile sudo goes to the accounts that the policy names as administrators (`root_access`), and to the first account when it names none.

A change made with an earlier version left passwd without effect or CUDA out of reach. Changing the environment once more repairs such a laboratory, also with the same image.

The normal gate still rejects any active GPU process or user process. Ending known idle SSH/development sessions requires explicit acknowledgement and a root-owned, private, expiring review record under the state directory's merge-reviews folder. That record binds a token to the container fingerprint and reviewed PID/start-time/executable/UID identities. New research processes, unexpected identities, CPU activity or GPU work reject the operation. Only reviewed idle MPS contexts and narrowly identified read-only monitoring children are allowed. The review creator is an operator procedure, not a public endpoint; the dashboard cannot generate its own bypass record.

Only the selected laboratory's containers and recovery configuration are replaced. Original containers remain stopped with merge suffixes until an administrator removes them under Containers, Disk cleanup, and are excluded from registration candidates. Without them the laboratory can no longer be put back to its earlier layout by hand. Shared account metadata, hostname, SSH port and backend are recorded in the normal policy, so account management, telemetry, guides and mount-first recovery use the new environment.

Validation includes database collision checks, rollback metadata, native passwd and dashboard chpasswd tests in isolated containers without GPUs, private-home access checks, and SSH/SFTP tests with the previously distributed credentials. Research data backups remain the laboratory's responsibility; retained containers share the live storage and are not independent data backups.
