# Licensed to the .NET Foundation under one or more agreements.
# The .NET Foundation licenses this file to you under the MIT license.

import unittest

from superpmi_wasm_native_diffs import BEGIN, RESULT, SYMBOL, ComparisonError, parse_native, wasm_body


def dump(address, target_address, encoded="751e", symbol=SYMBOL, index=2):
    return (f"--- WebAssembly code ---\nname: {symbol}\nindex: {index}\nkind: wasm function\n"
            "compiler: Liftoff\nInstructions (size = 2)\n"
            f"0x{address:x} 0 {encoded} jnz {target_address:016x}\n--- End code ---\n")


class NativeDumpTests(unittest.TestCase):
    def test_normalizes_address_but_not_same_size_code_changes(self):
        baseline = parse_native(BEGIN + "\n" + dump(0x1000, 0x1020) + RESULT, 2, "Liftoff")
        relocated = parse_native(BEGIN + "\n" + dump(0x5000, 0x5020) + RESULT, 2, "Liftoff")
        changed = parse_native(BEGIN + "\n" + dump(0x5000, 0x5021, "751f") + RESULT, 2, "Liftoff")
        self.assertEqual(baseline, relocated)
        self.assertEqual(baseline[0], changed[0])
        self.assertNotEqual(baseline[1], changed[1])

    def test_ignores_same_index_with_a_different_name(self):
        target = dump(0x1000, 0x1020)
        unrelated = dump(0x2000, 0x2020, symbol="OtherModule")
        self.assertEqual(parse_native(BEGIN + "\n" + unrelated + target + RESULT, 2, "Liftoff")[0], 2)

    def test_rejects_missing_ambiguous_or_misattributed_dump(self):
        target = dump(0x1000, 0x1020)
        for capture, index, tier in [
            ("", 2, "Liftoff"),
            (target * 2, 2, "Liftoff"),
            (target, 1, "Liftoff"),
            (target, 2, "TurboFan"),
            (target.split("--- End code ---")[0], 2, "Liftoff"),
        ]:
            with self.subTest(index=index, tier=tier, capture=capture):
                with self.assertRaises(ComparisonError):
                    parse_native(BEGIN + "\n" + capture + RESULT, index, tier)

    def test_reads_encoded_body_and_rejects_truncation(self):
        data = b"\0asm\x01\0\0\0\x0a\x08\x02\x02\x00\x0b\x03\x00\x01\x0b"
        self.assertEqual(wasm_body(data, 1), b"\x00\x01\x0b")
        with self.assertRaises(ComparisonError):
            wasm_body(data[:-1], 1)


if __name__ == "__main__":
    unittest.main()
