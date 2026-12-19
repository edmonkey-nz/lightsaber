"""Pixel checks for every compositing feature that has a render path.

Each check samples a real pixel off the editor canvas and compares it to a
value worked out by hand, so a failure says which stage broke rather than
"something looks different".
"""

from harness import FULL_QUAD, nearest_name

HOLE = [[-0.4, 0.4], [0.4, 0.4], [0.4, -0.4], [-0.4, -0.4]]
BOX = [[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]]
WIDE = [[-0.6, 0.6], [0.6, 0.6], [0.6, -0.6], [-0.6, -0.6]]
LEFT = [[-0.8, 0.3], [-0.4, 0.3], [-0.4, -0.3], [-0.8, -0.3]]
RIGHT = [[0.4, 0.3], [0.8, 0.3], [0.8, -0.3], [0.4, -0.3]]


async def run(s, rep):
    await _punch(s, rep)
    await _key(s, rep)
    await _fx(s, rep)
    await _feather(s, rep)
    await _kaleidoscope(s, rep)
    await _time(s, rep)
    await _keep(s, rep)
    await _output_window(s, rep)


async def _punch(s, rep):
    """A punch-through cutout erases the layers in its band; the ones deeper
    than the band show through the hole."""
    await s.reset_canvas()
    await s.add_shape({"source_type": "media", "media": "red.png", "z_index": 8}, FULL_QUAD)
    await s.add_shape({"source_type": "media", "media": "green.png", "z_index": 6}, FULL_QUAD)
    await s.add_shape({"source_type": "media", "media": "blue.png", "z_index": 4}, FULL_QUAD)
    cut = await s.add_shape({"source_type": "knockout", "z_index": 3}, HOLE)
    await s.start()
    rep.check("render/cutout/blackout", nearest_name(await s.rgb(0)), "black",
              hint="a plain cutout paints opaque black; see drawKnockoutFill in both renderers")
    await s.set(cut, "knockout_punch", True)
    for depth, want in ((1, "green"), (3, "red"), (5, "black")):
        await s.set(cut, "knockout_depth", depth)
        rep.check(f"render/cutout/punch-depth-{depth}", nearest_name(await s.rgb(0)), want,
                  hint="depth counts z-LEVELS behind the cutout: at z3 depth 3 erases z4-z6. "
                       "See punchBand/surfaceFor in both renderers.")


async def _key(s, rep):
    await s.reset_canvas()
    await s.add_shape({"source_type": "media", "media": "blue.png", "z_index": 9}, FULL_QUAD)
    shot = await s.add_shape({"source_type": "media", "media": "greenred.png", "z_index": 4}, FULL_QUAD)
    await s.start()
    rep.check("render/key/off", nearest_name(await s.rgb(-0.5)), "chroma-green",
              hint="with the key off the shape should be untouched")
    await s.set(shot, "key_mode", "colour")
    rep.check("render/key/chroma-removes-key-colour", nearest_name(await s.rgb(-0.5)), "blue",
              hint="the key colour should drop out and reveal the backdrop. If the whole shape "
                   "went black, the matte branch is being computed on the spill-suppressed "
                   "colour instead of SourceGraphic (see configureKeyFilter).")
    rep.check("render/key/chroma-keeps-foreground", nearest_name(await s.rgb(0.5)), "red",
              hint="non-key colours must survive with their colour intact. Black here means the "
                   "colour branch had its alpha driven to 0 — the pipeline is premultiplied.")
    await s.set(shot, "key_mode", "luma")
    await s.set(shot, "key_tolerance", 0.3)
    rep.check("render/key/luma-drops-dark", nearest_name(await s.rgb(0.5)), "blue",
              hint="luma keys everything BELOW the threshold; pure red is ~0.21 luminance")
    await s.set(shot, "key_mode", "off")
    await s.set(shot, "key_tolerance", 0.65)


