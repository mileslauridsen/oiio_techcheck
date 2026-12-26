"""Headless image and sequence QC using the oiiotool executable."""

import datetime
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

log = logging.getLogger(__name__)
FILETYPES = ['.exr', '.tif', '.hdr', '.jpg', '.png']
STAT_LABELS = {
    'Stats Min:': 'min',
    'Stats Max:': 'max',
    'Stats Avg:': 'avg',
    'Stats StdDev:': 'stddev',
    'Stats NanCount:': 'nan',
    'Stats InfCount:': 'inf',
}
NUMBER = re.compile(r'[-+]?(?:\d*\.?\d+(?:[eE][-+]?\d+)?|inf(?:inity)?|nan)', re.I)


def configure_logging(logdir=None):
    """Configure file logging explicitly; importing this module does no I/O."""
    logdir = Path(logdir) if logdir is not None else Path.home() / 'oiio_techcheck'
    logdir.mkdir(parents=True, exist_ok=True)
    logfile = logdir / f'oiio_techcheck_{datetime.date.today():%Y%m%d}.log'
    log.setLevel(logging.INFO)
    if not any(isinstance(h, logging.FileHandler) and
               h.baseFilename == str(logfile.resolve()) for h in log.handlers):
        handler = logging.FileHandler(logfile, encoding='utf-8')
        handler.setFormatter(logging.Formatter(
            '%(asctime)s;%(levelname)s;%(message)s', '%Y-%m-%d %H:%M:%S'))
        log.addHandler(handler)
    return logfile


def resolve_oiiotool(executable=None):
    """Find oiiotool on PATH or validate an explicit executable override."""
    path = shutil.which(os.fspath(executable) if executable is not None else 'oiiotool')
    if path is None:
        raise FileNotFoundError(
            'oiiotool not found. Install OpenImageIO and add oiiotool to PATH, '
            'or supply --oiiotool /path/to/oiiotool.')
    return path


def parse_oiio_stats(stdout):
    """Parse one image's hash/stats by label; unavailable values become None."""
    result = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if line.startswith('SHA-1:'):
            key = 'hash'
            value = line.split(':', 1)[1].strip()
            if not re.fullmatch(r'[0-9a-fA-F]{40}', value):
                raise ValueError(f'Invalid SHA-1: {value!r}')
        else:
            match = next(((label, key) for label, key in STAT_LABELS.items()
                          if line.startswith(label)), None)
            if match is None:
                continue
            label, key = match
            # OIIO appends format/scaling metadata such as (float) or (of 255).
            tokens = line[len(label):].split('(', 1)[0].split()
            if not tokens or any(not NUMBER.fullmatch(token) for token in tokens):
                raise ValueError(f'Invalid {label} values: {tokens!r}')
            if key in ('nan', 'inf'):
                if any(not re.fullmatch(r'\+?\d+', token) for token in tokens):
                    raise ValueError(f'Invalid {label} count: {tokens!r}')
                value = [int(token) for token in tokens]
            else:
                value = [float(token) for token in tokens]
                value = [v if math.isfinite(v) else None for v in value]
        if key in result:
            raise ValueError(f'Duplicate {key} label; multiple image/subimage stats are unsupported')
        result[key] = value
    missing = {'hash', *STAT_LABELS.values()} - result.keys()
    if missing:
        raise ValueError(f'Missing oiiotool fields: {", ".join(sorted(missing))}')
    if len({len(result[key]) for key in STAT_LABELS.values()}) != 1:
        raise ValueError('Inconsistent channel counts in oiiotool output')
    return result


def get_oiio_stats(filepath, oiiotool=None):
    """Run oiiotool and return numeric channel statistics and SHA-1."""
    executable = resolve_oiiotool(oiiotool)
    proc = subprocess.run([executable, '--hash', '--stats', os.fspath(filepath)],
                          capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f'oiiotool failed for {filepath} (exit {proc.returncode}): '
                           f'{proc.stderr.strip() or proc.stdout.strip()}')
    if proc.stderr.strip():
        log.warning('%s: %s', filepath, proc.stderr.strip())
    try:
        return parse_oiio_stats(proc.stdout)
    except ValueError as exc:
        raise ValueError(f'{filepath}: {exc}') from exc


