"""Console entry point for oiio_techcheck."""

import argparse
from pathlib import Path
import sys

from . import (configure_logging, find_inf_frames, find_min_max,
               find_nan_frames, save_techchecks, seq_stats_checker)


def _format_values(values):
    return ', '.join('n/a' if value is None else f'{value:.6g}' for value in values)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Check EXR, TIF, HDR, JPG and PNG files with oiiotool. '
                    'Save a JSON report per sequence with extrema and NaN/Inf flags.')
    parser.add_argument('-d', '--dirpath', required=True, help='Input directory')
    parser.add_argument('-o', '--outpath', required=True, help='Report output directory')
    parser.add_argument('--oiiotool', help='Override path to the oiiotool executable')
    args = parser.parse_args(argv)
    try:
        configure_logging()
        sequences = seq_stats_checker(args.dirpath, args.oiiotool)
        for key, sequence in sequences.items():
            if key != 'path':
                find_min_max(sequence)
                find_nan_frames(sequence)
                find_inf_frames(sequence)
        saved = save_techchecks(sequences, args.outpath)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1
    if not saved:
        print('No supported images found.')
    for key, path in saved.items():
        seq = sequences[key]
        frames = sorted(seq['frames'], key=int)
        print(f"Sequence: {Path(seq['path']).name} ({frames[0]}-{frames[-1]})")
        for title, stat in [('Min', 'minimum'), ('Max', 'maximum')]:
            values = seq[stat]
            print(f'  {title} (ch 0..{len(values)-1}): {_format_values(values)}')
        for flag, frames_key in [('has_nans', 'nans'), ('has_infs', 'infs')]:
            suffix = f" (frames: {', '.join(seq[frames_key])})" if seq[frames_key] else ''
            print(f'  {flag}: {seq[flag]}{suffix}')
        print(f'Saved: {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