async def _fx(s, rep):
    """Exact values, all hand-derived from the source colour (0,177,64)."""
    await s.reset_canvas()
    shot = await s.add_shape({"source_type": "media", "media": "greenred.png", "z_index": 4}, FULL_QUAD)
    await s.start()
    cases = [
        ("fx_invert", 1.0, [255, 78, 191], "invert is 255-x per channel"),
        ("fx_posterize", 2, [0, 255, 0], "2 levels snaps each channel to 0 or 255"),
        ("fx_solarize", 1.0, [0, 156, 128], "a triangle curve 1-|2t-1| per channel"),
        ("fx_duotone", 1.0, [135, 120, 75],
         "luminance 0.514 mapped onto #0a1a2f -> #ffd166"),
    ]
    for key, value, want, why in cases:
        await s.set(shot, key, value)
        rep.check(f"render/fx/{key[3:]}", await s.rgb(-0.5), want, tolerance=3,
                  hint=f"{why}. If nothing changed at all, check the feFunc uses tableValues "
                       f"(NOT values, which is feColorMatrix's attribute).")
        await s.set(shot, key, 0)
    # pixelate is a rescale, not a filter — it must quantise a smooth ramp
    await s.reset_canvas()
    grad = await s.add_shape({"source_type": "media", "media": "grad.png", "z_index": 4}, FULL_QUAD)
    await s.start()
    runs = await s.page.evaluate("""() => {
      paintCanvasEditor();
      const c=document.getElementById('cv-edit'), g=c.getContext('2d'), r=getEditorRect();
      const [vx,vy]=normToPx(0,0,r); const [dx,dy]=_viewToDevice(vx,vy,r);
      const v=[]; for(let i=0;i<24;i++) v.push(g.getImageData(Math.round(dx)+i,Math.round(dy),1,1).data[0]);
      return new Set(v).size; }""")
    await s.set(grad, "fx_pixelate", 48)
    blocky = await s.page.evaluate("""() => {
      paintCanvasEditor();
      const c=document.getElementById('cv-edit'), g=c.getContext('2d'), r=getEditorRect();
      const [vx,vy]=normToPx(0,0,r); const [dx,dy]=_viewToDevice(vx,vy,r);
      const v=[]; for(let i=0;i<24;i++) v.push(g.getImageData(Math.round(dx)+i,Math.round(dy),1,1).data[0]);
      return new Set(v).size; }""")
    rep.check_true("render/fx/pixelate-quantises", blocky < runs,
                   detail=f"{runs} distinct values -> {blocky}",
                   hint="pixelate is measured in PROJECT-CANVAS px, so it looks smaller in the "
                        "editor preview than on the output. See fxPixelDevicePx.")
    await s.set(grad, "fx_pixelate", 0)


async def _feather(s, rep):
    """The ramp must widen monotonically with the setting."""
    await s.reset_canvas()
    await s.add_shape({"source_type": "media", "media": "blue.png", "z_index": 9}, FULL_QUAD)
    masked = await s.add_shape(
        {"source_type": "media", "media": "green.png", "z_index": 6, "clip_shape": "square"}, BOX)
    await s.start()
    widths = []
    for value in (0, 4, 12, 20):
        await s.set(masked, "feather", value)
        widths.append(await s.ramp_width(0.5, channel=1))
    rising = all(widths[i] <= widths[i + 1] for i in range(len(widths) - 1)) and widths[-1] > widths[0]
    rep.check_true("render/feather/ramp-widens", rising, detail=f"px at 0/4/12/20: {widths}",
                   hint="feather is in project-canvas px, converted per surface. A flat list "
                        "means featherDevicePx returned 0 — check _projectRes and the blur string.")