def seq_stats_checker(dirpath, oiiotool=None):
    """Return stats keyed by full sequence patterns, including the extension."""
    import pyseq

    directory = Path(dirpath)
    if not directory.is_dir():
        raise NotADirectoryError(f'Path is not a directory: {dirpath}')
    directory = directory.resolve()
    executable = resolve_oiiotool(oiiotool)
    seqdict = {'path': str(directory)}
    log.info('Checking dirpath: %s', directory)
    for seq in pyseq.get_sequences(str(directory)):
        for item in seq:
            filepath = Path(item.path)
            if filepath.suffix.lower() not in FILETYPES or not filepath.is_file():
                continue
            # Prefer the last, explicitly separated frame token. pyseq can
            # otherwise group two version numbers when only one frame exists.
            match = re.fullmatch(r'(.*[._])(-?\d+)(\.[^.]+)', filepath.name)
            if match:
                head, digits, tail = match.groups()
                width = len(digits)
                pattern = f'{head}%0{width}d{tail}'
                frame = digits
            elif item.frame is not None and item.tail == filepath.suffix and not item.head.lower().endswith('v'):
                pattern = f'{item.head}%0{item.pad}d{item.tail}' if item.pad else f'{item.head}%d{item.tail}'
                frame = str(item.frame).zfill(item.pad or 0)
            else:
                pattern = filepath.name
                frame = '0'
            entry = seqdict.setdefault(pattern, {
                'path': str(directory / pattern), 'frames': {}})
            if frame in entry['frames']:
                raise ValueError(f'Duplicate frame {frame} in {pattern}')
            entry['frames'][frame] = {'stats': get_oiio_stats(filepath, executable)}
    return seqdict


def _ordered_frames(seqdetect):
    return sorted(seqdetect['frames'], key=int)


def find_min_max(seqdetect):
    """Compute finite overall extrema per channel, preserving all channels."""
    frames = [seqdetect['frames'][f]['stats'] for f in _ordered_frames(seqdetect)]
    for stat, target, reducer in [('min', 'minimum', min), ('max', 'maximum', max)]:
        count = max((len(frame[stat]) for frame in frames), default=0)
        result = []
        for index in range(count):
            values = [float(frame[stat][index]) for frame in frames
                      if index < len(frame[stat]) and frame[stat][index] is not None
                      and math.isfinite(float(frame[stat][index]))]
            result.append(reducer(values) if values else None)
        seqdetect[target] = result
    return seqdetect


def find_nan_frames(seqdetect):
    seqdetect['nans'] = [
        frame for frame in _ordered_frames(seqdetect)
        if any(int(count) > 0 for count in seqdetect['frames'][frame]['stats']['nan'])]
    seqdetect['has_nans'] = bool(seqdetect['nans'])
    return seqdetect


def find_inf_frames(seqdetect):
    seqdetect['infs'] = [
        frame for frame in _ordered_frames(seqdetect)
        if any(int(count) > 0 for count in seqdetect['frames'][frame]['stats']['inf'])]
    seqdetect['has_infs'] = bool(seqdetect['infs'])
    return seqdetect


def save_techchecks(seqdict, outpath):
    """Write strict JSON reports and return a mapping of sequence keys to paths."""
    os.makedirs(outpath, exist_ok=True)
    saved = {}
    for key, sequence in seqdict.items():
        if key == 'path' or not sequence['frames']:
            continue
        filename = f'{os.path.basename(key)}_techcheck.json'
        filepath = os.path.join(outpath, filename)
        with open(filepath, 'w', encoding='utf-8') as outfile:
            json.dump(sequence, outfile, indent=4, allow_nan=False)
            outfile.write('\n')
        log.info('Saved stats file: %s', filepath)
        saved[key] = filepath
    return saved
