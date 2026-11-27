#!/usr/bin/env python3
"""The CPU core kept for the first server, which install.sh keeps the added
servers off (AllowedCPUs= in their systemd units).

The fastest core is found in what the kernel tells about each CPU in sysfs,
on any Ubuntu, physical machine or VPS. The first of these that gives every
CPU a value, and not the same one, decides (a higher value is faster):

  1. cpufreq/amd_pstate_prefcore_ranking: the preferred-core ranking of AMD
     CPUs, on kernels from 6.9;
  2. acpi_cppc/highest_perf: the firmware's performance rating of the core,
     which also marks the favored cores of recent Intel CPUs;
  3. cpufreq/cpuinfo_max_freq: the top frequency of the core, which tells
     the performance and efficiency cores of hybrid Intel CPUs apart.

Without any (as on most virtual machines), the cores count as equal. Among
the fastest, a core other than the first one is taken when there is one:
CPU 0 handles more of the kernel's own work. A core is kept whole, with its
hyperthreads: an added server running on one would share the core with the
first server.

Usage: cpu_layout.py [CPU]
    CPU: a CPU number, to keep its core instead of the fastest one.

Prints "<kept CPUs> <CPUs left for the other servers> <source>", the CPUs in
the list format of systemd and the kernel ("0-2,4"), and the source among
prefcore, highest_perf, max_freq, equal and given. Exits with 3 when no core
can be kept (the machine has a single one), 2 on a wrong CPU number.
"""

import os
import sys

SYSFS = "/sys/devices/system/cpu"

# (source, file under cpu<N>/), the most precise first.
SOURCES = (
    ("prefcore", "cpufreq/amd_pstate_prefcore_ranking"),
    ("highest_perf", "acpi_cppc/highest_perf"),
    ("max_freq", "cpufreq/cpuinfo_max_freq"),
)


class LayoutError(Exception):
    status = 2


class SingleCore(LayoutError):
    status = 3


def parse_list(text):
    """CPU numbers of a kernel CPU list such as "0-3,6"."""
    cpus = []
    for part in text.strip().split(","):
        if not part:
            continue
        first, _, last = part.partition("-")
        cpus.extend(range(int(first), int(last or first) + 1))
    return sorted(set(cpus))


def format_list(cpus):
    """The CPU list of `cpus`, with ranges: [0, 1, 2, 4] gives "0-2,4"."""
    parts = []
    cpus = sorted(set(cpus))
    start = prev = None
    for cpu in cpus + [None]:
        if cpu is not None and prev is not None and cpu == prev + 1:
            prev = cpu
            continue
        if start is not None:
            parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = cpu
    return ",".join(parts)


def _read(root, cpu, name):
    try:
        with open(os.path.join(root, f"cpu{cpu}", name), encoding="ascii") as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return None


def online_cpus(root=SYSFS):
    try:
        with open(os.path.join(root, "online"), encoding="ascii") as f:
            return parse_list(f.read())
    except (OSError, ValueError):
        pass
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return sorted(int(name[3:]) for name in names if name[:3] == "cpu" and name[3:].isdigit())


def core_of(cpu, online, root=SYSFS):
    """The online CPUs of the physical core `cpu` is on: itself and its
    hyperthreads."""
    for name in ("topology/core_cpus_list", "topology/thread_siblings_list"):
        text = _read(root, cpu, name)
        if text:
            try:
                return sorted(set(parse_list(text)) & set(online)) or [cpu]
            except ValueError:
                pass
    return [cpu]


def speeds(cpus, root=SYSFS):
    """(source, {cpu: value}) of the first source rating every CPU, and not
    all the same, or ("equal", {}) without one."""
    for source, name in SOURCES:
        values = {}
        for cpu in cpus:
            text = _read(root, cpu, name)
            if text is None or not text.isdigit():
                break
            values[cpu] = int(text)
        else:
            if len(set(values.values())) > 1:
                return source, values
    return "equal", {}


def layout(root=SYSFS, wanted=None):
    """(kept CPUs, CPUs left, source). Raises LayoutError."""
    online = online_cpus(root)
    if not online:
        raise LayoutError("no CPU found in " + root)
    if wanted is not None:
        if wanted not in online:
            raise LayoutError(f"CPU {wanted} isn't one of this machine's: {format_list(online)}")
        kept, source = core_of(wanted, online, root), "given"
    else:
        source, values = speeds(online, root)
        best = max(values.values(), default=None)
        fastest = [cpu for cpu in online if not values or values[cpu] == best]
        first_core = core_of(online[0], online, root)
        cpu = next((cpu for cpu in fastest if cpu not in first_core), fastest[0])
        kept = core_of(cpu, online, root)
    left = [cpu for cpu in online if cpu not in kept]
    if not left:
        raise SingleCore("this machine has a single CPU core: none can be kept for the first server")
    return kept, left, source


def main(argv):
    wanted = None
    if len(argv) > 1:
        if not argv[1].isdigit():
            print(f"not a CPU number: {argv[1]}", file=sys.stderr)
            return 2
        wanted = int(argv[1])
    try:
        kept, left, source = layout(wanted=wanted)
    except LayoutError as e:
        print(e, file=sys.stderr)
        return e.status
    print(format_list(kept), format_list(left), source)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
