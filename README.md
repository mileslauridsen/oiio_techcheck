# oiio_techcheck

A tool to check the image stats of an image or sequence of images.

It's intended as a python wrapper to the shell examples listed below.

## Install

Requires Python 3.8+ and an OpenImageIO installation providing the
`oiiotool` executable. The Python package depends on pyseq; the core does
not require Nuke or the OpenImageIO Python bindings.

```shell
python -m pip install .
oiio-techcheck --help
```

## Usage

```shell
oiio-techcheck -d /path/to/plates -o /path/to/reports
# Equivalent module invocation:
python -m oiio_techcheck.oiio_techcheck_cli -d /path/to/plates -o /path/to/reports
# Optional executable override:
oiio-techcheck -d /path/to/plates -o /path/to/reports --oiiotool /path/to/oiiotool
```

The CLI checks EXR, TIF, HDR, JPG and PNG images in the input directory
(non-recursively). It creates the output directory if needed and prints
per-channel sequence minima/maxima and NaN/Inf flags, including affected
frames. Logs are written under `~/oiio_techcheck/` only when the CLI runs.

Each report uses the full sequence pattern (including extension), e.g.
`shot.v001.%04d.exr_techcheck.json`, so other versions, extensions and
padding patterns do not overwrite it. Numbered images with an explicit
dot or underscore frame separator retain the frame number even if only
one frame exists. Unnumbered stills use frame 0. Multi-part/subimage
outputs with duplicate stat labels are rejected instead of silently mixing
statistics.

The JSON retains per-frame `stats` (`hash`, `min`, `max`, `avg`,
`stddev`, `nan`, `inf`) and adds sequence `minimum`, `maximum`,
`nans`, `infs`, `has_nans` and `has_infs`. Hashes are strings,
statistics are numeric channel arrays in OIIO channel order, and counts are
integers. Undefined or nonfinite statistic values are JSON `null`, with
finite values used for sequence extrema. NaN/Inf pixel counts and affected
frame lists remain intact. The new report naming and numeric types replace
the previous truncated names and string-valued arrays.

## Nuke

Install the package in a Python environment accessible to Nuke (or add the
repository root to Nuke's Python path). In the Nuke Script Editor:

```python
from oiio_techcheck.nuke_bake_stats import bake_stats, show_panel
node = bake_stats("/path/to/reports/shot.v001.%04d.exr_techcheck.json")
# Or open the interactive panel:
show_panel()
```

The panel can also run an installed `oiio-techcheck` CLI against a sequence
directory and bake the reports from a persistent temporary directory. A
custom CLI executable path can be entered if Nuke does not inherit PATH.
The command runs synchronously; prefer checking long sequences outside Nuke.

Each report creates a NoOp with an OIIO Stats tab. Scalar knobs such as
`min_ch0`, `max_ch0`, `avg_ch0` and `stddev_ch0` are animated at
source frame numbers for all channels, including alpha and AOVs.
Static knobs `seq_min_ch0` and `seq_max_ch0` expose sequence extrema.
Boolean flags and frame lists show NaN/Inf detections. Nonfinite or missing
values are not keyed; the unavailable-values field records omissions.
Nuke can interpolate across omitted keys, so consult that field and the
flags rather than treating interpolated values as measured stats.

## Regression tests

```shell
python -m unittest discover -s tests -v
```

The tests use captured stdout and a mocked Nuke API; Nuke itself is not
needed. Validate one live bake inside your supported Nuke version before
deployment.

## Examples using oiiotool cli
Stats
```shell
oiiotool --stats ./PROJECTS/test_project/render/test_output_v001.exr
```
Stats Output
```shell
./PROJECTS/test_project/render/test_output_v001.exr : 2048 x 1556, 3 channel, half openexr
    Stats Min: -0.714355 -0.020981 -0.029449 (float)
    Stats Max: 8.734375 13.718750 9.304688 (float)
    Stats Avg: 0.199642 0.200939 0.145871 (float)
    Stats StdDev: 0.389372 0.458225 0.356934 (float)
    Stats NanCount: 0 0 0 
    Stats InfCount: 0 0 0 
    Stats FiniteCount: 3186688 3186688 3186688 
    Constant: No
    Monochrome: No
```

Hash
```shell
oiiotool --hash ./PROJECTS/test_project/render/test_output_v001.exr
```

Hash Output
```shell
./PROJECTS/test_project/render/test_output_v001.exr : 2048 x 1556, 3 channel, half openexr
    SHA-1: 4777E8AFB18508B932ADE95DA5C6BD6BAA021C21
```
