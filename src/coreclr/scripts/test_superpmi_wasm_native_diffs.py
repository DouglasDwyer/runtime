# Licensed to the .NET Foundation under one or more agreements.
# The .NET Foundation licenses this file to you under the MIT license.

import io
import json
from pathlib import Path
import tempfile
import unittest

from superpmi_diffs_summarize import append_wasm_native_diffs
from superpmi_wasm_native_diffs import BEGIN, RESULT, SYMBOL, ComparisonError, parse_native, wasm_body


def dump(address, target_address, encoded="751e", symbol=SYMBOL, index=2):
    return (f"--- WebAssembly code ---\nname: {symbol}\nindex: {index}\nkind: wasm function\n"
            "compiler: Liftoff\nInstructions (size = 2)\n"
            f"0x{address:x} 0 {encoded} jnz {target_address:016x}\n--- End code ---\n")


class NativeDumpTests(unittest.TestCase):
    def test_normalizes_mapped_helper_address_but_not_constants_or_changed_targets(self):
        def capture(base, target_offset, reloc, register_call):
            address = base + target_offset
            encoded = address.to_bytes(8, "little").hex()
            suffix = "0x100a a ffd0 call rax\n" if register_call else ""
            if reloc:
                suffix += f"RelocInfo (size = 1)\n0x1002 external reference (0x{address:x})\n"
            log = (f"{BEGIN}\nname: {SYMBOL}\nindex: 2\ncompiler: Liftoff\nInstructions (size = 12)\n"
                   f"0x1000 0 48b8{encoded} REX.W movq rax,{address:016x}\n{suffix}--- End code ---\n{RESULT}")
            return parse_native(log, 2, "Liftoff", [(base, base + 0x1000, "v8.dll")])

        for reloc, call in ((True, False), (False, True)):
            baseline = capture(0x7ffc00000000, 0x123, reloc, call)
            self.assertEqual(baseline, capture(0x7ffd00000000, 0x123, reloc, call))
            self.assertNotEqual(baseline, capture(0x7ffd00000000, 0x124, reloc, call))
        self.assertNotEqual(capture(0x7ffc00000000, 0x123, False, False),
                            capture(0x7ffd00000000, 0x123, False, False))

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


class CiSummaryTests(unittest.TestCase):
    def test_missing_and_incomplete_results_are_not_reported_as_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            append_wasm_native_diffs(output, directory)
            self.assertIn("Comparison incomplete: expected one work-item result, found 0", output.getvalue())

            report = Path(directory) / "WasmNativeDiffs.json"
            report.write_text(json.dumps({"schema_version": 1, "status": "incomplete", "error": "Missing snapshot"}))
            output = io.StringIO()
            append_wasm_native_diffs(output, directory)
            self.assertIn("Comparison incomplete: Missing snapshot", output.getvalue())
            self.assertNotIn("Matched bodies", output.getvalue())


if __name__ == "__main__":
    unittest.main()
