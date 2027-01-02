"""Offline gate regressions. Real ELF sections and relocations; deterministic tool output."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

GATE = Path(__file__).resolve().parents[2] / 'tools/check_kernel_module.py'
EXPORTS = ('protocol_version', 'gpu_capabilities', 'event_selftest', 'gpu_prepare_owned',
           'gpu_set_probe_identity', 'gpu_registry_publish', 'gpu_registry_retire',
           'sysmem_prepare', 'sysmem_close')


class KernelGate(unittest.TestCase):
    def gate(self, first='endbr64', extra='', reloc='', call=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        gate = root / 'tools' / GATE.name
        gate.parent.mkdir()
        shutil.copyfile(GATE, gate)
        obj = root / 'kernel-open/nvidia/nv-rust.o_binary'
        obj.parent.mkdir(parents=True)
        (root / 'kernel-open/nvidia_rs.ko').touch()
        source = '.text\n.globl entry\n.type entry,@function\nentry:\n' + first + '\n'
        source += ''.join(f'.globl nv_rs_{s}\nnv_rs_{s}:\n' for s in EXPORTS)
        source += extra + '\n' + (f'call {call}\n' if call else '') + 'ret\n.data\n.quad entry\n'
        compiler = ['clang', '-target', 'x86_64-linux-gnu'] if shutil.which('clang') else ['cc']
        subprocess.run(compiler + ['-c', '-x', 'assembler', '-', '-o', obj],
                       input=source, text=True, check=True)
        asm = f'Disassembly of section .text:\n0000 <entry>:\n   0:\t{first}\n   4:\t{extra or "ret"}\n'

        def tool(argv, **kwargs):
            if argv[0] == 'readelf':
                return 'Machine: Advanced Micro Devices X86-64\n' if argv[1] == '-h' else reloc
            if argv[0] == 'objdump':
                return asm
            if argv[0] == 'nm':
                return ''
            if argv[0] == 'modinfo':
                return 'nvidia_rs' if argv[2] == 'name' else ''
            self.fail(argv)

        self.assertFalse((root / 'reports').exists())
        with patch.object(sys, 'argv', [str(gate)]), patch.dict(os.environ, NV_RS_KERNEL_IBT='1', KERNEL_OUTPUT=tmp.name), \
                patch('os.sched_getaffinity', return_value={0}, create=True), \
                patch('subprocess.check_output', tool), patch('shutil.which', side_effect=lambda name, **kw: name), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as result:
            runpy.run_path(str(gate), run_name='__main__')
        report = json.loads((root / 'reports/kernel-module-codegen-validation.json').read_text())
        self.assertTrue(report['ibt_gate_enforced'])
        self.assertEqual(report['data_relocations_to_code'], 1)
        self.assertEqual(result.exception.code, int(not report['passed']))
        self.assertEqual(len(report['checks']), 19)
        return {key for key, ok in report['checks'].items() if not ok}

    def test_stack_boundary_and_clean_checkout(self):
        self.assertEqual(self.gate(extra='sub $0x400,%rsp'), set())
        self.assertEqual(self.gate(extra='sub $0x408,%rsp'), {'bounded_fixed_function_stack'})

    def test_missing_ibt(self):
        self.assertEqual(self.gate(first='nop'), {'endbr64_at_data_relocation_targets'})

    def test_forbidden_calls(self):
        for call in ('memcpy', 'memset', 'memmove'):
            with self.subTest(call=call):
                self.assertEqual(self.gate(call=call), {'no_Rust_object_calls_to_memcpy_memset_memmove'})

    def test_got_and_vector_registers(self):
        self.assertEqual(self.gate(reloc='0 1 R_X86_64_GOTPCREL', extra='pxor %xmm0,%xmm0'),
                         {'no_unsupported_GOT_relocations', 'no_SIMD_x87_registers'})


if __name__ == '__main__':
    unittest.main()