async def _kaleidoscope(s, rep):
    """Even counts mirror (and so close seamlessly); odd counts rotate."""
    await s.reset_canvas()
    await s.add_shape({"source_type": "media", "media": "red.png", "z_index": 9}, FULL_QUAD)
    shot = await s.add_shape({"source_type": "media", "media": "vgrad.png", "z_index": 4}, WIDE)
    await s.start()

    async def at_angle(deg, radius=0.5):
        return await s.page.evaluate("""([deg, rad]) => {
          paintCanvasEditor();
          const c=document.getElementById('cv-edit'), g=c.getContext('2d'), r=getEditorRect();
          const [cx,cy]=_viewToDevice(...normToPx(0,0,r), r);
          const [ex]=_viewToDevice(...normToPx(0.6,0,r), r);
          const R=(ex-cx)*rad, a=deg*Math.PI/180;
          return g.getImageData(Math.round(cx+R*Math.cos(a)), Math.round(cy+R*Math.sin(a)),1,1).data[0];
        }""", [deg, radius])

    top, bottom = await at_angle(-90), await at_angle(90)
    rep.check_true("render/kaleido/source-is-asymmetric", abs(top - bottom) > 40,
                   detail=f"top {top} vs bottom {bottom}",
                   hint="the vgrad fixture must ramp top-to-bottom or the symmetry checks below "
                        "would pass trivially")
    await s.set(shot, "mirror_kaleido", 2)
    top, bottom = await at_angle(-90), await at_angle(90)
    rep.check_true("render/kaleido/even-mirrors", abs(top - bottom) <= 3,
                   detail=f"top {top} vs bottom {bottom}",
                   hint="2 segments should mirror top/bottom about the shape centre")
    await s.set(shot, "mirror_kaleido", 3)
    vals = [await at_angle(d) for d in (30, 150, 270)]
    rep.check_true("render/kaleido/odd-rotates", max(vals) - min(vals) <= 5, detail=str(vals),
                   hint="an odd count cannot close a mirrored ring, so it repeats by rotation; "
                        "three points 120 deg apart must match")
    await s.set(shot, "mirror_kaleido", 6)
    # even wedges show source(t), odd ones source(step - t): these six angles
    # all resolve to source(15 deg)
    vals = [await at_angle(d) for d in (15, 105, 135, 225, 255, 345)]
    rep.check_true("render/kaleido/even-sixfold", max(vals) - min(vals) <= 6, detail=str(vals),
                   hint="mirror-pair angles must agree; sampling six EVENLY spaced angles would "
                        "correctly alternate instead, so do not 'fix' this by respacing them")
    adjacent = [await at_angle(15), await at_angle(75)]
    rep.check_true("render/kaleido/is-mirrored-not-rotated", abs(adjacent[0] - adjacent[1]) > 20,
                   detail=str(adjacent),
                   hint="adjacent wedges must differ, or the even path is rotating rather than "
                        "alternating a reflection")
    outside = await s.rgb(0.9, 0.9)
    rep.check("render/kaleido/stays-inside-quad", nearest_name(outside), "red",
              hint="a rotated wedge must be clipped to the shape's own quad, or it paints into "
                   "bbox corners the shape does not cover")
    await s.set(shot, "mirror_kaleido", 0)


async def _move(s, pid, corners):
    await s.page.evaluate("([id,c])=>send({type:'poly_corners',id,corners:c})", [pid, corners])
    await s.page.wait_for_timeout(250)


async def _align(period_ms, lo=150, hi=350):
    """Wait until the wall clock is `lo`-`hi` ms into a stutter/echo period.
    Both run off Date.now(), so a check that straddles a period boundary would
    see the wrong snapshot; same machine, so Python's clock is the browser's."""
    import asyncio
    import time
    while True:
        ph = (time.time() * 1000) % period_ms
        if lo <= ph <= hi:
            return
        await asyncio.sleep(((lo - ph) % period_ms + 5) / 1000)


