"""The core kept for the first server (tools/cpu_layout.py), on fake sysfs
trees of the machines it meets."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import cpu_layout  # noqa: E402
from support import temp_dir  # noqa: E402


class Machine:
    """A sysfs CPU tree: `cores` lists the CPUs of each physical core."""

    def __init__(self, test, cores, online=None):
        self.root = temp_dir(test)
        cpus = sorted(cpu for core in cores for cpu in core)
        self.write("online", online or cpu_layout.format_list(cpus))
        for core in cores:
            for cpu in core:
                self.write(f"cpu{cpu}/topology/thread_siblings_list", cpu_layout.format_list(core))

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(f"{text}\n")

    def rate(self, name, values):
        for cpu, value in values.items():
            self.write(f"cpu{cpu}/{name}", value)

    def layout(self, wanted=None):
        kept, left, source = cpu_layout.layout(self.root, wanted)
        return cpu_layout.format_list(kept), cpu_layout.format_list(left), source


class CpuListTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(cpu_layout.parse_list("0-3,6,8-9\n"), [0, 1, 2, 3, 6, 8, 9])
        self.assertEqual(cpu_layout.parse_list("5"), [5])

    def test_format(self):
        self.assertEqual(cpu_layout.format_list([4, 0, 1, 2, 7]), "0-2,4,7")
        self.assertEqual(cpu_layout.format_list([3]), "3")


class LayoutTest(unittest.TestCase):
    def test_equal_cores_of_a_vps_keep_another_than_cpu_0(self):
        self.assertEqual(Machine(self, [[0], [1], [2], [3]]).layout(), ("1", "0,2-3", "equal"))

    def test_a_core_is_kept_with_its_hyperthreads(self):
        machine = Machine(self, [[0, 4], [1, 5], [2, 6], [3, 7]])
        self.assertEqual(machine.layout(), ("1,5", "0,2-4,6-7", "equal"))

    def test_the_firmware_rating_picks_the_fastest_core(self):
        machine = Machine(self, [[0, 8], [1, 9], [2, 10], [3, 11]] + [[c, c + 8] for c in range(4, 8)])
        machine.rate("acpi_cppc/highest_perf", {**{c: 166 for c in range(16)}, 3: 196, 11: 196})
        self.assertEqual(machine.layout(), ("3,11", "0-2,4-10,12-15", "highest_perf"))

    def test_cpu_0_when_it_alone_is_the_fastest(self):
        machine = Machine(self, [[0], [1], [2]])
        machine.rate("acpi_cppc/highest_perf", {0: 200, 1: 180, 2: 180})
        self.assertEqual(machine.layout(), ("0", "1-2", "highest_perf"))

    def test_among_the_fastest_another_than_cpu_0(self):
        machine = Machine(self, [[0], [1], [2]])
        machine.rate("acpi_cppc/highest_perf", {0: 200, 1: 180, 2: 200})
        self.assertEqual(machine.layout(), ("2", "0-1", "highest_perf"))

    def test_performance_cores_of_a_hybrid_cpu(self):
        # P-cores 0-7 with hyperthreads, E-cores 8-11.
        machine = Machine(self, [[0, 1], [2, 3], [4, 5], [6, 7], [8], [9], [10], [11]])
        machine.rate("cpufreq/cpuinfo_max_freq", {**{c: 5400000 for c in range(8)},
                                                  **{c: 4200000 for c in range(8, 12)}})
        self.assertEqual(machine.layout(), ("2-3", "0-1,4-11", "max_freq"))

    def test_the_amd_ranking_comes_first(self):
        machine = Machine(self, [[0], [1], [2], [3]])
        machine.rate("acpi_cppc/highest_perf", {0: 166, 1: 166, 2: 166, 3: 196})
        machine.rate("cpufreq/amd_pstate_prefcore_ranking", {0: 231, 1: 236, 2: 226, 3: 221})
        self.assertEqual(machine.layout()[0], "1")

    def test_a_rating_missing_for_a_cpu_or_all_equal_is_skipped(self):
        machine = Machine(self, [[0], [1], [2]])
        machine.rate("acpi_cppc/highest_perf", {0: 166, 1: 200})
        machine.rate("cpufreq/amd_pstate_prefcore_ranking", {0: 1, 1: 1, 2: 1})
        machine.rate("cpufreq/cpuinfo_max_freq", {0: 3000000, 1: 3000000, 2: 3500000})
        self.assertEqual(machine.layout(), ("2", "0-1", "max_freq"))

    def test_offline_cpus_are_left_out(self):
        machine = Machine(self, [[0], [1], [2], [3]], online="0,2-3")
        self.assertEqual(machine.layout(), ("2", "0,3", "equal"))

    def test_a_given_cpu(self):
        machine = Machine(self, [[0, 2], [1, 3]])
        self.assertEqual(machine.layout(wanted=3), ("1,3", "0,2", "given"))
        with self.assertRaises(cpu_layout.LayoutError) as error:
            machine.layout(wanted=9)
        self.assertEqual(error.exception.status, 2)

    def test_a_single_core(self):
        for cores in ([[0]], [[0, 1]]):
            with self.subTest(cores=cores), self.assertRaises(cpu_layout.SingleCore) as error:
                Machine(self, cores).layout()
            self.assertEqual(error.exception.status, 3)


if __name__ == "__main__":
    unittest.main()
