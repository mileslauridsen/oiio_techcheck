import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import oiio_techcheck as tc
from oiio_techcheck import oiio_techcheck_cli as cli
from oiio_techcheck.nuke_bake_stats import bake_stats


# Captured from the repository's oiiotool stdout example, with variations.
SAMPLE = """plate.exr : 2048 x 1556, 3 channel, half openexr
    SHA-1: 4777E8AFB18508B932ADE95DA5C6BD6BAA021C21
    Stats Min: -0.714355 -0.020981 -0.029449 (float)
    Stats Max: 8.734375 13.718750 9.304688 (float)
    Stats Avg: 0.199642 0.200939 0.145871 (float)
    Stats StdDev: 0.389372 0.458225 0.356934 (float)
    Stats NanCount: 0 0 0
    Stats InfCount: 0 0 0
    Stats FiniteCount: 3186688 3186688 3186688
    Constant: No
    Monochrome: No
"""


def sample_channels(n):
    lines = SAMPLE.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith('Stats '):
            label, values = line.split(':', 1)
            tokens = values.split('(', 1)[0].split()
            lines[i] = label + ': ' + ' '.join((tokens * n)[:n]) + ' (of 255)'
    return '\n'.join(lines)


def summarized(frames):
    result = {'path': '/plates/shot.%04d.exr', 'frames': {
        frame: {'stats': stats} for frame, stats in frames.items()}}
    return tc.find_inf_frames(tc.find_nan_frames(tc.find_min_max(result)))


