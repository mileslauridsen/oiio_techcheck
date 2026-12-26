"""Optional Nuke integration. Importing this module does not require Nuke."""

import json
import math
from pathlib import Path
import re
import subprocess
import tempfile

ANIMATED_STATS = ('min', 'max', 'avg', 'stddev')


def _finite(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _channel_count(document):
    arrays = [document.get('minimum', []), document.get('maximum', [])]
    for frame in document['frames'].values():
        arrays.extend(frame['stats'][name] for name in ANIMATED_STATS)
    return max(map(len, arrays), default=0)


def bake_stats(json_path, nuke_module=None):
    """Create a NoOp with one animated Double_Knob per statistic/channel.

    Scalar knobs support arbitrary channel counts without relying on Nuke's
    fixed-size RGB/RGBA knobs. Unavailable values are left unkeyed.
    """
    if nuke_module is None:
        import nuke as nuke_module
    nuke = nuke_module
    with open(json_path, encoding='utf-8') as handle:
        document = json.load(handle)
    frames = sorted((int(frame), obj['stats']) for frame, obj in document['frames'].items())
    if not frames:
        raise ValueError('Report contains no frames')
    if len({frame for frame, _ in frames}) != len(frames):
        raise ValueError('Report contains duplicate numeric frame numbers')
    count = _channel_count(document)
    if not count:
        raise ValueError('Report contains no channels')
    # Resolve input fields before creating anything in the node graph.
    nans = document.get('nans', [])
    infs = document.get('infs', [])
    name = re.sub(r'[^a-zA-Z0-9_]', '_', Path(json_path).stem)
    node = nuke.nodes.NoOp(name=f'OIIOStats_{name}')
    try:
        node.addKnob(nuke.Tab_Knob('oiio_stats', 'OIIO Stats'))
        for key, label, value in [('report_path', 'Report', str(json_path)),
                                  ('sequence_path', 'Sequence', document.get('path', '')),
                                  ('nan_frames', 'NaN frames', ', '.join(map(str, nans))),
                                  ('inf_frames', 'Inf frames', ', '.join(map(str, infs)))]:
            knob = nuke.String_Knob(key, label)
            node.addKnob(knob)
            knob.setValue(value)
        for key, label, frames_list in [('has_nans', 'Has NaNs', nans),
                                        ('has_infs', 'Has Infs', infs)]:
            knob = nuke.Boolean_Knob(key, label)
            node.addKnob(knob)
            knob.setValue(bool(document.get(key, frames_list)))

        skipped = []
        for stat in ANIMATED_STATS:
            for channel in range(count):
                knob = nuke.Double_Knob(f'{stat}_ch{channel}', f'{stat} ch {channel}')
                node.addKnob(knob)
                values = [(frame, _finite(stats[stat][channel])
                           if channel < len(stats[stat]) else None)
                          for frame, stats in frames]
                if any(value is not None for _, value in values):
                    knob.setAnimated()
                    for frame, value in values:
                        if value is not None:
                            knob.setValueAt(value, frame)
                else:
                    knob.setEnabled(False)
                skipped.extend(f'{stat}_ch{channel}@{frame}'
                               for frame, value in values if value is None)
        for key, source in [('seq_min', 'minimum'), ('seq_max', 'maximum')]:
            for channel in range(count):
                knob = nuke.Double_Knob(f'{key}_ch{channel}', f'{key} ch {channel}')
                node.addKnob(knob)
                values = document.get(source, [])
                value = _finite(values[channel]) if channel < len(values) else None
                if value is not None:
                    knob.setValue(value)
                else:
                    knob.setEnabled(False)
                    skipped.append(f'{key}_ch{channel}')
        knob = nuke.String_Knob('skipped_values', 'Unavailable values')
        node.addKnob(knob)
        knob.setValue(', '.join(skipped))
    except Exception:
        nuke.delete(node)
        raise
    return node


def show_panel():
    """Show a lightweight panel for baking JSON, or running the CLI first."""
    import nuke
    import nukescripts

    class BakePanel(nukescripts.PythonPanel):
        def __init__(self):
            super().__init__('OIIO TechCheck Bake')
            self.report = nuke.File_Knob('report', 'TechCheck JSON')
            self.directory = nuke.File_Knob('directory', 'Sequence directory (optional)')
            self.cli = nuke.String_Knob('cli', 'CLI executable')
            self.cli.setValue('oiio-techcheck')
            self.bake = nuke.PyScript_Knob('bake', 'Bake Stats')
            for knob in (self.report, self.directory, self.cli, self.bake):
                self.addKnob(knob)

        def knobChanged(self, knob):
            if knob is not self.bake:
                return
            try:
                if self.report.value():
                    bake_stats(self.report.value())
                elif self.directory.value():
                    # Save reports beside the source only if explicitly chosen
                    # by the user elsewhere; default to a persistent temp dir.
                    out = tempfile.mkdtemp(prefix='oiio_techcheck_')
                    subprocess.run([self.cli.value(), '-d', self.directory.value(),
                                    '-o', out], check=True)
                    reports = sorted(Path(out).glob('*_techcheck.json'))
                    if not reports:
                        raise ValueError('No reports generated')
                    for report in reports:
                        bake_stats(report)
                else:
                    raise ValueError('Choose a JSON report or sequence directory')
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                nuke.message(str(exc))

    panel = BakePanel()
    panel.show()
    return panel
