# Storage health

A Minecraft world is written to constantly, so a full or failing disk is one of the most common ways
a server dies. The health card on the Overview page watches for it.

## What it checks

- **Free space** on the disk holding the world and the one holding backups, with a warning before
  either runs out.
- **Whether backups share a disk with the world.** If that disk dies, both go together. Keep
  backups on another disk, or copy them somewhere else regularly.
- **btrfs metadata space**, when the world or backups are on btrfs (common on Unraid and Synology).

## Why btrfs metadata matters

btrfs keeps file data and metadata (the records of which file is where) in separate areas. If the
metadata area fills up while there is still plenty of free space overall, btrfs cannot record any
more changes and switches the whole filesystem to read-only to protect it. The server then crashes
on its next save, and nothing can be written until it is fixed.

This happens most on pools with lots of small, frequently rewritten files, which describes a
Minecraft world well.

Blockwarden reads the numbers from `/sys/fs/btrfs/<uuid>/allocation`, which needs no special
permissions. To turn it on:

- **Unraid:** the installer sets it up.
- **Docker:** mount `/sys/fs/btrfs:/sys/fs/btrfs:ro` into the `blockwarden` container and set
  `DATA_FSID` (and `BACKUP_FSID`) to the filesystem UUID from `btrfs filesystem show <mount point>`.
- **systemd:** set `DATA_FSID` in `/etc/blockwarden/blockwarden.env`.

`DATA_POOL` and `BACKUP_POOL` are just names to show, like `cache` or `ssd`.

## If a pool has gone read-only

Stop the Minecraft server first, so it does not keep retrying writes. Then, on the host:

1. Check what happened: `dmesg | grep -i btrfs` and `btrfs filesystem usage <mount point>`.
2. If it was metadata space, remount read-write (on Unraid, stopping and starting the array does
   this), then free some room by moving old files off the pool.
3. Rebalance so metadata has room to grow:
   ```sh
   btrfs balance start -dusage=10 <mount point>
   ```
   On a two-device pool whose metadata is a single copy, converting it to two copies also gives it
   room:
   ```sh
   btrfs balance start -mconvert=dup -sconvert=dup <mount point>
   ```
4. Start the server and run a backup from the Automation page.

If `dmesg` shows device or checksum errors instead, the disk itself may be failing. Copy the world
and backups somewhere safe before doing anything else.