class TestCore(unittest.TestCase):
    def test_signed_scientific_and_reordered(self):
        sample = SAMPLE.replace('-0.020981', '+1.2e-05')
        stats = tc.parse_oiio_stats('\n'.join(reversed(sample.splitlines())))
        self.assertEqual(stats['min'], [-0.714355, 1.2e-5, -0.029449])
        self.assertIsInstance(stats['hash'], str)
        self.assertIsInstance(stats['nan'][0], int)
        self.assertEqual(stats['max'][1], 13.71875)

    def test_channel_counts(self):
        for n in (1, 2, 3, 4, 8):
            with self.subTest(n=n):
                stats = tc.parse_oiio_stats(sample_channels(n))
                report = summarized({'1001': stats})
                self.assertEqual(len(report['minimum']), n)
                self.assertEqual(len(report['maximum']), n)
                self.assertEqual(report['maximum'], stats['max'])

    def test_numeric_extrema_and_flags(self):
        first = tc.parse_oiio_stats(SAMPLE)
        second = tc.parse_oiio_stats(SAMPLE)
        first['max'][0] = 9.0
        second['max'][0] = 13.0
        second['min'][0] = -12.0
        first['nan'] = [10, 0, 2]
        second['inf'] = [0, 20, 3]
        result = summarized({'1005': second, '1004': first})
        self.assertEqual(result['maximum'][0], 13.0)
        self.assertEqual(result['minimum'][0], -12.0)
        self.assertEqual(result['nans'], ['1004'])
        self.assertEqual(result['infs'], ['1005'])
        self.assertIs(result['has_nans'], True)
        self.assertIs(result['has_infs'], True)
        clean = summarized({'1001': tc.parse_oiio_stats(SAMPLE)})
        self.assertIs(clean['has_nans'], False)
        self.assertIs(clean['has_infs'], False)

    def test_nonfinite_to_null(self):
        stats = tc.parse_oiio_stats(SAMPLE.replace('-0.714355', 'nan')
                                   .replace('8.734375', '+inf'))
        result = summarized({'1001': stats})
        self.assertIsNone(result['minimum'][0])
        self.assertIsNone(result['maximum'][0])
        json.dumps(result, allow_nan=False)

    def test_bad_output(self):
        for sample in (SAMPLE.replace('Stats Avg:', 'Unknown:'),
                       SAMPLE.replace('Stats Min: -0.714355', 'Stats Min: junk'),
                       SAMPLE.replace('Stats InfCount: 0 0 0', 'Stats InfCount: 0 0'),
                       SAMPLE + '\n    Stats Min: 0 0 0'):
            with self.assertRaises(ValueError):
                tc.parse_oiio_stats(sample)

    @patch('oiio_techcheck.oiio_techcheck.shutil.which', return_value=None)
    def test_missing_tool(self, which):
        with self.assertRaisesRegex(FileNotFoundError, 'Install OpenImageIO'):
            tc.resolve_oiiotool()

    @patch('oiio_techcheck.oiio_techcheck.shutil.which', return_value='/bin/oiiotool')
    @patch('oiio_techcheck.oiio_techcheck.subprocess.run')
    def test_subprocess_failure(self, run, which):
        run.return_value = subprocess.CompletedProcess([], 2, SAMPLE, 'broken EXR')
        with self.assertRaisesRegex(RuntimeError, 'broken EXR'):
            tc.get_oiio_stats('plate.exr')
        run.assert_called_once_with(['/bin/oiiotool', '--hash', '--stats', 'plate.exr'],
                                    capture_output=True, text=True)

    @patch('oiio_techcheck.oiio_techcheck.resolve_oiiotool', return_value='/bin/oiiotool')
    @patch('oiio_techcheck.oiio_techcheck.get_oiio_stats')
    def test_sequence_collision_and_output(self, get_stats, resolve):
        get_stats.return_value = tc.parse_oiio_stats(SAMPLE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ['shot.v001.1001.exr', 'shot.v001.1002.exr',
                     'shot.v002.1001.exr', 'shot.v003.1001.exr',
                     'shot.v001.1001.png', 'still.png', 'ignored.txt']
            for name in names:
                (root / name).touch()
            reports = tc.seq_stats_checker(root)
            self.assertEqual(set(reports) - {'path'}, {
                'shot.v001.%04d.exr', 'shot.v002.%04d.exr', 'shot.v003.%04d.exr',
                'shot.v001.%04d.png', 'still.png'})
            self.assertEqual(set(reports['shot.v001.%04d.exr']['frames']), {'1001', '1002'})
            for key in reports.keys() - {'path'}:
                reports[key] = summarized({frame: item['stats'] for frame, item in reports[key]['frames'].items()})
            out = root / 'new' / 'reports'
            saved = tc.save_techchecks(reports, out)
            self.assertEqual(len(saved), 5)
            self.assertEqual(len(list(out.glob('*.json'))), 5)
            for path in saved.values():
                self.assertIs(json.loads(Path(path).read_text())['has_nans'], False)
            self.assertEqual(get_stats.call_count, 6)

    def test_import_has_no_filesystem_side_effects(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            subprocess.run([sys.executable, '-c', 'import oiio_techcheck; import oiio_techcheck.oiio_techcheck_cli; import oiio_techcheck.nuke_bake_stats'],
                           env=env, check=True)
            self.assertFalse((Path(home) / 'oiio_techcheck').exists())

    @patch.object(cli, 'configure_logging')
    @patch.object(cli, 'seq_stats_checker')
    def test_cli_summary(self, checker, logging):
        checker.return_value = {'path': '/plates', 'shot.%04d.exr': {
            'path': '/plates/shot.%04d.exr', 'frames': {
                '1001': {'stats': tc.parse_oiio_stats(SAMPLE)}}}}
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(cli.main(['-d', '/plates', '-o', tmp]), 0)
            self.assertIn('has_nans: False', stdout.getvalue())
            self.assertIn('Min (ch 0..2): -0.714355', stdout.getvalue())
            self.assertEqual(len(list(Path(tmp).glob('*.json'))), 1)


class TestNuke(unittest.TestCase):
    def test_bake_mock(self):
        nuke = Mock()
        node = nuke.nodes.NoOp.return_value
        knobs = {}

        def make_knob(name, label):
            knob = Mock()
            knobs[name] = knob
            return knob

        for kind in ('Tab_Knob', 'String_Knob', 'Boolean_Knob', 'Double_Knob'):
            getattr(nuke, kind).side_effect = make_knob
        first = tc.parse_oiio_stats(sample_channels(5))
        second = tc.parse_oiio_stats(sample_channels(5))
        first['min'][0] = None
        first['nan'][0] = 10
        second['max'][4] = 20
        second['inf'][1] = 2
        report = summarized({'1002': second, '1001': first})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shot_techcheck.json'
            path.write_text(json.dumps(report))
            self.assertIs(bake_stats(path, nuke), node)
        knobs['min_ch0'].setValueAt.assert_called_once_with(second['min'][0], 1002)
        knobs['max_ch4'].setValueAt.assert_any_call(20, 1002)
        self.assertEqual([call.args[1] for call in knobs['avg_ch0'].setValueAt.call_args_list],
                         [1001, 1002])
        knobs['avg_ch0'].setAnimated.assert_called_once()
        knobs['seq_max_ch4'].setValue.assert_called_once_with(20)
        knobs['has_nans'].setValue.assert_called_once_with(True)
        knobs['has_infs'].setValue.assert_called_once_with(True)
        knobs['nan_frames'].setValue.assert_called_once_with('1001')
        knobs['inf_frames'].setValue.assert_called_once_with('1002')
        self.assertIn('min_ch0@1001', knobs['skipped_values'].setValue.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
