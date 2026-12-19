# Lightsaber

![version](https://img.shields.io/badge/version-0.39.0-33e0d0)
![status](https://img.shields.io/badge/status-pre--release-orange)
![platform](https://img.shields.io/badge/platform-Ubuntu-informational)
![ai-code](https://img.shields.io/badge/AI%20coded-YES-orange)

**A live visuals toolkit for projection mapping and VJing.**

Build a canvas out of shapes, fill each one with video, images, a webcam,
text or an audio-responsive visualiser, and pin it onto whatever you're
projecting on. A Python backend keeps time and state; the browser draws.

One computer drives **one output**. Several projectors are the job of a
separate **render host** (prototype in `renderhost/`).

> **Pre-release.** Project and canvas JSON may still change between minor
> versions. See [CHANGELOG.md](CHANGELOG.md).

## What you can do with it

- **Map shapes to real surfaces** with corner pins, plus a 3×3 to 5×5 grid
  warp for curved ones, and a checkerboard to line them up by.
- **Fill shapes with** video, images, a live webcam, text, or one of seven
  **audio-responsive visualisers** (starfield, dreamy clouds, turbulence, oil
  slick, ink in water, aurora, density dots). They react to a live mic and
  its beat.
- **Mask** to a circle, ellipse, N-gon or your own polygon, with a feathered
  edge. **Cutouts** black out or punch through what they overlap.
- **Key out** green-screen or black backgrounds. Treat any shape with colour
  filters, pixelate, posterise, solarise, invert, duotone, mirror folds and a
  kaleidoscope.
- **Play with time**: trails, echoes and stutter per shape. **Keep** (the K
  key) freezes the last few poses of a moving webcam behind the live picture,
  so a star jump leaves a fan of arms that holds, then fades.
- **Modulate** position, scale, rotation, hue, brightness or opacity from
  LFOs or live audio bands.
- **Sequence canvases** into a set with per-step durations and crossfades.
- **Trim long videos** once and reuse them, each instance with its own
  in/out and playhead.
- **Slice a wide canvas** into per-projector crops with flip, keystone and
  edge blending.

## Install

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Run

From the applications menu (Linux), once installed:

```bash
.venv/bin/python launcher.py --install
```

The **lightsaber** launcher starts the server, opens the editor and shows the
server log. It also has **Restart server** (after a Python change; windows
reconnect) and **Stop**. Closing the launcher asks whether to stop the show or
leave it running.

Or from a terminal:

```bash
.venv/bin/python run.py --web --open default   # then http://localhost:8080
```

The editor opens in a Chrome profile of its own, alongside your everyday
Chrome. Open an output with the **Output** button in the header, drag it to
the projector and press F11.

## Interface

- **Project**: a show or venue. Owns its canvases, sequence, output
  resolution, frame rate and outputs. Media is shared across projects.
- **Canvas**: an arrangement of shapes; what you compose.
- **Shape**: a pinned quad holding one piece of content. The panes beside
  the canvas set its playback, warp, mask, colour, transform, key, FX, time
  effects and effectors.
- **Audio** pane: the mic input, band meters and beat, which drive the
  visualisers and effectors.
- **Media**: files can be *linked* where they live rather than copied.
- **Sequencer**: plays saved canvases in order; the outputs follow it.
- **Outputs**: one browser window per screen, with its own flip, keystone
  and crop.

## Status and direction

Headed toward **dedicated multi-projector output**: a render host driving
several projectors from one wide framebuffer, decoding each clip once rather
than once per output window. A prototype lives in `renderhost/`. Also on the
list: more visualisers and bezier masks.

## Development

`.vscode/` points at `.venv`; `pyproject.toml` holds the Ruff/Black config
(line length 100). Regression suites drive the real app in a real browser on
a throwaway sandbox: `.venv/bin/python test-scripts/run.py` (see
[test-scripts/README.md](test-scripts/README.md)). Architecture and
measurements are in [docs/](docs/).

MIT — see [LICENSE](LICENSE).
