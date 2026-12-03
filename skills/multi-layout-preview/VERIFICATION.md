# Local verification

Run from this skill directory with Python 3.

```text
python scripts/preview.py
python scripts/preview.py --negative console
python scripts/preview.py --negative clipping
python scripts/preview.py --negative overflow
```

The initial no-dependency run exited 2 with actionable isolated-environment installation instructions. The parent then installed Playwright 1.63.0 in a separate verification environment, leaving the agent environment unchanged, and supplied an installed Chromium executable with `--browser`.

Observed real browser results on Windows with Python 3.12.10:

- Normal run: exit 0. Both `a-cards` and `b-columns` reported `console_errors=0, clipped=False`; real screenshots were saved in `outputs/`.
- `--negative console`: exit 1, `FAIL a-cards: console_errors=1, clipped=False`.
- `--negative clipping`: exit 1, `FAIL a-cards: console_errors=0, clipped=True`.

Horizontal-overflow check, added later and run on Linux (aarch64) with Playwright 1.65.3 and a cached Chromium passed through `--browser`: the first run of the new check failed both original fixtures at 390 px (a non-wrapping heading and a non-wrapping card row), so the fixtures were made responsive without changing their desktop layout. After that, the normal run exited 0 with `overflow_at=[]` for both layouts; `--negative overflow` exited 1 with `overflow_at=[1280, 390]`; the console and clipping negatives still exited 1. The committed screenshots remain the Windows ones.

The rendering gate and all three injected failure paths are verified. The script checks only marked text containers and console errors in these fixtures; it is not a comprehensive accessibility audit or a palette-sheet compositor. For an existing Chromium installation, add `--browser <executable>` to each command above.

These are fixture-specific results, not general benchmark measurements.