async def _time(s, rep):
    """Time effects keep history in device pixels, so each check moves a red
    box from LEFT to RIGHT and looks for the past at LEFT."""
    await s.reset_canvas()
    shot = await s.add_shape({"source_type": "media", "media": "red.png", "z_index": 5}, LEFT)
    await s.start()

    await s.set(shot, "time_blend", "behind")
    await s.set(shot, "time_trail", 1.0)
    await _move(s, shot, RIGHT)
    left = (await s.rgb(-0.6))[0]
    rep.check_true("render/time/trail-holds", 15 < left < 250, detail=f"red at old spot {left}",
                   hint="a moved shape should leave a fading trail; see applyTimeFx's trail step")
    rep.check("render/time/trail-live-on-top", nearest_name(await s.rgb(0.6)), "red")
    await s.page.wait_for_timeout(2600)
    rep.check("render/time/trail-fades-to-zero", await s.rgb(-0.6), [0, 0, 0], tolerance=0,
              hint="an 8-bit multiplicative fade gets stuck at low alpha and leaves a ghost "
                   "forever; timeFadeFilter's table must step every level down. Also check the "
                   "editor kept repainting while idle.")
    await s.set(shot, "time_trail", 0)

    await _move(s, shot, LEFT)
    await s.set(shot, "time_echo_gap", 2000)
    await s.set(shot, "time_echo_decay", 0.5)
    await s.set(shot, "time_blend", "lighten")
    await s.set(shot, "time_echoes", 2)
    # A full period first, so BOTH echo slots hold the LEFT pose: 0.5 over
    # 0.25 is 1 - 0.5*0.75 = 0.625 alpha, i.e. red 159 on black.
    await s.page.wait_for_timeout(2100)
    await _align(2000)
    await s.page.wait_for_timeout(100)        # first paint of the period snapshots LEFT
    await _move(s, shot, RIGHT)
    rep.check("render/time/echo-stack", (await s.rgb(-0.6))[0], 159, tolerance=8,
              hint="echo k is at decay^k (0.5, 0.25), both on the old pose; one snapshot per "
                   "gap, taken on the wall clock")
    await _align(2000)
    rep.check("render/time/echo-2-recedes", (await s.rgb(-0.6))[0], 64, tolerance=8,
              hint="a new snapshot should push the old pose back one place, to decay^2")
    await s.set(shot, "time_echoes", 0)

    await _move(s, shot, LEFT)
    await s.set(shot, "time_stutter", 2000)
    await _align(2000)
    await s.page.wait_for_timeout(100)
    await _move(s, shot, RIGHT)
    rep.check("render/time/stutter-holds",
              [nearest_name(await s.rgb(-0.6)), nearest_name(await s.rgb(0.6))], ["red", "black"],
              hint="within a hold the old frame (and position) should stay put")
    await _align(2000)
    rep.check("render/time/stutter-steps",
              [nearest_name(await s.rgb(-0.6)), nearest_name(await s.rgb(0.6))], ["black", "red"],
              hint="the next period should refresh the held frame")
    await s.set(shot, "time_stutter", 0)

    # Output window: same functions, hand-copied — and Stop must still go black.
    await s.set(shot, "time_echoes", 3)
    await s.set(shot, "time_trail", 0.5)
    out = await s.open_output(1)
    sample = """(nx) => {
      const g = cv.getContext('2d'), w = cv.width, h = cv.height;
      const sc = Math.min(w/1920, h/1080), halfW = 1920*sc/2;
      const d = g.getImageData(Math.round(w/2 + nx*halfW), Math.round(h/2), 1, 1).data;
      return [d[0], d[1], d[2]]; }"""
    rep.check("render/time/output-draws", nearest_name(await out.evaluate(sample, 0.6)), "red",
              hint="output.html's drawContentLayer must blit through applyTimeFx")
    await s.page.evaluate("send({type:'set_active', value:false})")
    await out.wait_for_timeout(800)
    rep.check("render/time/output-stop-is-black", await out.evaluate(sample, 0.6), [0, 0, 0],
              tolerance=0, hint="a held frame or trail must not outlive Stop on an output")
    await out.close()
    for k in ("time_echoes", "time_trail"):
        await s.set(shot, k, 0, settle=0)


async def _keeps(s, pid):
    return await s.page.evaluate(
        "(id)=>((_lastComposite.find(l=>l.id===id)||{}).time_keeps||[]).length", pid)


async def _keep(s, rep):
    """A keep freezes the last poses behind the live picture. The box sits at
    LEFT long enough to fill the history, moves to RIGHT, then gets kept: the
    pose at LEFT should come back as a still, and go when its envelope ends."""
    await s.reset_canvas()
    shot = await s.add_shape({"source_type": "media", "media": "red.png", "z_index": 5}, LEFT)
    await s.start()
    for k, v in (("time_echo_gap", 300), ("time_echo_decay", 1.0), ("time_blend", "lighten"),
                 ("time_keep_hold", 1.0), ("time_keep_fade", 0.5), ("time_keep_poses", 4)):
        await s.set(shot, k, v, settle=0)
    await s.page.wait_for_timeout(1600)        # history fills with LEFT poses
    await _move(s, shot, RIGHT)
    rep.check("render/keep/nothing-before-press", nearest_name(await s.rgb(-0.6)), "black",
              hint="poses with no echoes showing must record silently, not draw")
    await s.page.evaluate("sendKeep()")
    await s.page.wait_for_timeout(250)
    rep.check("render/keep/freezes-old-pose",
              [nearest_name(await s.rgb(-0.6)), nearest_name(await s.rgb(0.6))], ["red", "red"],
              hint="the kept LEFT poses sit behind the live box at RIGHT; see timeMergeKeep "
                   "and the ep tags on applyTimeFx's history")
    await s.page.wait_for_timeout(1700)        # hold 1s + fade 0.5s
    rep.check("render/keep/expires",
              [nearest_name(await s.rgb(-0.6)), await _keeps(s, shot)], ["black", 0],
              hint="composite.py's _live_time_keeps drops a keep after hold + fade")

    await s.set(shot, "time_keep_stack", 2)
    for _ in range(3):
        await s.page.evaluate("sendKeep()")
        await s.page.wait_for_timeout(120)
    await s.page.wait_for_timeout(200)
    rep.check("render/keep/stack-capped", await _keeps(s, shot), 2,
              hint="a press past the stack drops the oldest keep")

    await s.set(shot, "time_keep_hold", 30)    # until cleared
    await s.page.keyboard.press("Shift+K")
    await s.page.wait_for_timeout(250)
    await _move(s, shot, LEFT)
    await s.page.wait_for_timeout(1600)
    await _move(s, shot, RIGHT)
    # A focused slider must not swallow K (_isTypingTarget would have).
    await s.page.evaluate("document.querySelector('#poly-time-keep-poses').focus()")
    await s.page.keyboard.press("k")
    await s.page.wait_for_timeout(1800)
    rep.check("render/keep/k-key-and-forever", [await _keeps(s, shot),
              nearest_name(await s.rgb(-0.6))], [1, "red"],
              hint="K must keep every armed shape even with a slider focused, and a hold at 30 "
                   "never expires")

    await s.page.keyboard.press("Shift+K")
    out = await s.open_output(1)
    sample = """(nx) => {
      const g = cv.getContext('2d'), w = cv.width, h = cv.height;
      const sc = Math.min(w/1920, h/1080), halfW = 1920*sc/2;
      const d = g.getImageData(Math.round(w/2 + nx*halfW), Math.round(h/2), 1, 1).data;
      return [d[0], d[1], d[2]]; }"""
    # The output's own history has to have seen the LEFT pose: it only
    # starts remembering once it is open.
    await _move(s, shot, LEFT)
    await out.wait_for_timeout(1600)
    await _move(s, shot, RIGHT)
    await s.page.evaluate("sendKeep()")
    await out.wait_for_timeout(500)
    rep.check("render/keep/output-shows-keep", nearest_name(await out.evaluate(sample, -0.6)),
              "red", hint="output.html must merge the keep from its own history")
    await s.page.keyboard.press("Shift+K")
    await out.wait_for_timeout(500)
    rep.check("render/keep/clear", [await _keeps(s, shot),
              nearest_name(await out.evaluate(sample, -0.6))], [0, "black"])
    await s.page.evaluate("sendKeep()")
    await s.page.wait_for_timeout(300)
    await s.page.evaluate("send({type:'set_active', value:false})")
    await s.page.wait_for_timeout(500)
    rep.check("render/keep/stop-clears", await _keeps(s, shot), 0,
              hint="a kept pose must not come back on the next Start")
    await out.close()
    await s.set(shot, "time_keep_poses", 0, settle=0)


async def _output_window(s, rep):
    """The projector window is a hand-synced copy of the editor's draw path, so
    at least one feature is checked there too — a change made in only one of
    the two files is the classic failure here."""
    await s.reset_canvas()
    await s.add_shape({"source_type": "media", "media": "blue.png", "z_index": 9}, FULL_QUAD)
    shot = await s.add_shape({"source_type": "media", "media": "greenred.png", "z_index": 4}, FULL_QUAD)
    await s.set(shot, "key_mode", "colour")
    await s.start()
    out = await s.open_output(1)
    got = await out.evaluate("""() => {
      const g = cv.getContext('2d'), w = cv.width, h = cv.height;
      const sc = Math.min(w/1920, h/1080), halfW = 1920*sc/2;
      const d = g.getImageData(Math.round(w/2 - 0.5*halfW), Math.round(h/2), 1, 1).data;
      return [d[0], d[1], d[2]]; }""")
    await out.close()
    rep.check("render/output-window/key-applies", nearest_name(got), "blue",
              hint="output.html duplicates the editor's draw functions by hand. If this fails "
                   "while render/key passes, the change landed in index.html only.")
