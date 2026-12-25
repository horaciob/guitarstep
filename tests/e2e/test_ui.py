"""End-to-end flows through the web UI."""
import re

import pytest

from playwright.sync_api import expect


def go(page, route=""):
    page.goto(f"{page.base}/#/{route}")


def rig_tab(page, tab, part=None):
    """A tab of the tone rig ("sounds", "gear", "tools") and, in Gear, a part of the chain."""
    page.locator(f'#rigTabs [data-tab="{tab}"]').click()
    if part:
        page.locator(f'#rigFlow [data-part="{part}"]').click()


def onboarded(page):
    page.goto(page.base + "/static/index.html")      # same origin, to set storage before the app runs
    page.evaluate("localStorage.setItem('guitarr.onboarded', '1')")


def test_first_run_opens_the_setup_and_can_be_skipped(app_page):
    go(app_page)
    expect(app_page).to_have_url(re.compile("#/setup"))
    expect(app_page.get_by_role("heading", name="Let's get guitarr listening to you")).to_be_visible()
    app_page.get_by_role("button", name="Skip, I'll explore").click()
    expect(app_page).to_have_url(re.compile("#/home"))
    expect(app_page.locator(".plan-card")).to_be_visible()


def test_practice_empty_state_loads_the_demo(app_page):
    onboarded(app_page)
    go(app_page, "practice")
    expect(app_page.locator("#pEmpty")).to_be_visible()
    app_page.locator("#demoBtn").click()
    expect(app_page.locator("#pEmpty")).to_be_hidden()
    expect(app_page.locator("#pSong")).to_have_value("demo-reference.mid")
    expect(app_page.locator("#nowWhere")).to_contain_text("bars")


def test_plan_validation_categories_and_timer(app_page):
    onboarded(app_page)
    go(app_page, "plan")
    expect(app_page.get_by_role("heading", name="Practice plan")).to_be_visible()
    app_page.locator("#planEdit summary").click()
    app_page.locator("#m_techniqueM").fill("-5")
    app_page.get_by_role("button", name="Save changes").click()
    expect(app_page.locator("#err_technique")).to_have_text("Time can't be negative.")
    app_page.locator("#m_techniqueM").fill("10")
    expect(app_page.locator("#err_technique")).to_be_hidden()

    app_page.locator("#newName").fill("Scales")
    app_page.locator("#newM").fill("5")
    app_page.get_by_role("button", name="Add", exact=True).click()
    row = app_page.locator(".cat-row", has_text="Scales")
    expect(row).to_be_visible()
    app_page.locator("#newName").fill("  scáles ")
    app_page.get_by_role("button", name="Add", exact=True).click()
    expect(app_page.locator("#newErr")).to_have_text("There's already a category with that name.")

    row.get_by_role("button", name="Remove").click()
    row.get_by_role("button", name="Yes").click()
    expect(app_page.locator(".cat-row", has_text="Scales")).to_have_count(0)

    app_page.locator(".cat", has_text="Theory").get_by_role("button", name="Time it").click()
    expect(app_page.locator("#timerPill")).to_be_visible()
    expect(app_page.locator(".cat", has_text="Theory")).to_contain_text("makes no sound")   # a stopwatch, not a player
    expect(app_page.locator("#timerPillName")).to_contain_text("Theory")
    app_page.locator("#timerPillPause").click()
    expect(app_page.locator("#timerPillName")).to_contain_text("paused")


def test_rig_hardware_look_quick_sounds_and_mic(app_page):
    onboarded(app_page)
    go(app_page, "rig")                            # the rig stays off: nothing is played
    app_page.locator('#rigQuick .quick[data-id="sixties_fuzz"]').click()
    expect(app_page.locator('#rigQuick .quick[data-id="sixties_fuzz"]')).to_contain_text("active")
    rig_tab(app_page, "gear", "amp")
    expect(app_page.locator("#sec-amp .amp")).to_have_class(re.compile("skin-chime"))
    rig_tab(app_page, "gear", "pedals")
    fuzz = app_page.locator("#sec-pedals .pedal.stomp", has_text="Fuzz")
    expect(fuzz.locator(".stomp-led small")).to_have_text("ON")
    fuzz.locator(".footswitch").click()
    expect(fuzz.locator(".stomp-led small")).to_have_text("OFF")
    expect(fuzz).not_to_have_class(re.compile(r"\bon\b"))
    rig_tab(app_page, "gear", "amp")
    app_page.locator('#ampTypes .pick[data-id="high_gain"]').click()
    expect(app_page.locator("#sec-amp .amp")).to_have_class(re.compile("skin-high_gain"))
    rig_tab(app_page, "gear", "cab")
    app_page.locator('#cabTypes .pick[data-id="c4x12_closed"]').click()
    expect(app_page.locator("#sec-cab .speaker")).to_have_count(4)
    mic = app_page.locator("#sec-cab .cab-mic")
    before = mic.evaluate("m => m.style.getPropertyValue('--x')")
    app_page.locator('#micKnobs .knob[aria-label="Position"]').focus()
    app_page.keyboard.press("End")
    expect(mic).to_have_attribute("style", re.compile(r"--x: 42"))
    assert before != "42.0%"


def test_rig_effects_and_presets(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    expect(app_page.get_by_role("heading", name="Amp & effects")).to_be_visible()
    before = app_page.locator("#sec-pedals .pedal[data-uid]").count()
    rig_tab(app_page, "gear", "pedals")
    app_page.locator("[data-add=pedals]").click()
    app_page.locator("#fxDialog .pick[data-id=fuzz]").click()
    expect(app_page.locator("#sec-pedals .pedal[data-uid]")).to_have_count(before + 1)

    rig_tab(app_page, "sounds")
    app_page.locator("#mySave").click()                       # "Save the current sound" card in My sounds
    app_page.locator("#presetName").fill("My test tone")
    app_page.locator("#saveForm button[type=submit]").click()
    expect(app_page.locator("#rigPreset")).to_contain_text("My test tone")
    mine = app_page.locator("#mySounds .quick[data-user]")
    expect(mine).to_have_count(1)
    expect(mine).to_contain_text("My test tone")
    expect(mine).to_contain_text("active")
    app_page.locator(".quick[data-id]").first.click()          # a quick sound, then back to mine
    expect(mine).not_to_contain_text("active")
    mine.click()
    expect(mine).to_contain_text("active")
    expect(app_page.locator("#sec-pedals .pedal[data-uid]")).to_have_count(before + 1)
    app_page.locator("#rigDel").click()
    app_page.locator("#rigDelYes").click()
    expect(app_page.locator("#rigPreset")).not_to_contain_text("My test tone")
    expect(app_page.locator("#mySounds .quick[data-user]")).to_have_count(0)


def test_rig_tabs_simple_knobs_and_the_chain(app_page):
    onboarded(app_page)
    go(app_page, "rig")                            # the rig stays off: nothing is played
    app_page.locator('#rigQuick .quick[data-id="classic_rock"]').click()
    expect(app_page.locator("#shapeName")).to_have_text("Classic rock")
    expect(app_page.locator("#shapeAmp.skin-crunch .amp-logo")).to_be_visible()        # your sound, drawn: amp and pedals
    stomp = app_page.locator(".shape-board .pedal.stomp").first
    was = stomp.locator(".stomp-led small").inner_text()
    stomp.locator(".footswitch").click()
    expect(stomp.locator(".stomp-led small")).to_have_text("OFF" if was == "ON" else "ON")
    knob = app_page.locator('#shapeKnobs .knob[aria-label="Distortion"]')
    knob.focus()
    app_page.keyboard.press("End")                 # the simple knob is the amp's gain
    expect(app_page.locator("#shapeName")).to_have_text("Classic rock *")
    app_page.locator('#shapeKnobs .knob[aria-label="Room"]').focus()
    app_page.keyboard.press("End")                 # ...and the room is a reverb, added if there was none
    state = app_page.evaluate("import('/static/lib/rig/engine.js').then(m => m.rig.state)")
    assert state["amp"]["params"]["gain"] == 10
    assert [e["params"]["mix"] for e in state["post"] if e["type"] == "reverb" and e["on"]] == [10]
    app_page.locator("#shapeGear").click()
    expect(app_page).to_have_url(re.compile("#/rig/gear"))
    expect(app_page.locator('#ampKnobs .knob[aria-label="Gain"]')).to_have_attribute("aria-valuenow", "10")
    rig_tab(app_page, "gear", "cab")
    expect(app_page.locator("#sec-cab")).to_be_in_viewport()
    for part in ["guitar", "pedals", "amp", "cab", "post"]:      # everything is drawn, nothing hidden
        expect(app_page.locator(f"#sec-{part}")).to_be_visible()
    app_page.reload()                              # the address keeps the tab and the part
    expect(app_page.locator("#sec-cab")).to_be_in_viewport()
    app_page.get_by_role("heading", name="Amp & effects").click()
    app_page.keyboard.press("/")                   # from any tab, to the search
    expect(app_page.locator("#presetSearch")).to_be_focused()


def test_settings_and_language(app_page):
    onboarded(app_page)
    go(app_page, "settings")
    expect(app_page.get_by_role("heading", name="Audio settings")).to_be_visible()
    app_page.locator("#langSelect").select_option("es")
    expect(app_page.locator("#nav")).to_contain_text("Plan de práctica")
    app_page.evaluate("localStorage.removeItem('guitarr.lang')")


def test_every_page_renders_without_errors(app_page):
    onboarded(app_page)
    for route in ["home", "plan", "course", "lesson/" , "chords", "practice", "charts", "rig", "rig/gear/pedals", "rig/tools", "tuner",
                  "tools", "tools?tab=drill", "tools?tab=fretboard", "analyze", "history", "settings", "camera"]:
        go(app_page, route)
        app_page.wait_for_timeout(250)
    expect(app_page.locator("#main")).to_be_visible()


def test_backup_download_and_restore(app_page, tmp_path):
    onboarded(app_page)
    go(app_page, "settings")
    with app_page.expect_download() as dl:
        app_page.locator("#bkDownload").click()
    path = tmp_path / dl.value.suggested_filename
    dl.value.save_as(path)
    assert path.name.startswith("guitarr-backup-") and path.stat().st_size > 0
    app_page.locator("#bkFile").set_input_files(str(path))
    app_page.locator("#bkYes").click()
    expect(app_page.locator("#bkStatus")).to_contain_text("Restored")


def test_old_takes_can_be_deleted(app_page):
    import os
    import time

    from guitarr import config
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    for name, days in (("old.wav", 60), ("new.wav", 1)):
        p = config.TAKES_DIR / name
        p.write_bytes(b"x" * 2_000_000)
        t = time.time() - days * 86400
        os.utime(p, (t, t))
    onboarded(app_page)
    go(app_page, "settings")
    expect(app_page.locator("#tkUsage")).to_contain_text("2 takes · 4.0 MB")
    app_page.locator("#tkDel").click()                       # older than a month: asks first
    expect(app_page.locator("#tkConfirm")).to_contain_text("Move 1 take (2.0 MB) to the trash?")
    app_page.locator("#tkYes").click()
    expect(app_page.locator("#tkStatus")).to_contain_text("1 take in the trash")
    expect(app_page.locator("#tkUsage")).to_contain_text("1 take · 2.0 MB")
    assert not (config.TAKES_DIR / "old.wav").exists() and (config.TAKES_DIR / "new.wav").exists()


def test_rig_impulse_response_is_kept_on_the_server(app_page, tmp_path):
    import numpy as np
    import soundfile as sf

    ir = tmp_path / "Room 4x12.wav"
    sf.write(ir, np.r_[1.0, np.zeros(2399)].astype("float32"), 48000)
    onboarded(app_page)
    go(app_page, "rig")
    app_page.locator("#irFile").set_input_files(str(ir))
    expect(app_page.locator(".ir-list li.on")).to_contain_text("Room 4x12.wav")
    app_page.reload()                                       # still there after a reload
    expect(app_page.locator(".ir-list li.on")).to_contain_text("Room 4x12.wav")
    rig_tab(app_page, "gear", "cab")
    app_page.locator("[data-ir-del]").click()
    expect(app_page.locator(".ir-list li")).to_have_count(0)


def test_today_practice_on_home_and_deep_links(app_page):
    onboarded(app_page)
    go(app_page, "home")
    steps = app_page.locator(".today-steps li")
    expect(steps.first).to_contain_text("Tune up")
    app_page.locator("[data-tick=tune]").click()
    expect(steps.first).to_have_class(re.compile("done"))
    drill = app_page.locator(".today-steps li", has_text="Chord-change minute")
    drill.get_by_role("link").click()
    expect(app_page).to_have_url(re.compile("tab=drill"))
    go(app_page, "chords?chord=G")
    expect(app_page.locator('.chord-card.focus[data-id="G"]')).to_be_visible()


def test_reminder_settings_are_saved(app_page):
    onboarded(app_page)
    go(app_page, "settings")
    expect(app_page.locator("#remStatus")).not_to_be_empty()     # loaded: it won't overwrite what we type
    app_page.locator("#remTime").fill("07:45")
    # filling the time already saves once (still off): wait for the save the checkbox makes
    with app_page.expect_response(lambda r: r.url.endswith("/api/reminder") and r.request.method == "PUT"
                                  and '"enabled":true' in (r.request.post_data or "").replace(" ", "")):
        app_page.locator("#remOn").check()
    expect(app_page.locator("#remStatus")).to_contain_text("Reminder saved")
    import json
    import urllib.request
    r = json.load(urllib.request.urlopen(app_page.base + "/api/reminder"))
    assert r["enabled"] and r["time"] == "07:45" and "{left}" in r["body"]


def test_rig_tuner_and_midi_expression(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    expect(app_page.get_by_role("heading", name="Amp & effects")).to_be_visible()
    result = app_page.evaluate("""async () => {
      const { rig } = await import('/static/lib/rig/engine.js');
      const { makeEffect } = await import('/static/lib/rig/presets.js');
      await rig.setSource({ kind: 'virtual', riff: 'sustained' });
      await rig.start();
      rig.setTuning(true);
      const notes = new Set();
      for (let i = 0; i < 60; i++) { const p = rig.pitch(); if (p) notes.add(p.note); await new Promise(r => setTimeout(r, 100)); }
      rig.setTuning(false);
      const vol = makeEffect('volume');
      rig.addEffect('pedals', vol);
      rig.learnMidi(true);
      rig.onMidi([0xB0, 11, 0]);                       // learns CC 11
      rig.setMidiTarget(vol.uid + ':level');
      rig.onMidi([0xB0, 11, 127]);
      const top = rig.find(vol.uid).e.params.level;
      rig.onMidi([0xB0, 11, 64]);
      const mid = rig.find(vol.uid).e.params.level;
      rig.onMidi([0x90, 11, 10]);                      // a note-on is ignored
      await rig.stop();
      return { notes: [...notes], cc: rig.source.midi.cc, top, mid };
    }""")
    assert "E4" in result["notes"], result
    assert result["cc"] == 11 and result["top"] == 10 and abs(result["mid"] - 5.04) < 0.01


def test_rig_records_a_wav_with_the_effects(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    expect(app_page.get_by_role("heading", name="Amp & effects")).to_be_visible()
    info = app_page.evaluate("""async () => {
      const { rig } = await import('/static/lib/rig/engine.js');
      await rig.setSource({ kind: 'virtual', riff: 'power_riff' });
      await rig.start();
      rig.startRecording();
      await new Promise(r => setTimeout(r, 1500));
      const blob = rig.stopRecording();
      await rig.stop();
      const head = new Uint8Array(await blob.slice(0, 12).arrayBuffer());
      const pcm = new Int16Array(await blob.slice(44).arrayBuffer());
      let peak = 0; for (const v of pcm) peak = Math.max(peak, Math.abs(v));
      return { riff: String.fromCharCode(...head.slice(0, 4)), wave: String.fromCharCode(...head.slice(8, 12)),
               seconds: rig.lastTakeSeconds, peak };
    }""")
    assert info["riff"] == "RIFF" and info["wave"] == "WAVE"
    assert 1.0 < info["seconds"] < 2.5 and info["peak"] > 100       # it's not silence
    rig_tab(app_page, "tools")
    expect(app_page.locator("#recDl")).to_be_visible()


def test_chart_practice_offers_a_backing_track(app_page):
    onboarded(app_page)
    go(app_page, "practice?chart=01-em-am")
    expect(app_page.locator("#pChartBanner")).to_be_visible()
    expect(app_page.locator("#pBackingWrap")).to_be_visible()
    app_page.locator("#pChartClear").click()
    expect(app_page.locator("#pBackingWrap")).to_be_hidden()


def test_chart_exercise_shows_a_guide_and_plays_a_demo(app_page):
    onboarded(app_page)
    go(app_page, "lesson/first-change")
    box = app_page.locator('.exercise[data-id="em-am-chart"]')
    guide = box.locator(".ex-guide")
    expect(guide).to_contain_text("One strum per beat")
    expect(guide).to_contain_text("♩ = 49 (70%")
    expect(guide.locator(".bar-cell span")).to_have_count(8)
    demo = box.locator("[data-act=hear]")
    demo.click()                                   # headless Chromium has no audio output
    expect(demo).to_have_text("■")
    expect(guide.locator(".g-pos")).to_contain_text("Count-in")
    expect(guide.locator(".bar-cell span.on")).to_have_count(1, timeout=10_000)
    expect(guide.locator(".strum span.on")).to_have_count(1)
    expect(guide.locator(".g-pos")).to_contain_text("bar 1 of 8")
    expect(guide.locator(".g-next")).to_contain_text("next: Am in")
    demo.click()
    expect(demo).to_have_text("♪")
    expect(guide.locator(".bar-cell span.on")).to_have_count(0)


def _fake_listener(page, report=None):
    """Answers /api/live/* in the browser, so no microphone or metronome output is ever opened.
    `report` is what the take ends with once stopped (by default: nothing played)."""
    import json
    import time

    live = {}
    report = report or {"award": {"passed": False, "need": 80}, "summary": {"score": None}}

    def handle(route):
        url = route.request.url
        if url.endswith("/start"):
            live.update(t0=time.monotonic(), stopped=False)
            body = {"ok": True}
        elif url.endswith("/stop"):
            live["stopped"] = True
            body = {"ok": True}
        elif "t0" not in live:                                      # polled before anything started
            body = {"active": False, "state": None, "report": None}
        elif live.get("stopped"):
            body = {"active": False, "state": None, "report": report}
        else:
            beat = (time.monotonic() - live["t0"]) * 49 / 60 - 4       # 4-beat count-in at 49 BPM
            body = {"active": True, "report": None, "state": {"k": 0, "total": 8, "pos": beat, "lane": [], "last": None,
                                                              "countdown": None if beat >= 0 else -int(beat // 1)}}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/live/**", handle)


def test_exercise_opens_on_its_own_screen_with_a_big_metronome(app_page):
    onboarded(app_page)
    _fake_listener(app_page)
    go(app_page, "lesson/first-change")
    app_page.locator('.exercise[data-id="em-am-chart"] [data-act=go]').click()
    focus = app_page.locator("dialog.ex-focus")
    expect(focus).to_be_visible()
    expect(focus.locator("#fTitle")).to_have_text("With the metronome at 70%")
    expect(focus.locator(".f-metro .metro-dots i")).to_have_count(4)
    expect(focus.locator(".f-num b").first).to_have_text("49")
    expect(focus.locator(".focus-guide .bar-cell span")).to_have_count(8)
    expect(focus.locator(".f-metro .metro-dots i.on")).to_have_count(1, timeout=10_000)   # follows the listener
    focus.locator("[data-f=go]").click()           # stop
    expect(focus.locator("[data-f=go]")).to_have_text(re.compile("Again"), timeout=10_000)
    expect(focus.locator(".f-metro .metro-dots i.on")).to_have_count(0)
    demo = focus.locator("[data-f=hear]")
    demo.click()                                   # headless Chromium has no audio output
    expect(focus.locator(".f-metro .metro-dots i.on")).to_have_count(1, timeout=10_000)
    expect(focus.locator(".focus-guide .bar-cell span.on")).to_have_count(1, timeout=10_000)
    expect(focus.locator(".f-beat")).to_have_text(re.compile("^[1-4]$"))
    app_page.keyboard.press("Escape")
    expect(focus).to_be_hidden()
    expect(app_page.locator(".exercise").first).to_be_visible()


def test_lesson_continue_keys_and_result_ring(app_page):
    onboarded(app_page)
    _fake_listener(app_page, {"award": {"passed": True, "need": 75, "xp": 20}, "summary": {"score": 91}})
    go(app_page, "lesson/first-change")
    cont = app_page.locator("#exContinue")
    expect(cont).to_contain_text("Continue: Strum Am four times")
    cont.click()
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fTitle")).to_have_text("Strum Am four times")
    expect(focus.locator("[data-f=go]")).to_contain_text("Listen to me")      # opened, not started
    app_page.keyboard.press(" ")                                              # start
    expect(focus.locator("[data-f=go]")).to_contain_text("Stop")
    app_page.keyboard.press(" ")                                              # stop → the take is graded
    ring = focus.locator(".f-result")
    expect(ring).to_be_visible()
    expect(ring).to_contain_text("91%")
    expect(ring).to_contain_text("passed!")
    expect(ring).to_contain_text("+20 XP")
    app_page.keyboard.press("Enter")                                          # next exercise
    expect(focus.locator("#fTitle")).to_contain_text("Em → Am")
    expect(ring).to_be_hidden()


def test_course_shows_progress_per_level(app_page):
    onboarded(app_page)
    go(app_page, "course")
    expect(app_page.locator(".level").first.locator(".lvl-prog")).to_contain_text("0 of 6 lessons")


def test_quiz_exercise_is_answered_and_graded_on_the_server(app_page):
    onboarded(app_page)
    go(app_page, "lesson/intervals")
    box = app_page.locator('.exercise[data-id="interval-frets-quiz"]')
    expect(box).to_contain_text("you pass it by answering")
    box.locator("[data-act=go]").click()
    focus = app_page.locator("dialog.ex-focus")
    for i in range(6):
        expect(focus.locator(".q-count")).to_have_text(f"Question {i + 1} of 6")
        expect(focus.locator(".q-prompt")).to_contain_text("which interval is it?")
        app_page.keyboard.press("1")                                         # answer with the number keys
        expect(focus.locator(".q-feedback")).not_to_be_empty()
        expect(focus.locator(".q-choice.right")).to_have_count(1)             # the right one is always shown
        focus.locator("[data-q=next]").click()
    expect(focus.locator(".f-result")).to_be_visible()
    expect(focus.locator(".f-result .r-text b")).to_have_text(re.compile(r"^\d+%$"))


def test_pick_notes_on_the_fretboard(app_page):
    onboarded(app_page)
    go(app_page, "lesson/build-triads")
    expect(app_page.locator(".lesson-figure svg.fb .fb-dot.root").first).to_be_visible()   # the lesson's figure
    app_page.locator('.exercise[data-id="triad-pick"] [data-act=go]').click()
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator(".q-prompt")).to_contain_text("Build ")
    focus.locator('.fb-pos[data-s="2"][data-f="1"]').click()                  # C on the B string
    expect(focus.locator(".fb-dot.sel")).to_have_count(1)
    focus.locator("[data-q=check]").click()
    expect(focus.locator(".q-feedback")).to_contain_text("Not quite")       # one note can't be a triad
    expect(focus.locator("[data-q=next]")).to_be_visible()


def test_drawn_targets_and_theory_figures(app_page):
    onboarded(app_page)
    _fake_listener(app_page, {"award": {"passed": False, "need": 80}, "summary": {"score": 40}})
    go(app_page, "lesson/sharps-flats")
    expect(app_page.locator(".lesson-figure svg.piano")).to_be_visible()
    expect(app_page.locator(".lesson-figure svg.piano")).to_contain_text("C♯")
    app_page.locator('.exercise[data-id="naturals-play"] [data-act=go]').click()
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator(".drawn-list li")).to_have_count(5)
    expect(focus.locator(".f-prompt")).to_contain_text("on string")
    focus.locator("[data-f=go]").click()                                     # stop → the answers are revealed
    expect(focus.locator(".drawn-list li").first).to_contain_text("fret")
    app_page.keyboard.press("Escape")
    go(app_page, "lesson/major-scale")
    expect(app_page.locator('.exercise[data-id="c-one-string"] pre.tab')).to_contain_text("A|-3")
    go(app_page, "lesson/drop2")
    expect(app_page.locator('.exercise[data-id="drop2-top"] .ex-shapes .mini-chord')).to_have_count(3)


def test_tuning_and_left_handed(app_page):
    onboarded(app_page)
    go(app_page, "settings")
    expect(app_page.locator("#iTuning option")).to_have_count(10)
    app_page.locator("#iTuning").select_option("drop_d")
    expect(app_page.locator("#iStatus")).to_contain_text("Instrument saved")
    go(app_page, "tuner")
    expect(app_page.locator("#tStrings")).to_contain_text("D2")
    go(app_page, "settings")
    app_page.locator("#iTuning").select_option("seven_string")
    app_page.locator("#iLefty").check()
    expect(app_page.locator("#iStatus")).to_contain_text("Instrument saved")
    app_page.reload()
    go(app_page, "tools?tab=fretboard")
    expect(app_page.locator("#fbNeck svg.fb")).to_have_attribute("viewBox", "0 0 1000 256")   # 7 strings
    go(app_page, "chords")
    expect(app_page.locator(".callout", has_text="standard tuning")).to_be_visible()
    label = app_page.locator(".chord-card").first.locator("svg text").last
    expect(label).to_have_text("E  B  G  D  A  E")                                      # mirrored


def test_fretboard_explorer_and_chord_finder(app_page):
    onboarded(app_page)
    go(app_page, "tools?tab=fretboard")
    app_page.locator("#root").select_option("Gb")
    app_page.locator("#scale").select_option("major")
    expect(app_page.locator("#fbNotes")).to_contain_text("Cb (4)")              # spelled from the key
    app_page.locator("#labels").select_option("degree")
    expect(app_page.locator("#fbNeck .fb-txt.root").first).to_have_text("1")
    app_page.locator("#window").select_option("2")                            # frets 2–5
    expect(app_page.locator("#fbNeck .fb-pos")).to_have_count(24)

    go(app_page, "tools?tab=finder")
    expect(app_page.locator("#cfTones")).to_contain_text("Cmaj7: C (1) · E (3) · G (5) · B (7)")
    expect(app_page.locator("#cfGrid .cf-card").first).to_be_visible()
    app_page.locator("#cfQ").select_option("maj")
    expect(app_page.locator("#cfGrid")).to_contain_text("need a chord with a 7th")   # drop 2 of a triad

    app_page.locator("#cfMode button", has_text="Name a chord").click()
    for s, f in ((5, 3), (4, 2), (3, 0)):                                      # C E G
        app_page.locator(f'#cfNeck .fb-pos[data-s="{s}"][data-f="{f}"]').click()
    expect(app_page.locator("#cfNames")).to_contain_text("C")
    app_page.locator('#cfNeck .fb-pos[data-s="5"][data-f="2"]').click()          # B on the same string replaces the C
    expect(app_page.locator("#cfNeck .fb-dot.sel")).to_have_count(3)
    expect(app_page.locator("#cfNames")).to_contain_text("Em/B")

    app_page.locator("#cfMode button", has_text="Voice-lead").click()
    expect(app_page.locator("#cfLGrid .cf-card")).to_have_count(4)
    app_page.locator("#cfProg").fill("Dm7")
    app_page.locator("#cfForm button[type=submit]").click()
    expect(app_page.locator("#cfErr")).to_contain_text("2 to 16 chords")
    expect(app_page.locator("#cfProg")).to_have_value("Dm7")                    # what you typed stays


def test_phone_layout_and_install_manifest(page, server_url):
    import json
    import urllib.request
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(server_url + "/static/index.html")
    page.evaluate("localStorage.setItem('guitarr.onboarded', '1')")
    page.goto(server_url + "/#/home")
    expect(page.locator("#tabbar")).to_be_visible()
    expect(page.locator("#nav")).to_be_hidden()
    page.locator("#navToggle").click()
    expect(page.locator("#nav")).to_be_visible()
    page.locator("#nav a[data-route=plan]").click()
    expect(page).to_have_url(re.compile("#/plan"))
    expect(page.locator("#nav")).to_be_hidden()
    page.locator("#tabbar a[data-route=course]").click()
    expect(page.locator("#tabbar a[data-route=course]")).to_have_class(re.compile("active"))
    expect(page.locator(".lesson").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    m = json.load(urllib.request.urlopen(server_url + "/static/manifest.json"))
    assert m["display"] == "standalone" and {"192x192", "512x512"} <= {i["sizes"] for i in m["icons"]}
    for icon in m["icons"]:
        assert urllib.request.urlopen(server_url + icon["src"]).status == 200


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_accessibility_audit(browser, server_url, scheme):
    """axe-core finds no violations on the main pages, in both themes."""
    axe_mod = pytest.importorskip("axe_playwright_python.sync_playwright")
    page = browser.new_page(color_scheme=scheme, viewport={"width": 1280, "height": 900})
    page.goto(server_url + "/static/index.html")
    page.evaluate("localStorage.setItem('guitarr.onboarded', '1')")
    axe = axe_mod.Axe()
    problems = []
    for route in ["home", "plan", "course", "course/styles", "course/metal", "lesson/strings", "lesson/first-change", "chords", "practice", "charts", "rig", "rig/gear", "rig/gear/guitar", "rig/gear/pedals", "rig/gear/cab", "rig/tools", "tuner",
                  "tools", "tools?tab=drill", "tools?tab=fretboard", "tools?tab=improv", "tools?tab=neck", "tools?tab=slow",
                  "theory", "theory/play/intervals", "theory/play/chords", "theory/play/caged",
                  "library", "setlists", "chart/new", "report", "analyze", "history", "settings", "ear", "trash", "sheet/chart/06-blues-in-a", "setup"]:
        page.goto(f"{server_url}/#/{route}")
        page.locator("h1:visible").first.wait_for()
        page.wait_for_timeout(500)
        for v in axe.run(page).response["violations"]:
            problems.append(f"{route}: {v['id']} ({len(v['nodes'])}) {v['nodes'][0]['target']}")
    page.close()
    assert not problems, "\n".join(problems)


def test_signal_check_walkthrough(app_page):
    """The whole guided check, fed by the demo take instead of a guitar."""
    import json
    import urllib.request
    onboarded(app_page)
    take = json.load(urllib.request.urlopen(urllib.request.Request(app_page.base + "/api/demo", method="POST")))["take"]
    go(app_page, f"signal?simulate={take}")
    expect(app_page.locator("#sgSource")).to_contain_text("demo-take")
    app_page.locator("#sgRec").click()                                   # silence (the take plays: not silent)
    expect(app_page.locator(".sg-result")).to_be_visible(timeout=15000)
    app_page.get_by_role("button", name="Continue").click()
    expect(app_page.locator(".checklist li")).to_have_count(6)
    app_page.get_by_role("button", name="Continue").click()
    expect(app_page.locator("#sgCoach")).to_be_visible()
    app_page.locator("#sgRec").click()                                   # strum level
    expect(app_page.locator(".sg-result")).to_be_visible(timeout=15000)
    app_page.locator("[data-go=notes]").click()
    app_page.locator("#sgRec").click()                                   # notes (14 s)
    expect(app_page.locator(".sg-result")).to_contain_text("Best settings", timeout=30000)
    app_page.locator("[data-go=listen]").click()
    expect(app_page.locator("[data-play=notes]")).to_be_visible()
    app_page.locator("[data-go=done]").click()
    app_page.locator("#sgSave").click()
    expect(app_page).to_have_url(re.compile("#/practice"))
    cfg = json.load(urllib.request.urlopen(app_page.base + "/api/config"))["audio"]
    assert cfg["gate_db"] is not None and cfg["sensitivity"] is not None


def test_lesson_steps_glossary_guidance_and_review_link(app_page):
    onboarded(app_page)
    go(app_page, "lesson/major-scale")
    steps = app_page.locator(".stepper li")
    expect(steps).to_have_count(5)
    expect(steps.first).to_contain_text("Discover")
    expect(app_page.locator(".meters-row")).to_contain_text("Understood 0 of 1")
    expect(app_page.locator(".meters-row")).to_contain_text("Played 0 of 2")
    term = app_page.locator(".theory button.term").first
    term.click()
    expect(app_page.locator("#termDialog")).to_be_visible()
    app_page.keyboard.press("Escape")
    # a review on the home page opens the exercise straight away, with the guidance choice
    go(app_page, "lesson/major-scale?ex=g-position")
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fTitle")).to_have_text("G major in one position")
    expect(focus.locator("#fGuide button")).to_have_count(3)
    expect(focus.locator(".focus-body pre.tab")).to_be_visible()
    focus.locator('#fGuide button[data-g="2"]').click()                      # no help: no tab, no names
    expect(focus.locator(".focus-body pre.tab")).to_have_count(0)
    expect(focus.locator(".f-now")).to_have_text("?")


def test_level_recap_and_test_out_entry(app_page):
    onboarded(app_page)
    go(app_page, "course")
    expect(app_page.locator(".lv-fold[open]")).to_have_count(1)             # only the level you're in is unfolded
    from guitarr import catalog
    number = next(lv["number"] for lv in catalog.course()["levels"] if lv["id"] == "n8")   # levels get inserted
    app_page.locator(".lv-fold", has_text=f"Level {number} recap").locator(".level-head").click()
    expect(app_page.locator(".lesson", has_text=f"Level {number} recap")).to_be_visible()
    go(app_page, "lesson/recap-n8")
    expect(app_page.locator(".exercise").first).to_contain_text("Name the interval by its frets")
    expect(app_page.locator("#testOut")).to_have_count(0)                   # a recap can't be skipped
    go(app_page, "lesson/intervals")
    app_page.locator("#testOut").click()
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fTitle")).to_have_text("Test out of this lesson")
    focus.locator("[data-f=go]").click()
    expect(focus.locator(".q-count")).to_have_text("Question 1 of 2")


def test_chart_sections_progress(app_page):
    onboarded(app_page)
    go(app_page, "chart/25-song-form-aaba")
    rows = app_page.locator(".sec-row")
    expect(rows).to_have_count(4)
    expect(rows.nth(2)).to_contain_text("bars 17–24")
    rows.nth(2).locator('[data-st="ready"]').click()
    expect(app_page.locator(".mastery")).to_contain_text("25%")
    expect(app_page.locator(".sec-row").nth(2).locator('[data-st="ready"]')).to_have_attribute("aria-pressed", "true")
    expect(app_page.locator(".sec-row").nth(2).locator("a")).to_have_attribute("href", re.compile("from=17&to=24"))


def test_practice_tools_render_and_respond(app_page):
    onboarded(app_page)
    go(app_page, "tools?tab=metronome")
    dot = app_page.locator("#dots .dot").nth(1)
    dot.click()                                                            # normal → silent
    expect(dot).to_have_attribute("aria-label", re.compile("silent"))
    expect(app_page.locator("#subs option")).to_have_count(6)
    go(app_page, "tools?tab=random")
    key = app_page.locator(".rand-field").first
    key.locator("[data-lock]").click()
    expect(app_page.locator(".rand-field").first).to_have_class(re.compile("locked"))
    locked = app_page.locator(".rand-field").first.locator("b").inner_text()
    for _ in range(3):
        app_page.locator("#roll").click()
    expect(app_page.locator(".rand-field").first.locator("b")).to_have_text(locked)   # the locked field stays
    expect(app_page.locator("#randNeck svg.fb")).to_be_visible()
    go(app_page, "tools?tab=rhythm")
    expect(app_page.locator("#rGo")).to_be_visible()
    go(app_page, "tools?tab=strums")
    expect(app_page.locator(".strum-card")).to_have_count(11)
    expect(app_page.locator(".strum-card", has_text="Waltz").first).to_contain_text("3/4")
    go(app_page, "tools?tab=ear&ear=chord_quality")
    app_page.locator("#earGo").click()
    expect(app_page.locator(".q-choice")).to_have_count(6)
    app_page.keyboard.press("1")
    expect(app_page.locator(".q-reveal svg.chord-svg")).to_be_visible()     # the shape of what you heard
    go(app_page, "tools?tab=fretboard")
    app_page.locator("#root").select_option("D")
    app_page.locator("#scale").select_option("dorian")
    app_page.locator("#over").select_option("m7")
    app_page.locator("#labels").select_option("degree")
    expect(app_page.locator("#fbNotes")).to_contain_text("E (9)")
    expect(app_page.locator("#fbNotes")).to_contain_text("B (13)")
    expect(app_page.locator("#fbNeck .fb-dot.mark").first).to_be_visible()


def test_stats_and_time_budget(app_page):
    onboarded(app_page)
    go(app_page, "plan")
    expect(app_page.locator("svg.heatmap rect")).to_have_count(365)
    expect(app_page.locator(".hm-legend")).to_contain_text("60+ min")
    go(app_page, "home")
    app_page.locator('[data-budget="30"]').click()
    expect(app_page.locator('[data-budget="30"]')).to_have_attribute("aria-pressed", "true")
    expect(app_page.locator(".today-plan")).to_contain_text("0:30")
    go(app_page, "chart/new?strum=D.D.D.&time=3/4")
    expect(app_page.locator("#txt")).to_have_value(re.compile(r"strum: D\.D\.D\.\n"))
    expect(app_page.locator("#txt")).to_have_value(re.compile(r"time: 3/4"))


def test_setlist_and_stage(app_page):
    onboarded(app_page)
    go(app_page, "setlists")
    app_page.locator("#newForm button[type=submit]").click()
    expect(app_page.locator("#newErr")).to_contain_text("name")              # the error goes under the field
    app_page.locator("#newName").fill("Gig")
    app_page.locator("#newForm button[type=submit]").click()
    expect(app_page.locator("#openTitle")).to_have_text("Gig")
    app_page.locator("#addChart").select_option("01-em-am")
    expect(app_page.locator(".setlist-item")).to_have_count(1)
    app_page.locator("#addChart").select_option("02-d-a-e")
    expect(app_page.locator(".setlist-item")).to_have_count(2)
    app_page.locator(".setlist-item").nth(1).locator("[data-act=up]").click()
    expect(app_page.locator(".setlist-item").first).to_contain_text("D, A and E")
    app_page.locator(".setlist-item").nth(1).locator("[data-act=remove]").click()
    app_page.locator(".setlist-item").nth(1).locator("[data-no]").click()       # confirm in place: No keeps it
    expect(app_page.locator(".setlist-item")).to_have_count(2)
    app_page.get_by_role("link", name="Start on stage").click()
    expect(app_page.locator(".stage-title")).to_contain_text("D, A and E")
    expect(app_page.locator(".rail")).to_be_hidden()
    expect(app_page.locator(".stage-next")).to_contain_text("First change")
    app_page.keyboard.press("PageDown")                                       # a foot pedal sends PageDown
    expect(app_page.locator(".stage-title")).to_contain_text("First change")
    app_page.keyboard.press("+")
    expect(app_page.locator(".stage-mode")).to_have_attribute("style", re.compile("1.2"))
    app_page.keyboard.press("Escape")
    expect(app_page).to_have_url(re.compile("#/setlists"))


def test_song_page_from_a_guitar_pro_file(app_page):
    import guitarpro
    from guitarpro import models as m

    from guitarr import config
    song = m.Song(tempo=100)
    song.title = "My tune"
    for _ in range(3):
        song.newMeasure()
    song.measureHeaders[0].marker = m.Marker(title="Intro")
    song.measureHeaders[2].marker = m.Marker(title="Chorus")
    voice = song.tracks[0].measures[0].voices[0]                              # a few notes, so Practice can preview it
    for k, (s, f) in enumerate([(6, 0), (5, 2), (4, 2)]):
        b = m.Beat(voice, start=song.tracks[0].measures[0].start + k * 960, status=m.BeatStatus.normal, duration=m.Duration(value=4))
        b.notes.append(m.Note(b, value=f, string=s, type=m.NoteType.normal))
        voice.beats.append(b)
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    guitarpro.write(song, str(config.SONGS_DIR / "mine.gp5"))
    onboarded(app_page)
    go(app_page, "song/mine.gp5")
    expect(app_page.locator("#view h1")).to_have_text("My tune")
    expect(app_page.locator(".status-chips")).to_contain_text("BPM 100")
    expect(app_page.locator(".sec-row")).to_have_count(2)
    app_page.locator(".sec-row").first.locator('[data-st="solid"]').click()
    expect(app_page.locator(".ready-ring")).to_contain_text("38%")
    expect(app_page.locator(".tutorias li")).to_have_count(3)
    app_page.locator("#vidUrl").fill("not a link")
    app_page.locator("#vidForm button").click()
    expect(app_page.locator("#vidErr")).to_contain_text("http")
    expect(app_page.locator("#vidUrl")).to_have_value("not a link")          # what you typed stays


def test_rig_new_pedals_how_it_works_stack_and_recipes(app_page):
    onboarded(app_page)
    go(app_page, "rig")                                                       # the rig stays off: nothing plays
    rig_tab(app_page, "gear", "pedals")
    app_page.locator("[data-add=pedals]").click()
    for name in ["Optical compressor", "Mid-hump drive", "Octave-up fuzz", "Envelope filter", "Rotary speaker", "Ring modulator"]:
        expect(app_page.locator("#fxDialog .pick", has_text=name)).to_be_visible()
    app_page.locator("#fxDialog .pick", has_text="Mid-hump drive").click()
    pedal = app_page.locator("#sec-pedals .pedal.stomp", has_text="Mid-hump drive")
    pedal.locator('[data-act="how"]').click()
    expect(app_page.locator("#fxDialog")).to_contain_text("asymmetric")
    expect(app_page.locator("#fxDialog .clip-plot")).to_have_count(4)          # this pedal + soft/hard/asym
    app_page.keyboard.press("Escape")
    rig_tab(app_page, "gear", "amp")
    app_page.locator(".stack-box summary").click()
    expect(app_page.locator("#stackCurve svg.stack-curve path")).to_be_visible()
    rig_tab(app_page, "tools")
    app_page.locator("#rigMore > summary").click()
    app_page.locator("#capForm button[type=submit]").click()
    expect(app_page.locator("#capErr")).to_contain_text("both recordings")
    go(app_page, "chart/01-em-am")
    app_page.locator(".sec-row .sec-more summary").first.click()
    sel = app_page.locator(".sec-row [data-preset]").first
    sel.select_option("factory:blues_crunch")
    expect(app_page.locator(".sec-row .recipe-chain").first).to_contain_text("Tweed")
    expect(app_page.locator(".sec-row [data-load]").first).to_be_visible()


def test_new_pedals_render_offline(app_page):
    """Every new pedal builds and passes signal (rendered offline: nothing reaches the speakers)."""
    onboarded(app_page)
    go(app_page, "home")
    out = app_page.evaluate("""async () => {
      const { EFFECTS } = await import('/static/lib/rig/effects.js');
      const ids = ['opto_comp', 'transparent', 'asym_drive', 'octave_fuzz', 'envelope', 'ring_mod', 'rotary', 'harmonic_trem', 'capture'];
      const res = {};
      for (const id of ids) {
        const ctx = new OfflineAudioContext(2, 22050, 44100);
        await ctx.audioWorklet.addModule('/static/lib/rig/worklets.js');
        const params = Object.fromEntries(EFFECTS[id].params.map(p => [p.id, p.def]));
        const fx = EFFECTS[id].build(ctx, params);
        const osc = ctx.createOscillator(); osc.frequency.value = 196;
        const g = ctx.createGain(); g.gain.value = 0.3;
        osc.connect(g).connect(fx.input); fx.output.connect(ctx.destination);
        osc.start();
        const buf = await ctx.startRendering();
        const d = buf.getChannelData(0);
        let peak = 0, finite = true;
        for (const v of d) { if (!Number.isFinite(v)) finite = false; peak = Math.max(peak, Math.abs(v)); }
        res[id] = { peak, finite };
      }
      return res;
    }""")
    for pid, r in out.items():
        assert r["finite"] and r["peak"] > 0.001, (pid, r)


def test_nothing_starts_on_its_own(app_page):
    """Settings and progress come back on reload, but nothing starts listening or playing by itself."""
    onboarded(app_page)
    started = []
    app_page.on("request", lambda r: "/api/live/start" in r.url and started.append(r.url))
    for route in ["rig", "lesson/major-scale?ex=g-position", "stage?chart=01-em-am", "tools?tab=metronome", "home"]:
        go(app_page, route)
        app_page.wait_for_timeout(400)
        app_page.reload()
        app_page.wait_for_timeout(400)
    assert started == []
    go(app_page, "rig")
    expect(app_page.locator("#rigPower")).to_have_attribute("aria-pressed", "false")


def test_dock_keys_course_peek_and_sources(app_page):
    onboarded(app_page)
    go(app_page, "home")
    app_page.locator("#dockToggle").click()
    expect(app_page.locator("body")).to_have_class(re.compile("nav-dock"))
    app_page.reload()
    expect(app_page.locator("body")).to_have_class(re.compile("nav-dock"))     # remembered in this browser
    app_page.locator("#dockToggle").click()
    app_page.keyboard.press("?")
    expect(app_page.locator("#keysDialog")).to_contain_text("Stage mode")
    app_page.keyboard.press("Escape")
    go(app_page, "course")
    row = app_page.locator(".lesson-row").first
    row.locator("summary").click()
    expect(row.locator(".lesson-peek")).to_contain_text("Play the 6 open strings")
    expect(app_page).to_have_url(re.compile("#/course"))                       # opened in place
    go(app_page, "settings")
    expect(app_page.locator("#sSources")).to_contain_text("Data folder")
    expect(app_page.locator("#sSources")).to_contain_text("default")


def test_practice_states_and_next_step(app_page):
    onboarded(app_page)
    _fake_listener(app_page, {"award": {"passed": True, "need": 80, "xp": 15, "next": {"code": "less_help", "params": {"level": 1}}},
                              "summary": {"score": 92}})
    go(app_page, "lesson/major-scale?ex=g-position")
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fState")).to_have_text("ready")
    app_page.keyboard.press(" ")
    expect(focus.locator("#fState")).to_have_text("playing")
    app_page.keyboard.press(" ")
    expect(focus.locator("#fState")).to_have_text("feedback")
    expect(focus.locator(".f-next")).to_contain_text("less help")
    focus.locator(".f-next button").click()
    expect(focus.locator('#fGuide button[data-g="1"]')).to_have_attribute("aria-pressed", "true")


def test_tab_order_follows_the_setting(app_page):
    """The 6th string is the top line by default; switching in Settings flips every tab and the fretboard."""
    onboarded(app_page)
    go(app_page, "lesson/reading-tab")
    tab = app_page.locator("pre.tab").first
    expect(tab).to_be_visible()
    assert tab.inner_text().splitlines()[0].startswith("E|")
    assert tab.inner_text().splitlines()[-1].startswith("e|")
    go(app_page, "settings")
    app_page.locator("#iTabOrder").select_option("high")
    expect(app_page.locator("#iStatus")).to_contain_text("saved")
    go(app_page, "lesson/reading-tab")
    lines = app_page.locator("pre.tab").first.inner_text().splitlines()
    assert lines[0].startswith("e|") and lines[-1].startswith("E|")
    assert "6:0" not in lines[0]
    assert lines[-1].startswith("E|-0")                        # the lick starts on the open 6th string, now at the bottom


def test_chart_practice_shows_bars_and_what_each_mode_expects(app_page):
    """A chart's columns are bars: the hint says how many beats, and what Wait and Tempo expect."""
    onboarded(app_page)
    go(app_page, "practice?chart=01-em-am")
    hint = app_page.locator("#laneHint")
    app_page.locator('#pMode button[data-mode="wait"]').click()
    expect(hint).to_contain_text("one bar of 4 beats")
    expect(hint).to_contain_text("choose With the metronome")
    app_page.locator('#pMode button[data-mode="tempo"]').click()
    expect(hint).to_contain_text("↓ ↓ ↓ ↓")
    app_page.locator("#pChartClear").click()
    expect(hint).to_be_hidden()


def test_listen_to_the_take_with_the_metronome(app_page):
    onboarded(app_page)
    _fake_listener(app_page, {"award": {"passed": False, "need": 80}, "summary": {"score": 60},
                              "take": "/x/takes/take-1.wav", "take_info": {"click": True, "bpm": 59.5, "final_bpm": 59.5}})
    app_page.route("**/takes/**", lambda r: r.fulfill(status=200, content_type="audio/wav", body=b""))
    go(app_page, "lesson/major-scale?ex=g-position")
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fState")).to_have_text("ready")
    app_page.keyboard.press(" ")
    expect(focus.locator("#fState")).to_have_text("playing")
    app_page.keyboard.press(" ")
    player = focus.locator(".take-player")
    expect(player).to_contain_text("With the metronome")
    expect(player).to_contain_text("♩ = 59.5")
    audio = player.locator("audio")
    assert audio.get_attribute("src").endswith("take-1.wav?click=1")
    player.locator("[data-take-click]").uncheck()
    expect(audio).to_have_attribute("src", re.compile(r"take-1\.wav$"))


def test_input_meter_has_green_yellow_and_red_zones(app_page):
    onboarded(app_page)
    go(app_page, "settings")
    meter = app_page.locator("#sMeter")
    for kind in ("ok", "warn", "err"):
        expect(meter.locator(f".lv-zones:not(.lit) .lv-zone.{kind}").first).to_be_attached()
    box = app_page.locator("#sMeterBox")
    expect(box).to_contain_text("stay here")
    expect(box).to_contain_text("don't get here")
    for db, cls, word in [(-20, "z-ok", "good"), (-7, "z-warn", "warning"), (-2, "z-err", "too loud")]:
        app_page.evaluate("async db => (await import('/static/lib/input.js')).setMeter(document.querySelector('#sMeter'), db)", db)
        expect(meter).to_have_class(re.compile(cls))
        expect(box.locator("[data-lv-now]")).to_contain_text(word)
    expect(meter.locator(".lv-peak")).to_have_class(re.compile("err"))      # the hit that touched the red stays marked


def test_latency_status_and_take_timing_verdict(app_page):
    """Settings say how the latency was measured and warn about the setup; a take says if the offset looks like you."""
    import json
    onboarded(app_page)
    app_page.route("**/api/latency", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({
        "applied_ms": -13.3, "method": "play", "input": "Volt 2", "output": "MacBook Pro Speakers", "tendency_ms": None,
        "warnings": [{"code": "two_devices", "params": {"input": "Volt 2", "output": "MacBook Pro Speakers"}},
                     {"code": "negative", "params": {"ms": -13.3}}]})))
    go(app_page, "settings")
    box = app_page.locator("#latStatus")
    expect(box).to_contain_text("Correction applied: -13 ms")
    expect(box).to_contain_text("it includes your own habit")
    expect(box).to_contain_text("two clocks")
    app_page.locator("#latHow > summary").click()
    expect(app_page.locator("#cLoop")).to_be_visible()
    verdict = {"code": "steady_system", "params": {"ms": 140, "signed_ms": -140, "spread": 22, "n": 8, "dir": "early", "measured": "play"}}
    _fake_listener(app_page, {"award": {"passed": False, "need": 80}, "summary": {"score": 60, "timing_verdict": verdict}})
    go(app_page, "lesson/major-scale?ex=g-position")
    focus = app_page.locator("dialog.ex-focus")
    expect(focus.locator("#fState")).to_have_text("ready")
    expect(focus.locator("#fLat")).to_contain_text("corrected by -13 ms of latency (measured by playing)")
    app_page.keyboard.press(" ")
    expect(focus.locator("#fState")).to_have_text("playing")
    app_page.keyboard.press(" ")
    v = focus.locator(".timing-verdict")
    expect(v).to_contain_text("140 ms ahead of the click every time")
    expect(v.locator("a[href='#/settings']")).to_be_visible()


def test_cable_measurement_guide(app_page):
    import json
    onboarded(app_page)
    app_page.route("**/api/latency", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({
        "applied_ms": None, "method": None, "current_input": "Interface X", "current_output": "Laptop Speakers",
        "tendency_ms": None, "warnings": []})))
    go(app_page, "settings")
    help_ = app_page.locator("#cableHelp")
    app_page.locator("#latHow > summary").click()
    help_.locator("summary").click()
    expect(help_.locator(".cable-diagram svg")).to_be_visible()
    expect(help_).to_contain_text("direct monitoring off")
    expect(help_.locator("#cableNow")).to_contain_text("plays on Laptop Speakers and you record from Interface X")
    expect(help_.locator(".cable-steps li")).to_have_count(6)


def test_chart_guide_shows_the_chords_on_demand(app_page):
    onboarded(app_page)
    go(app_page, "lesson/three-four")
    ex = app_page.locator('.exercise[data-id="waltz-chart"]')
    btn = ex.locator(".g-shapes-btn")
    expect(btn).to_have_text("🎸 See the chords")
    expect(ex.locator(".g-shapes")).to_be_hidden()
    btn.click()
    expect(btn).to_have_attribute("aria-expanded", "true")
    expect(ex.locator(".g-shapes .mini-chord b")).to_have_text(["Am", "Dm", "E7"])   # in order of appearance
    expect(ex.locator(".g-shapes svg.chord-svg")).to_have_count(3)
    expect(ex.locator(".bars-section")).to_have_count(0)        # a single section needs no label
    app_page.reload()                                           # remembered
    expect(app_page.locator('.exercise[data-id="waltz-chart"] .g-shapes .mini-chord')).to_have_count(3)


FAKE_VOICE = """
window.__spoken = [];
class FakeUtterance { constructor(text) { this.text = text; } }
window.SpeechSynthesisUtterance = FakeUtterance;
Object.defineProperty(window, "speechSynthesis", { value: {
  speaking: false, getVoices: () => [{ lang: "en-US", name: "fake" }],
  speak(u) { window.__spoken.push({ text: u.text, lang: u.lang }); },
  cancel() {},
} });
"""


def test_exercise_theory_and_the_optional_metal_course(app_page):
    app_page.add_init_script(FAKE_VOICE)                        # never a real voice through the speakers
    onboarded(app_page)
    go(app_page, "lesson/three-four")
    ex = app_page.locator('.exercise[data-id="waltz-chart"]')
    th = ex.locator(".ex-theory")
    expect(th).to_be_hidden()
    ex.locator("[data-act=theory]").click()                    # 📖 opens a short piece of theory
    expect(th).to_be_visible()
    expect(th).to_contain_text("three beats")
    expect(ex.locator("[data-act=theory]")).to_have_attribute("aria-expanded", "true")
    say = th.locator("[data-speak]")                            # 🔊 reads it aloud (a silent fake voice here)
    say.click()
    expect(say).to_have_attribute("aria-pressed", "true")
    spoken = app_page.evaluate("window.__spoken")
    assert "three beats" in spoken[-1]["text"] and "🔊" not in spoken[-1]["text"]
    say.click()                                                 # again: stops
    expect(say).to_have_attribute("aria-pressed", "false")
    go(app_page, "course")                                      # the styles are apart from the main course
    levels = app_page.locator("section.level")
    expect(levels.first).to_be_visible()
    expect(app_page.locator("section.level.optional")).to_have_count(0)
    app_page.locator(".play-tabs").get_by_role("link", name="Styles").click()
    expect(app_page.locator(".style-grid .tool-card")).to_have_count(10)
    expect(app_page.locator(".style-grid .tool-card").first).to_contain_text("Beginner")       # easiest first
    expect(app_page.locator('.style-grid a[href="#/course/metal"]')).to_contain_text("Medium to Hard")
    app_page.locator('.style-grid a[href="#/course/metal"]').click()
    expect(app_page.get_by_role("heading", name="Metal", exact=True)).to_be_visible()
    expect(levels).to_have_count(3)                             # only this style's levels, the first one open
    expect(levels.first.locator(".lvl-num")).to_have_text("M1")
    expect(levels.nth(2).locator(".difficulty")).to_contain_text("Hard")
    expect(app_page.locator("#view a.callout")).to_have_attribute("href", "#/lesson/metal-chug")
    go(app_page, "lesson/metal-chug")
    expect(app_page.locator(".lesson-head small")).to_contain_text("M1")
    expect(app_page.locator('.exercise[data-id="gallop"] [data-act=theory]')).to_be_visible()
    app_page.get_by_role("link", name="← Metal").click()        # back to the style, not to the whole course
    expect(levels).to_have_count(3)
    go(app_page, "lesson/andalusian-cadence")
    expect(app_page.locator(".lesson-head small")).to_contain_text("F1")


def test_rig_artist_tones(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    row = app_page.locator("#artistSounds .quick:not([hidden])")
    expect(row).to_have_count(375)
    shown = app_page.locator("#artistSounds .quick-wrap:not(.extra)")
    expect(shown).to_have_count(12)                                              # a few to start with
    app_page.locator("#artistMore").click()
    expect(shown).to_have_count(375)
    app_page.locator('.artist-styles button[data-style="acoustic"]').click()     # filter by style
    expect(row).to_have_count(11)
    app_page.locator('.artist-styles button[data-style="world"]').click()
    expect(row).to_have_count(11)
    expect(app_page.locator('#artistSounds .quick[data-id="ali_farka_toure"]')).to_be_visible()
    app_page.locator('.artist-styles button[data-style="classical"]').click()
    expect(row).to_have_count(10)
    expect(app_page.locator('#artistSounds .quick[data-id="segovia_classical"]')).to_be_visible()
    app_page.locator('.artist-styles button[data-style="flamenco"]').click()
    expect(row).to_have_count(10)
    app_page.locator('.artist-styles button[data-style="tango"]').click()
    expect(row).to_have_count(10)
    expect(app_page.locator('#artistSounds .quick[data-id="roberto_grela"]')).to_contain_text("Grela")
    app_page.locator('.artist-styles button[data-style="all"]').click()
    gilmour = app_page.locator('#artistSounds .quick[data-id="gilmour_lead"]')
    expect(gilmour).to_contain_text("Gilmour")
    gilmour.click()
    expect(gilmour).to_contain_text("active")
    expect(app_page.locator("#rigPreset")).to_have_value("factory:gilmour_lead")
    expect(app_page.locator("#sec-pedals .pedal[data-uid]")).to_have_count(2)      # compressor + fuzz


def test_rig_preset_search(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    search = app_page.locator("#presetSearch")
    visible = app_page.locator("#rigQuick .quick[data-q]:not([hidden])")
    search.fill("pink floyd")                                   # by band
    expect(visible).to_have_count(3)                            # Gilmour's lead, clean and acoustic setups
    expect(visible.first).to_contain_text("Gilmour")
    search.fill("grunge")                                       # by genre
    expect(app_page.locator('#artistSounds .quick[data-id="cobain_grunge"]')).to_be_visible()
    expect(app_page.locator('#artistSounds .quick[data-id="segovia_classical"]')).to_be_hidden()
    search.fill("keb mo")                                       # by name, without the apostrophes
    expect(visible).to_have_count(1)
    search.fill("andres")                                       # without the accent
    expect(app_page.locator('#artistSounds .quick[data-id="segovia_classical"]')).to_be_visible()
    search.fill("chicago slide")                                # every word must match
    expect(visible).to_have_count(2)                            # Elmore James and Muddy Waters
    expect(app_page.locator('#artistSounds .quick[data-id="muddy_waters"]')).to_be_visible()
    expect(app_page.locator('#artistSounds .quick[data-id="elmore_james"]')).to_be_visible()
    search.fill("argentine rock")                               # by genre ("rock nacional" in Spanish)
    expect(app_page.locator('#artistSounds .quick[data-id="cerati_soda"]')).to_be_visible()
    search.fill("redonditos")                                   # by band
    expect(visible).to_have_count(1)
    search.fill("surf")                                         # factory sounds too
    expect(app_page.locator('.quick[data-id="surf"]')).to_be_visible()
    search.fill("acdc")                                         # AC/DC: Angus and Malcolm
    expect(visible).to_have_count(2)
    search.fill("jimmy henrix")                                 # typos still find it
    expect(app_page.locator('#artistSounds .quick[data-id="hendrix_vibe"]')).to_be_visible()
    expect(app_page.locator("#searchCount")).to_contain_text("close spellings")
    search.fill("redonditos de ricotta")
    expect(visible).to_have_count(1)
    search.fill("page")                                         # an exact match doesn't bring look-alikes
    expect(app_page.locator("#searchCount")).not_to_contain_text("close spellings")
    search.fill("j")                                            # one letter: names that start with it come first
    artists = app_page.locator("#artistSounds .quick[data-q]:not([hidden])")
    names = artists.locator("b").all_inner_texts()
    first = [n for n in names if n.startswith("J")]
    assert first and names[:len(first)] == first, names        # every "J…" name before a jazz match
    assert app_page.locator("#quickBody.searching").count() == 1   # results wrap, all in view
    search.press("Enter")                                       # Enter loads the top result
    active = app_page.locator("#rigQuick .quick.on[data-q] b")
    expect(active).to_have_text(re.compile("^J"))
    search.press("Escape")                                      # Escape clears the search
    expect(search).to_have_value("")
    expect(app_page.get_by_label("Search sounds")).to_be_visible()   # a visible label, not just a placeholder
    clear = app_page.locator("#searchClear")
    expect(clear).to_be_hidden()
    app_page.locator("body").click(position={"x": 5, "y": 5})
    app_page.keyboard.press("/")                                # "/" jumps to the search
    expect(search).to_be_focused()
    search.fill("tango")
    expect(clear).to_be_visible()                               # ✕ clears it
    clear.click()
    expect(search).to_have_value("")
    expect(clear).to_be_hidden()
    search.fill("ghalager")                                     # typed by ear: sounds like Gallagher
    expect(app_page.locator('#artistSounds .quick[data-id="gallagher_wall"]')).to_be_visible()
    search.fill("jendrix")
    expect(app_page.locator('#artistSounds .quick[data-id="hendrix_vibe"]')).to_be_visible()
    search.fill("liam gallagher")                               # other names: Oasis's singer finds the Oasis sound
    expect(visible).to_have_count(1)
    expect(visible.first).to_contain_text("Noel Gallagher")
    expect(visible.first.locator(".quick-why")).to_have_text("Liam Gallagher · Oasis")   # and says why it's there
    search.fill("gilmour")                                      # a match on the name needs no explanation
    expect(app_page.locator("#artistSounds .quick-why:not([hidden])")).to_have_count(0)
    search.fill("frusciante")                                   # several setups for one player
    expect(visible).to_have_count(3)
    search.fill("nile rodgers")                                 # the newer artist tones
    expect(visible.first).to_contain_text("Nile Rodgers")
    search.fill("qwxrt gibons")                                 # nothing: the closest names, one click each
    hint = app_page.locator("#searchNone [data-suggest]")
    expect(hint.first).to_be_visible()
    app_page.locator('#searchNone [data-suggest="Billy Gibbons"]').click()
    expect(search).to_have_value("Billy Gibbons")
    expect(app_page.locator('#artistSounds .quick[data-id="billy_gibbons"]')).to_be_visible()
    search.fill("zzzz")
    expect(app_page.locator("#searchNone")).to_be_visible()
    search.fill("")
    expect(app_page.locator("#searchNone")).to_be_hidden()
    expect(app_page.locator("#mySave")).to_be_visible()


def test_rig_favorite_sounds(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    star = app_page.locator('#artistSounds .quick-fav[data-fav="gilmour_lead"]')
    expect(star).to_have_attribute("aria-pressed", "false")
    star.click()
    fav = app_page.locator("#favSounds .quick[data-id]")
    expect(fav).to_have_count(1)
    expect(fav.first).to_contain_text("Gilmour")
    expect(app_page.locator('#artistSounds .quick-fav[data-fav="gilmour_lead"]')).to_have_attribute("aria-pressed", "true")
    opts = app_page.locator("#rigPreset optgroup").first          # first in the sound menu too
    expect(opts).to_have_attribute("label", re.compile("Favorites"))
    app_page.reload()                                             # kept on the server
    expect(app_page.locator("#favSounds .quick[data-id]")).to_have_count(1)
    app_page.locator("#presetSearch").fill("gilmour")              # a search shows each sound once
    expect(app_page.locator("#favGroup")).to_be_hidden()
    expect(app_page.locator("#searchCount")).to_contain_text("3")
    app_page.locator("#presetSearch").fill("")
    app_page.locator('#favSounds .quick-fav[data-fav="gilmour_lead"]').click()
    expect(app_page.locator("#favGroup")).to_have_count(0)


def test_lesson_warns_when_latency_was_never_measured(app_page):
    import json
    onboarded(app_page)
    app_page.route("**/api/latency", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({
        "applied_ms": None, "method": None, "warnings": [{"code": "never_measured", "params": {}}]})))
    _fake_listener(app_page)
    go(app_page, "lesson/major-scale?ex=g-position")
    lat = app_page.locator("dialog.ex-focus #fLat")
    expect(lat).to_contain_text("never measured")
    expect(lat.locator("a[href='#/settings']")).to_be_visible()


def test_rig_delay_follows_the_tempo(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    ms = app_page.evaluate("""async () => { const { delayMs } = await import('/static/lib/rig/effects.js');
        return [delayMs({ time: 300 }), delayMs({ sync: 'e_dot', bpm: 120 }), delayMs({ sync: 'q', bpm: 90 }), delayMs({ sync: 'e', bpm: 100 })]; }""")
    assert [round(x) for x in ms] == [300, 375, 667, 300]
    app_page.locator('#artistSounds .quick[data-id="the_edge"]').click()      # power stays off: no sound
    delay = app_page.locator(".shape-board .pedal.stomp", has=app_page.locator(".stomp-plate", has_text="Delay"))
    expect(delay.locator('.seg button[data-o="e_dot"]')).to_have_class(re.compile("active"))
    tap = delay.locator(".tap-tempo")
    for _ in range(4):
        tap.click()
        app_page.wait_for_timeout(400)                                       # ≈ 150 bpm
    bpm = app_page.evaluate("""async () => { const { rig } = await import('/static/lib/rig/engine.js');
        return [...rig.state.pedals, ...rig.state.post].find(e => e.type === 'delay').params.bpm; }""")
    assert 120 <= bpm <= 170


def test_lesson_suggests_a_rig_sound(app_page):
    onboarded(app_page)
    go(app_page, "lesson/metal-chug")
    tone = app_page.locator("#lessonTone")
    expect(tone).to_contain_text("Modern metal")
    tone.locator("[data-tone-load]").click()                  # loads it; the rig stays off (no sound)
    expect(tone).to_contain_text("in use")
    cur = app_page.evaluate("async () => { const { rig } = await import('/static/lib/rig/engine.js'); return [rig.preset.id, rig.running]; }")
    assert cur == ["modern_metal", False]


@pytest.mark.parametrize("lang,ask,blank", [("en", "Which word is missing?", "＿＿＿"), ("es", "¿Qué palabra falta?", "＿＿＿")])
def test_recap_asks_what_the_theory_notes_said(app_page, lang, ask, blank):
    onboarded(app_page)
    app_page.evaluate(f"localStorage.setItem('guitarr.lang', '{lang}')")
    go(app_page, "lesson/recap-n6?ex=theory-check")
    focus = app_page.locator("dialog.ex-focus")
    focus.locator("[data-f=go]").click()
    prompt = focus.locator(".q-prompt")
    expect(prompt).to_contain_text(ask)
    expect(prompt).to_contain_text(blank)
    expect(focus.locator(".quiz button.choice, .quiz [data-choice], .quiz .q-choices button")).to_have_count(4)


def test_looper_can_wait_for_the_first_note(app_page):
    onboarded(app_page)
    go(app_page, "rig")
    auto = app_page.locator("#lpAuto")
    rig_tab(app_page, "tools")
    expect(auto).not_to_be_checked()
    auto.check()
    app_page.reload()
    expect(app_page.locator("#lpAuto")).to_be_checked()
    # The looper itself, rendered offline (no sound): 0.5 s of quiet hiss, then a note from 0.5 s on.
    r = app_page.evaluate("""async () => {
        const sr = 48000, c = new OfflineAudioContext(2, sr * 1.5, sr);
        await c.audioWorklet.addModule('/static/lib/rig/worklets.js');
        const buf = c.createBuffer(1, sr * 1.5, sr), x = buf.getChannelData(0);
        for (let i = 0; i < x.length; i++) x[i] = i < sr / 2 ? 0.004 * Math.sin(i) : 0.3 * Math.sin(2 * Math.PI * 220 * i / sr);
        const src = c.createBufferSource(); src.buffer = buf;
        const lp = new AudioWorkletNode(c, 'rig-looper', { outputChannelCount: [2], processorOptions: { seconds: 5 } });
        const seen = []; let len = 0;
        lp.port.onmessage = e => { seen.push(e.data.state); len = e.data.len; };
        src.connect(lp).connect(c.destination); src.start();
        c.suspend(0.01).then(() => { lp.port.postMessage('arm'); c.resume(); });
        c.suspend(1.4).then(() => { lp.port.postMessage('rec'); c.resume(); });   // close the loop
        await c.startRendering();
        await new Promise(r => setTimeout(r, 50));
        const last = seen.length ? seen[seen.length - 1] : null;
        return { armed: seen.includes('armed'), recorded: seen.includes('recording'), last, len };
    }""")
    assert r["armed"] and r["recorded"] and r["last"] == "playing"
    assert 0.85 < r["len"] < 1.0          # from the note (0.5 s, plus 50 ms kept before it) to 1.4 s, not the hiss


def test_slow_down_player_sets_a_loop(app_page, tmp_path):
    import numpy as np
    import soundfile as sf

    wav = tmp_path / "song.wav"
    sf.write(wav, (0.1 * np.sin(np.arange(8000 * 6) / 8000 * 2 * np.pi * 220)).astype(np.float32), 8000)
    onboarded(app_page)
    go(app_page, "tools?tab=slow")
    app_page.locator("#slowFile").set_input_files(str(wav))
    app_page.wait_for_function("document.querySelector('#slowAudio').duration > 5")
    expect(app_page.locator("#slowLoop")).to_be_disabled()
    app_page.select_option("#slowSpeed", "0.75")
    app_page.evaluate("document.querySelector('#slowAudio').currentTime = 1")
    app_page.locator("#slowA").click()
    app_page.evaluate("document.querySelector('#slowAudio').currentTime = 3")
    app_page.locator("#slowB").click()
    expect(app_page.locator("#slowAB")).to_have_text("A 0:01.0 · B 0:03.0")
    expect(app_page.locator("#slowLoop")).to_be_checked()
    assert app_page.evaluate("document.querySelector('#slowAudio').currentTime") == 1
    app_page.locator("#slowClear").click()
    expect(app_page.locator("#slowLoop")).to_be_disabled()


def test_improvise_tab_suggests_a_scale_per_backing(app_page):
    onboarded(app_page)
    go(app_page, "tools?tab=improv")
    expect(app_page.locator("#iScale")).to_have_value("blues")
    expect(app_page.locator("#iChords")).to_contain_text("A7 | D7")
    app_page.select_option("#iBacking", "jazz_c")
    expect(app_page.locator("#iKey")).to_have_value("C")
    expect(app_page.locator("#iScale")).to_have_value("major")
    expect(app_page.locator("#iBpm")).to_have_value("100")
    app_page.select_option("#iScale", "follow")
    expect(app_page.locator("#iNeck")).to_contain_text("Each chord brings its own scale")


def test_neck_game_tab(app_page):
    onboarded(app_page)
    go(app_page, "tools?tab=neck")
    expect(app_page.locator("#nBest")).to_have_text("No record here yet.")
    app_page.locator('#nSet button[data-set="all"]').click()
    expect(app_page.locator('#nSet button[data-set="all"]')).to_have_attribute("aria-pressed", "true")
    expect(app_page.locator('#nSet button[data-set="low"]')).to_have_attribute("aria-pressed", "false")


def test_placement_moves_where_the_course_continues(app_page):
    onboarded(app_page)
    go(app_page, "course")
    app_page.locator("#plOpen").click()
    dlg = app_page.locator("dialog.placement")
    expect(dlg).to_contain_text("E minor chord")
    dlg.get_by_role("button", name="Yes, I can").click()
    dlg.get_by_role("button", name="Back").click()
    expect(dlg).to_contain_text("Skill 1 of 12")
    for _ in range(6):
        dlg.get_by_role("button", name="Yes, I can").click()
    dlg.get_by_role("button", name="Not yet").click()
    expect(dlg).to_contain_text("Start at level 7")
    dlg.get_by_role("button", name="Go to the course").click()
    expect(app_page.locator(".placement-line")).to_contain_text("You start at level 7")
    expect(app_page.locator("#view a.callout")).to_have_attribute("href", "#/lesson/barre")
    app_page.locator("#plReset").click()
    expect(app_page.locator(".placement-line")).not_to_contain_text("You start at")


def test_theory_paths_and_playgrounds(app_page):
    onboarded(app_page)
    go(app_page, "theory")
    expect(app_page.locator(".theory-path")).to_have_count(3)
    app_page.locator(".theory-path").nth(0).get_by_role("link", name="Open the playground").click()
    say = app_page.locator("#pgSay")
    expect(say).to_have_text("From C to E: major 3rd (4 frets)")
    app_page.locator('[data-iv="P5"]').click()
    expect(say).to_contain_text("From C to G")
    app_page.locator("#pgFlip").click()
    expect(say).to_have_text("From G to C: perfect 4th (5 frets)")
    app_page.locator('#pgNeck .fb-pos[data-s="6"][data-f="5"]').click()          # two notes on the neck, high one first
    expect(say).to_contain_text("From A")
    app_page.locator('#pgNeck .fb-pos[data-s="6"][data-f="2"]').click()
    expect(say).to_have_text("From F♯ to A: minor 3rd (3 frets)")

    app_page.locator(".play-tabs").get_by_role("link", name="Building chords").click()
    name = app_page.locator("#pgName")
    expect(name).to_have_text("C")
    app_page.locator('#pg_third [data-v="m3"]').click()
    expect(name).to_have_text("Cm")
    expect(app_page.locator('#pg_extra [data-v="M9"]')).to_be_disabled()
    app_page.locator('#pg_seventh [data-v="m7"]').click()
    expect(name).to_have_text("Cm7")
    app_page.locator('#pgRoot [data-v="A"]').click()
    expect(name).to_have_text("Am7")
    expect(app_page.locator("#pgShapes .mini-chord").first).to_be_visible()

    app_page.locator(".play-tabs").get_by_role("link", name="CAGED").click()
    expect(say).to_have_text("G in the E shape")
    app_page.locator("#pgUp").click()
    expect(say).to_have_text("G in the D shape")
    app_page.locator('#pgQ [data-v="min"]').click()
    expect(say).to_have_text("Gm in the Dm shape")

    go(app_page, "lesson/interval-shapes?ex=shapes-low")                         # the note to count from is marked
    app_page.get_by_role("link", name="Try it in the playground").wait_for()


def test_setup_asks_your_level_and_the_words_follow(app_page):
    go(app_page, "setup")
    app_page.get_by_role("button", name="Let's go").click()
    app_page.get_by_role("button", name="ask me a few questions").click()             # the finer way, and back
    app_page.locator("dialog.placement").get_by_role("button", name="Not yet").click()
    app_page.locator("dialog.placement").get_by_role("button", name="Continue").click()
    expect(app_page.get_by_role("heading", name="Where does your guitar come in?")).to_be_visible()
    app_page.locator("#back").click()
    app_page.get_by_role("button", name="I play songs").click()
    expect(app_page.get_by_role("heading", name="Where does your guitar come in?")).to_be_visible()
    onboarded(app_page)
    go(app_page, "practice")
    expect(app_page.locator('[data-i18n="practice.subtitle"]')).to_contain_text("whether it was in time")
    go(app_page, "settings")
    expect(app_page.locator("#wStatus")).to_contain_text("Musicians' words")
    app_page.locator("#wChoice").select_option("1")
    expect(app_page.locator("#wStatus")).to_contain_text("Plain words")
    go(app_page, "practice")
    expect(app_page.locator('[data-i18n="practice.subtitle"]')).to_contain_text("which notes worked")


def test_home_says_when_the_words_change(app_page):
    from guitarr import catalog, progress
    onboarded(app_page)
    go(app_page, "home")
    expect(app_page.locator("#askLevel")).to_be_visible()
    d = progress._read()
    d["lessons"] = [x["id"] for lv in catalog.course()["levels"][:3] for x in lv["lessons"]]
    progress._write(d)
    app_page.reload()
    card = app_page.locator(".new-words")
    expect(card).to_contain_text("BPM")
    card.get_by_role("button", name="Got it").click()
    expect(card).to_have_count(0)
    app_page.reload()
    expect(app_page.locator(".next-step")).to_be_visible()
    expect(card).to_have_count(0)


def test_paste_a_chord_sheet_into_the_chart_editor(app_page):
    onboarded(app_page)
    go(app_page, "chart/new")
    app_page.locator("#pasteBox summary").click()
    app_page.locator("#sheet").fill("[Verse]\nG           D\nHere I am on the road\n")
    app_page.locator("#sheetGo").click()
    expect(app_page.locator("#txt")).to_have_value(re.compile(r"G \| D\n> Here I am \| on the road"))
    expect(app_page.locator("#preview .bar-lyric").first).to_have_text("Here I am")
    app_page.locator("#pasteBox summary").click()
    app_page.locator("#sheet").fill("only words")
    app_page.locator("#sheetGo").click()
    expect(app_page.locator("#sheetErr")).to_contain_text("No chords found")


def test_rig_compare_a_and_b(app_page):
    onboarded(app_page)
    go(app_page, "rig")                            # the rig stays off: nothing is played
    app_page.locator('#rigQuick .quick[data-id="sixties_fuzz"]').click()
    rig_tab(app_page, "tools")
    app_page.locator("#abA").click()
    expect(app_page.locator("#abInfo")).to_contain_text("A: ")
    rig_tab(app_page, "sounds")
    app_page.locator('#rigQuick .quick[data-id="jazz_box"]').click()
    rig_tab(app_page, "tools")
    app_page.locator("#abB").click()
    expect(app_page.locator("#abSwap")).to_be_enabled()
    app_page.locator("#abSwap").click()
    expect(app_page.locator('#rigQuick .quick[data-id="sixties_fuzz"]')).to_contain_text("active")
    expect(app_page.locator("#abA")).to_have_class(re.compile("primary"))
    app_page.locator("#abSwap").click()
    expect(app_page.locator('#rigQuick .quick[data-id="jazz_box"]')).to_contain_text("active")
    app_page.locator("#abClear").click()
    expect(app_page.locator("#abSwap")).to_be_disabled()


def test_a_chart_offers_its_rig_sound(app_page):
    onboarded(app_page)
    go(app_page, "practice?chart=42-tango-am")
    tone = app_page.locator("#pTone")
    expect(tone).to_contain_text("Load it")
    tone.get_by_role("button").click()
    expect(tone).to_contain_text("in use")
    go(app_page, "practice?chart=01-em-am")
    expect(tone).to_be_hidden()


def test_weekly_report_page(app_page):
    onboarded(app_page)
    go(app_page, "plan")
    app_page.get_by_role("link", name="Weekly report").click()
    expect(app_page.get_by_role("heading", name="Your practice week")).to_be_visible()
    expect(app_page.locator(".report-table").first.locator("tr")).to_have_count(8)


def test_import_an_assignment_file(app_page, tmp_path):
    import json

    f = tmp_path / "week.guitarr.json"
    f.write_text(json.dumps(dict(guitarr_assignment=1, name="From my teacher", note="Slow and clean.",
                                 items=[dict(kind="chart", id="01-em-am")])))
    onboarded(app_page)
    go(app_page, "setlists")
    app_page.locator("#assignFile").set_input_files(str(f))
    expect(app_page.locator("#openTitle")).to_have_text("From my teacher")
    expect(app_page.locator(".assign-note")).to_contain_text("Slow and clean.")
    expect(app_page.locator("#assignDl")).to_have_attribute("href", re.compile(r"/assignment\?note=Slow%20and%20clean\."))


def test_search_everything_with_ctrl_k(app_page):
    onboarded(app_page)
    go(app_page, "home")
    expect(app_page.locator(".plan-card")).to_be_visible()
    app_page.keyboard.press("Control+k")
    box = app_page.locator("dialog.palette")
    expect(box).to_be_visible()
    app_page.keyboard.type("tango")
    expect(box.locator("li").first).to_contain_text(re.compile("tango", re.I))
    app_page.keyboard.type(" a minor")
    app_page.keyboard.press("Enter")
    expect(app_page).to_have_url(re.compile(r"#/practice\?chart=42-tango-am"))
    app_page.keyboard.press("Control+k")
    app_page.keyboard.type("liam gallagher")
    expect(box.locator("li").first).to_contain_text("Noel Gallagher")
    app_page.keyboard.press("Enter")
    expect(app_page).to_have_url(re.compile(r"#/rig$"))
    expect(app_page.locator('#rigQuick .quick[data-id="gallagher_wall"]')).to_contain_text("active")


def test_chart_from_a_recording_in_the_editor(app_page, tmp_path):
    import soundfile as sf

    from guitarr import catalog
    from tests.test_learning import SR, synth_strums

    prog = ["G", "D", "Em", "C"] * 2
    chart = dict(id="x", title="x", bpm=90, beats_per_bar=4, capo=0,
                 bars=[dict(chord=c, beats=4, frets=catalog.get_chord(c)["frets"]) for c in prog])
    wav = tmp_path / "jam.wav"
    sf.write(wav, synth_strums(chart, lead=0.5), SR)
    onboarded(app_page)
    go(app_page, "chart/new")
    app_page.locator("#recBox summary").click()
    app_page.locator("#recFile").set_input_files(str(wav))
    expect(app_page.locator("#recMsg")).to_contain_text("A draft with", timeout=20000)
    expect(app_page.locator("#txt")).to_have_value(re.compile(r"G \| D \| Em \| C"))


def test_rig_tone_match_reads_a_recording(app_page, tmp_path):
    import numpy as np
    import soundfile as sf

    wav = tmp_path / "ref.wav"
    t = np.arange(44100 * 2) / 44100
    sf.write(wav, (0.2 * np.sin(2 * np.pi * 110 * t)).astype(np.float32), 44100)     # all lows
    onboarded(app_page)
    go(app_page, "rig")                            # the rig stays off: nothing is played
    app_page.locator("#mFile").set_input_files(str(wav))
    expect(app_page.locator("#mMsg")).to_contain_text("ref.wav", timeout=15000)
    rig_tab(app_page, "tools")
    app_page.locator("#rigMore > summary").click()
    cells = app_page.locator(".match-table tr").nth(1).locator("td")
    assert float(cells.first.inner_text()) > float(cells.last.inner_text()) + 20             # 100 Hz far above 6.4 kHz
    expect(app_page.locator("#mMine")).to_be_disabled()
    gains = app_page.evaluate("""import('/static/lib/rig/tonematch.js').then(m =>
        m.eqFor([0, 0, 0, 0, 0, 6, 12], [0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0]))""")
    assert gains[-1] > gains[0] and all(-12 <= g <= 12 for g in gains)


def _service(pg_url, monkeypatch):
    """Service mode on a fresh database; returns the sign-in links "sent" so far."""
    from guitarr import accounts
    from guitarr.db import migrate
    monkeypatch.setenv("GUITARR_DATABASE_URL", pg_url)
    migrate.migrate(pg_url, log=lambda m: None)
    sent = {}
    monkeypatch.setattr(accounts, "send_link", lambda email, url: sent.__setitem__(email, url))
    return sent


def _sign_in(page, server_url, sent, email, route="practice"):
    page.goto(server_url + "/")
    page.evaluate("""async e => { await fetch('/api/auth/link', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                               body: JSON.stringify({email: e})}); }""", email)
    page.evaluate("""async t => { await fetch('/api/auth/verify', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                                  body: JSON.stringify({token: t})}); }""", sent[email].split("token=")[1])
    page.goto(f"{server_url}/#/{route}")
    page.reload()                                           # the sign-in page is gone: load the app


def test_service_keeps_a_score_in_the_browser(page, server_url, pg_url, monkeypatch, tmp_path, midi_bytes):
    """Web service: an uploaded MIDI stays in IndexedDB; the server holds it in memory and gets it again if lost."""
    from guitarr import private_songs
    sent = _service(pg_url, monkeypatch)
    midi = tmp_path / "mine.mid"
    midi.write_bytes(midi_bytes)
    _sign_in(page, server_url, sent, "kept@example.com")
    page.locator("#pSong option").first.wait_for(state="attached")      # filled: the page is ready
    page.locator(".songUpload").first.set_input_files(str(midi))
    expect(page.locator("#pSong option", has_text="mine.mid (this browser)")).to_have_count(1)
    page.reload()                                           # handed over again when the app opens
    expect(page.locator("#pSong option", has_text="mine.mid (this browser)")).to_have_count(1)
    private_songs.clear()                                   # the server lost it (a restart)
    n = page.evaluate("async () => (await (await import('/static/lib/ui.js')).api('/api/songs/mine.mid/tracks')).length")
    assert n >= 1
    page.base = server_url
    # deleted and brought back: the file waits in this browser, what you added to it in the server's trash
    go(page, "library")
    page.locator("[data-del]").click()
    page.locator("[data-yes]").click()
    expect(page.locator(".lib-row")).to_have_count(0)
    go(page, "trash")
    page.locator("[data-back]").click()
    expect(page.locator("#view .empty")).to_be_visible()
    go(page, "library")
    expect(page.locator(".lib-row")).to_have_count(1)
    # deleted, and another one uploaded with its name: the old one comes back beside it
    page.locator("[data-del]").click()
    page.locator("[data-yes]").click()
    expect(page.locator(".lib-row")).to_have_count(0)
    go(page, "practice")
    midi.write_bytes(midi_bytes + b"\0")
    page.locator(".songUpload").first.set_input_files(str(midi))
    expect(page.locator("#pSong option", has_text="mine.mid (this browser)")).to_have_count(1)
    go(page, "trash")
    page.locator("[data-back]").click()
    expect(page.locator("#view .empty")).to_be_visible()
    go(page, "library")
    expect(page.locator(".lib-row")).to_have_count(2)
    sizes = page.evaluate("""async () => { const db = await new Promise(r => { const q = indexedDB.open('guitarr-songs', 1); q.onsuccess = () => r(q.result); });
        const all = await new Promise(r => { const q = db.transaction('songs').objectStore('songs').getAll(); q.onsuccess = () => r(q.result); });
        return Object.fromEntries(all.map(s => [s.name, s.data.byteLength])); }""")
    assert sizes == {"mine.mid": len(midi_bytes) + 1, "mine (2).mid": len(midi_bytes)}
    # no room left in the browser: it says so instead of waiting for ever
    page.evaluate("""() => { const put = IDBObjectStore.prototype.put;
        IDBObjectStore.prototype.put = function (...a) { const r = put.apply(this, a); this.transaction.abort(); IDBObjectStore.prototype.put = put; return r; }; }""")
    go(page, "practice")
    midi.write_bytes(midi_bytes + b"\0\0")
    page.locator(".songUpload").first.set_input_files(str(midi))
    expect(page.locator("#toast")).to_contain_text("no room left in this browser", timeout=20000)       # after the ones before
    go(page, "library")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "again.mid").write_bytes(midi_bytes)
    (folder / "broken.mid").write_bytes(b"no")
    page.locator("#impFolder").set_input_files(str(folder))
    page.locator("#impGo").click()
    expect(page.locator("#impPanel")).to_contain_text("1 was already here")
    expect(page.locator("#impPanel")).to_contain_text("broken.mid")
    page.goto("about:blank")                                # no more requests once its database is gone


def test_a_teacher_hears_a_shared_take_and_comments_at_a_bar(browser, server_url, pg_url, monkeypatch, tmp_path):
    import numpy as np
    import soundfile as sf
    sent = _service(pg_url, monkeypatch)
    teo, ana = browser.new_page(), browser.new_page()
    _sign_in(teo, server_url, sent, "teo@example.com", "class")
    invite = teo.evaluate("async () => (await (await fetch('/api/class/invite', {method: 'POST'})).json()).code")
    _sign_in(ana, server_url, sent, "ana@example.com", f"class?join={invite}")
    ana.get_by_role("button", name="Join").click()
    wav = tmp_path / "verse.wav"
    sf.write(wav, np.zeros(4800, np.float32), 48000)
    ana.evaluate("""async b => { const fd = new FormData(); fd.append('file', new File([new Uint8Array(b)], 'verse.wav'));
                                 await fetch('/api/takes', {method: 'POST', body: fd}); }""", list(wav.read_bytes()))
    ana.goto(f"{server_url}/#/class")
    ana.get_by_role("button", name="Share a take").click()
    expect(ana.locator(".share-form select option")).to_have_text("verse.wav")
    ana.locator(".share-form [name=note]").fill("is my timing better?")
    ana.get_by_role("button", name="Share", exact=True).click()
    expect(ana.locator(".shared-takes")).to_contain_text("Takes you shared")
    teo.goto(f"{server_url}/#/home")
    teo.goto(f"{server_url}/#/class")
    expect(teo.locator(".shared-takes")).to_contain_text("is my timing better?")
    expect(teo.locator(".shared-takes audio")).to_have_count(1)
    teo.locator(".comment-form [name=bar]").fill("3")
    teo.locator(".comment-form [name=text]").fill("Rushing into the chorus")
    teo.get_by_role("button", name="Send", exact=True).click()
    expect(teo.locator(".take-comments")).to_contain_text("You · bar 3: Rushing into the chorus")
    ana.goto(f"{server_url}/#/home")
    ana.goto(f"{server_url}/#/class")
    expect(ana.locator(".take-comments")).to_contain_text("teo@example.com · bar 3: Rushing into the chorus")
    teo.goto("about:blank")
    ana.goto("about:blank")


def test_rig_built_in_sounds_are_all_different(app_page):
    onboarded(app_page)
    same = app_page.evaluate("""async () => {
      const { ARTISTS, FACTORY, factory } = await import('/static/lib/rig/presets.js');
      const seen = new Map(), same = [];
      for (const id of [...Object.keys(FACTORY), ...Object.keys(ARTISTS)]) {
        const s = factory(id), on = list => list.filter(e => e.on).map(e => [e.type, e.params]);
        const key = JSON.stringify([s.guitar, on(s.pedals), s.amp, s.cab, s.mic, on(s.post)]);
        if (seen.has(key)) same.push([seen.get(key), id]); else seen.set(key, id);
      }
      return same; }""")
    assert same == []


def test_rig_sounds_are_as_loud_as_each_other_with_a_weak_guitar(app_page):
    """A clean amp drops with a weak pickup and a saturated one hardly does: sounds are matched at your level."""
    onboarded(app_page)
    go(app_page, "rig")
    r = app_page.evaluate("""async () => {
      const { rig } = await import('/static/lib/rig/engine.js');
      const { factory } = await import('/static/lib/rig/presets.js');
      const { VirtualGuitar } = await import('/static/lib/rig/synth.js');
      const sleep = ms => new Promise(r => setTimeout(r, ms));
      rig.setLevel('master', -40);
      rig.connectSource = async function () {                 // a guitar 14 dB weaker than the test strum
        this.disconnectSource();
        const g = this.ctx.createGain(); g.gain.value = 0.2; g.connect(this.inTrim);
        this.vg = new VirtualGuitar(this.ctx, g); this.vg.start();
      };
      rig.source.kind = 'input';
      const pick = id => rig.loadState(factory(id), { kind: 'factory', id });
      pick('gilmour_clean');
      await Promise.all([rig.start(), rig.start()]);          // a double click
      for (let i = 0; i < 150 && typeof rig.source.level !== 'number'; i++) await sleep(100);
      const c = rig.ctx, hp = c.createBiquadFilter(), hs = c.createBiquadFilter(), an = c.createAnalyser(), out = {};
      hp.type = 'highpass'; hp.frequency.value = 80;          // heard as the ear does: less low end
      hs.type = 'highshelf'; hs.frequency.value = 1500; hs.gain.value = 4;
      an.fftSize = 4096;
      rig.level.connect(hp).connect(hs).connect(an);
      const buf = new Float32Array(an.fftSize);
      for (const id of ['malcolm_rhythm', 'wah_wah_watson', 'gilmour_clean']) {
        pick(id);
        for (let i = 0; i < 50 && rig.levelPending; i++) await sleep(100);
        await sleep(400);
        let sum = 0, n = 0;
        for (let i = 0; i < 60; i++) { an.getFloatTimeDomainData(buf); for (const v of buf) { sum += v * v; n++; } await sleep(80); }
        out[id] = 10 * Math.log10(sum / n);
      }
      const level = rig.source.level;
      await rig.stop();
      return { level, out }; }""")
    assert -56 < r["level"] < -44, r
    loud = list(r["out"].values())
    assert max(loud) - min(loud) < 5, r                  # 14 dB apart when matched at the strum's level


def test_rig_clipping_curves_and_safe_delays(app_page):
    onboarded(app_page)
    r = app_page.evaluate("""async () => {
      const { biquad, gainNode, shaper } = await import('/static/lib/rig/dsp.js');
      const { EFFECTS } = await import('/static/lib/rig/effects.js');
      const { normalize } = await import('/static/lib/rig/presets.js');
      const run = async (make, x, seconds) => {
        const c = new OfflineAudioContext(1, 48000 * seconds, 48000), src = c.createConstantSource();
        src.offset.value = x;
        make(c, src); src.start(0);
        if (seconds > 1) src.stop(0.05);
        return (await c.startRendering()).getChannelData(0);
      };
      const at = async x => (await run((c, src) => { const s = shaper(c, 'soft', 1); src.connect(s.input); s.output.connect(c.destination); }, x, 0.1))[4000];
      const tail = await run((c, src) => {                    // a tape delay at full feedback: it has to die out
        const m = EFFECTS.delay.build(c, { time: 100, feedback: 10, mix: 10, mode: 'tape' });
        src.connect(m.input); m.output.connect(c.destination);
      }, 0.5, 20);
      const rms = (a, b) => Math.sqrt(tail.slice(a * 48000, b * 48000).reduce((s, v) => s + v * v, 0) / ((b - a) * 48000));
      return { one: await at(1), three: await at(3), early: rms(0, 1), late: rms(18, 19), amp: normalize({ amp: { type: 'gone' } }).amp.type }; }""")
    assert abs(r["one"] - 1) < 0.01 and 1.2 < r["three"] < 1.32, r        # keeps rounding off over 1 instead of cutting there
    assert r["late"] < r["early"] / 10, r
    assert r["amp"] == "crunch"                                            # an unknown amp doesn't break the list of sounds


def test_a_link_opens_its_song_even_after_a_chart(app_page):
    onboarded(app_page)
    go(app_page, "practice")
    app_page.locator("#demoBtn").click()
    expect(app_page.locator("#pSong")).to_have_value("demo-reference.mid")
    chart = app_page.evaluate("async () => (await (await fetch('/api/charts')).json())[0].id")
    go(app_page, f"practice?chart={chart}")
    expect(app_page.locator("#nowWhere")).not_to_contain_text("demo", ignore_case=True)
    go(app_page, "practice?song=demo-reference.mid&from=2&to=3")
    expect(app_page.locator("#pSong")).to_have_value("demo-reference.mid")
    expect(app_page.locator("#nowWhere")).to_contain_text("2")
    assert app_page.evaluate("[document.querySelector('#pStart').value, document.querySelector('#pEnd').value]") == ["2", "3"]


def test_home_starts_with_one_step(app_page):
    """Home says what to do now: one big step, and ticking it moves on to the next one."""
    onboarded(app_page)
    go(app_page, "home")
    step = app_page.locator(".next-step")
    expect(step).to_have_count(1)
    expect(step).to_contain_text("Start here")
    expect(step.get_by_role("heading")).to_have_text("Tune up")
    app_page.locator("[data-tick=tune]").click()
    expect(step.get_by_role("heading")).not_to_have_text("Tune up")
    expect(app_page.locator(".today-steps li.now")).to_have_count(1)


def test_practice_choose_the_guitar_you_hear(app_page):
    onboarded(app_page)
    go(app_page, "practice")
    app_page.locator("#demoBtn").click()
    pick = app_page.locator("#pSound")
    expect(pick.locator("option")).to_have_count(6)
    expect(pick.locator("option").first).to_have_text("As in the file: Steel-string guitar")
    app_page.locator("#bandPlay").click()                                     # headless: no sound comes out
    pick.select_option("distorted")                                           # changes while it plays
    expect(app_page.locator("#bandPlay")).to_contain_text("Pause", timeout=15_000)
    expect(app_page.locator("#tabCanvas")).to_have_attribute("aria-label", re.compile(r"[2-9] of 33"))
    app_page.locator("#bandPlay").click()
    expect(app_page.locator("#bandPlay")).to_contain_text("Hear the song")


def _band_file(path):
    """Two bars of guitar and drums; the bass comes in at bar 3."""
    import mido
    mid = mido.MidiFile(ticks_per_beat=480)
    mid.tracks.append(mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=500000, time=0)]))
    for name, ch, program, pitch, wait in (("Lead", 0, 30, 64, 0), ("Low", 1, 33, 40, 8), ("Kit", 9, 0, 36, 0)):
        tr = mido.MidiTrack([mido.MetaMessage("track_name", name=name, time=0), mido.Message("program_change", channel=ch, program=program, time=0)])
        for i in range(16 - wait):
            tr += [mido.Message("note_on", channel=ch, note=pitch, velocity=100, time=wait * 480 if i == 0 else 80),
                   mido.Message("note_off", channel=ch, note=pitch, time=400)]
        mid.tracks.append(tr)
    mid.save(str(path))


def test_a_midi_file_plays_as_a_band(app_page, tmp_path):
    """Every instrument sounds with its own channel; choosing one shows its tab in the song, without stopping it."""
    _band_file(tmp_path / "trio.mid")
    onboarded(app_page)
    go(app_page, "practice")
    expect(app_page.locator("#demoBtn")).to_be_visible()                      # the page is ready
    app_page.locator("#pEmpty .songUpload").set_input_files(str(tmp_path / "trio.mid"))
    rows = app_page.locator(".band-row")
    expect(rows).to_have_count(3)
    expect(rows.nth(0)).to_contain_text("Distorted guitar")
    expect(rows.nth(2)).to_contain_text("Drums")
    expect(rows.nth(2).locator("[data-pick]")).to_have_count(0)               # drums have no tab
    expect(app_page.locator("#pTrackWrap")).to_be_hidden()
    app_page.locator("#bandPlay").click()                                     # headless: no sound comes out
    expect(app_page.locator("#bandPlay")).to_contain_text("Pause", timeout=15_000)
    rows.nth(1).locator("[data-pick]").click()
    expect(rows.nth(1)).to_have_class(re.compile(r"\bon\b"))
    expect(app_page.locator("#bandPlay")).to_contain_text("Pause")            # the song goes on
    expect(app_page.locator("#nowWhere")).to_contain_text("comes in at bar 3")
    rows.nth(2).locator("[data-mute]").click()
    expect(rows.nth(2)).to_have_class(re.compile("silent"))
    app_page.locator("#bandPlay").click()
    app_page.locator("#bandSeek").fill("0")
    expect(app_page.locator("#bandRest")).to_contain_text("Low rests. It comes in at bar 3")
    app_page.locator("#bandRest button").click()
    expect(app_page.locator("#bandPos")).to_contain_text("Bar 2 of 4")
    levels = app_page.evaluate("""async () => {
      const { Band } = await import('/static/lib/band.js'), sleep = ms => new Promise(r => setTimeout(r, ms));
      const info = await (await fetch('/api/songs/trio.mid/band')).json(), b = new Band('trio.mid', info);
      await b.play();
      const an = b.eng.ctx.createAnalyser(), buf = new Float32Array(an.fftSize), out = {};
      b.eng.out.connect(an);
      const level = async (solo, at) => {
        b.solo = new Set(solo == null ? [] : [solo]); b.mix(); b.seek(at); await sleep(500);
        let s = 0; for (let i = 0; i < 12; i++) { await sleep(40); an.getFloatTimeDomainData(buf); for (const v of buf) s += v * v; }
        return 10 * Math.log10(s / 12 / buf.length + 1e-12);
      };
      for (const [k, at] of [[0, 0.4], [1, 4.4], [2, 0.4]]) out[k] = await level(k, at);
      b.muted = new Set([0, 1, 2]); b.mix(); await sleep(1500);
      out.quiet = await level(null, 0.4);
      out.drift = 9;                                    // each clock moves in blocks, more so on a busy computer: a real drift shows every time
      for (let i = 0; i < 5; i++) {
        const t0 = b.time, c0 = b.eng.ctx.currentTime; await sleep(500);
        out.drift = Math.min(out.drift, Math.abs(b.time - t0 - (b.eng.ctx.currentTime - c0)));
      }
      b.pause(); return out; }""")
    assert all(levels[k] > -45 for k in "012") and levels["quiet"] < -70 and levels["drift"] < 0.03, levels


def test_song_guitars_sound_right(app_page):
    """The five guitars, rendered offline: in tune, about equally loud, never clipping, and each note stops when it ends."""
    onboarded(app_page)
    out = app_page.evaluate("""async () => {
      const { SOUNDS, SongGuitar } = await import("/static/lib/song-guitar.js"), sr = 48000, res = {};
      const render = async (id, notes, sec) => {
        const c = new OfflineAudioContext(1, sr * sec, sr), g = new SongGuitar(id, c, c.destination);
        notes.forEach(n => g.note(...n));
        return (await c.startRendering()).getChannelData(0);
      };
      const db = (x, a, b) => { let s = 0; for (let i = a; i < b; i++) s += x[i] * x[i]; return 10 * Math.log10(s / (b - a) + 1e-12); };
      const at = (x, f) => { let re = 0, im = 0; for (let i = 0; i < sr; i++) { const w = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / sr), p = 2 * Math.PI * f * i / sr; re += w * x[i + 9600] * Math.cos(p); im += w * x[i + 9600] * Math.sin(p); } return Math.hypot(re, im); };
      for (const id of Object.keys(SOUNDS)) {
        const strum = await render(id, [0, 1].flatMap(b => [40, 47, 52, 56, 59, 64].map((p, k) => [p, 0.05 + b + k * 0.012, 0.95, 0.8])), 2);
        const high = await render(id, [[81, 0.05, 1.4, 0.8]], 2);
        let cents = 0, best = 0;
        for (let c = -40; c <= 40; c += 2) { const v = at(high, 880 * 2 ** (c / 1200)); if (v > best) { best = v; cents = c; } }
        res[id] = { cents, loud: db(strum, 0, strum.length), peak: strum.reduce((m, v) => Math.max(m, Math.abs(v)), 0),
                    tail: db(high, 1.8 * sr, 2 * sr) - db(high, 0.1 * sr, 0.3 * sr) };
      }
      return res;
    }""")
    assert set(out) == {"acoustic", "electro", "classical", "clean", "distorted"}
    assert all(abs(r["cents"]) <= 4 and r["peak"] < 1 and r["tail"] < -30 for r in out.values()), out
    loud = [r["loud"] for r in out.values()]
    assert max(loud) - min(loud) < 4, out


def test_practice_choose_bars_hear_and_finish(app_page):
    """Drag over the bars to practice only those, hear them, play them with only the tab on screen, and end with a next step."""
    onboarded(app_page)
    go(app_page, "practice")
    app_page.locator("#demoBtn").click()
    bars = app_page.locator("#barStrip button")
    expect(bars).to_have_count(5)
    bars.nth(1).drag_to(bars.nth(2))
    expect(app_page.locator("#nowWhere")).to_contain_text("bars 2–3")
    expect(app_page.locator("#barHint")).to_contain_text("bars 2 to 3")
    app_page.locator("#barAll").click()
    expect(app_page.locator("#nowWhere")).to_contain_text("bars 1–5")
    bars.nth(0).focus()
    app_page.keyboard.press("ArrowRight")
    app_page.keyboard.press("Enter")
    expect(app_page.locator("#nowWhere")).to_contain_text("bars 2–2")
    app_page.locator("#barAll").click()
    expect(app_page.locator("#nowWhere")).to_contain_text("bars 1–5")

    app_page.locator("#bandPlay").click()                                      # headless: no sound comes out
    expect(app_page.locator("#bandPlay")).to_contain_text("Pause", timeout=15_000)
    expect(app_page.locator("#tabCanvas")).to_have_attribute("aria-label", re.compile(r"[2-9] of 33"))
    app_page.locator("#bandPlay").click()
    expect(app_page.locator("#bandPlay")).to_contain_text("Hear the song")

    expect(app_page.locator("#pModeHint")).to_contain_text("waits for you")
    app_page.locator('#pMode [data-mode="tempo"]').click()
    expect(app_page.locator("#pModeHint")).to_contain_text("keeps moving")
    app_page.locator("#pClick").uncheck()                                     # and no metronome through the speakers
    app_page.locator("#pStartBtn").click()                                    # the demo take, with planted mistakes
    expect(app_page.locator("body")).to_have_class(re.compile("is-live"))
    expect(app_page.locator("#barPick")).to_be_hidden()
    expect(app_page.locator("#nav")).to_be_hidden()
    report = app_page.locator("#liveReport")
    expect(report.locator(".verdict")).to_be_visible(timeout=30000)
    expect(app_page.locator("body")).not_to_have_class(re.compile("is-live"))
    expect(app_page.locator("#barStrip .bad").first).to_contain_text("✗")     # a number, not only a color
    expect(report.locator(".r-more .summary")).to_be_hidden()
    player = report.locator(".bar-player")                                    # headless: hear a bar, yours and right
    player.locator("[data-bar-both]").click()
    expect(player.locator("[data-bar-now]")).to_have_text("You…")
    expect(player.locator("[data-bar-now]")).to_have_text("How it goes…", timeout=8000)
    expect(player.locator("[data-bar-now]")).to_have_text("", timeout=8000)
    report.locator("[data-practice]").first.click()                           # the hard bars, slowly
    expect(app_page.locator("#pSpeedVal")).to_have_text("70%")
    expect(app_page.locator("#barStrip .on").first).to_be_visible()


# ------------------------------------------------------------------ the song library, loops and correcting the tab
def _gp_song(name="tune.gp"):
    from guitarr import config
    from tests.test_score import write_gp7
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    write_gp7(config.SONGS_DIR / name)
    return name


def test_song_library(app_page):
    onboarded(app_page)
    _gp_song()
    _gp_song("other.gp")
    go(app_page, "library")
    rows = app_page.locator(".lib-row")
    expect(rows).to_have_count(2)
    row = app_page.locator('.lib-row[data-name="tune.gp"]')
    row.locator("[data-edit]").click()
    row.locator("[name=title]").fill("Slow blues")
    row.locator("[name=tags]").fill("class, blues")
    row.locator("form button[type=submit]").click()
    expect(row.locator(".lib-what b")).to_have_text("Slow blues")
    row.locator("[data-fav]").click()
    expect(row.locator("[data-fav]")).to_have_attribute("aria-pressed", "true")
    app_page.locator("#libShow").select_option("favorite")
    expect(rows).to_have_count(1)
    app_page.locator("#libShow").select_option("all")
    app_page.locator("#libQ").fill("blus")                                  # a typo still finds it
    expect(rows).to_have_count(1)
    app_page.locator("#libQ").fill("")
    other = app_page.locator('.lib-row[data-name="other.gp"]')
    other.locator("[data-del]").click()
    other.locator("[data-yes]").click()
    expect(rows).to_have_count(1)
    go(app_page, "practice")
    expect(app_page.locator("#pSong option")).to_have_text(["Slow blues"])


def test_loops_and_going_on_where_you_left_off(app_page):
    from guitarr import library
    onboarded(app_page)
    _gp_song()
    go(app_page, "practice?song=tune.gp")
    app_page.locator('#barStrip [data-bar="2"]').click()
    app_page.locator(".loop-form input").fill("The turn")
    app_page.locator(".loop-form button").click()
    expect(app_page.locator(".loop-list [data-open]")).to_contain_text("The turn")
    app_page.locator("#barAll").click()
    expect(app_page.locator("#pStart")).to_have_value("")
    app_page.locator(".loop-list [data-open]").click()
    expect(app_page.locator("#pStart")).to_have_value("2")
    library.started("song:tune.gp", track="0", start_bar=1, end_bar=1, mode="tempo", speed=0.65)
    go(app_page, "home")
    app_page.locator('#view a[href="#/practice?resume=1"]').click()
    expect(app_page.locator("#pEnd")).to_have_value("1")
    expect(app_page.locator("#pSpeedVal")).to_have_text("65%")


def test_correcting_the_tab(app_page):
    onboarded(app_page)
    _gp_song()
    go(app_page, "practice?song=tune.gp")
    app_page.locator("#tabEditBtn").click()
    box = app_page.locator("#tabEdit")
    expect(box.locator("legend")).to_contain_text("fret 5")
    box.locator("[name=string]").first.fill("5")
    box.locator("[name=fret]").first.fill("3")
    box.locator(".te-other button").first.click()
    expect(box.locator("legend")).to_contain_text("fret 3")
    cv = app_page.locator("#tabCanvas")
    x = app_page.evaluate("async () => { const { App } = await import('/static/app.js'); return 72 + App.layout.xAt(App.lane[1].time) - App.x; }")
    cv.click(position=dict(x=x, y=80))
    expect(box.locator("legend")).to_contain_text("fret 7")
    box.locator('[data-k="reset"]').click()
    box.locator('[data-k="resetyes"]').click()
    expect(box.locator('[data-k="reset"]')).to_have_count(0)
    box.locator('[data-k="close"]').click()
    expect(box).to_be_hidden()
    expect(app_page.locator("#tabEditBtn")).to_be_visible()


def test_practice_a_passage_you_keep_missing(app_page):
    from guitarr import config, history
    onboarded(app_page)
    _gp_song()
    history.save(dict(kind="live", mode="tempo", speed=1.0, summary=dict(score=60), date="2026-01-01T10:00:00",
                      reference=dict(path=str(config.SONGS_DIR / "tune.gp"), name="Tune", track="Lead"),
                      issues=[dict(t=3.0, bar=2, beat=1.0, label="A2", type="wrong", beat_s=1.0)], bars=[dict(bar=2, notes=3, errors=1, timing=0)]))
    go(app_page, "practice?song=tune.gp")
    spots = app_page.locator("#spots li")
    expect(spots).to_have_count(1)
    expect(spots.first).to_contain_text("Bar 2")
    spots.first.locator("button").click()
    expect(app_page.locator("#fixOn")).to_be_visible()
    expect(app_page.locator("#pSpeedVal")).to_have_text("70%")
    expect(app_page.locator("#pTrainer")).to_be_checked()
    expect(app_page.locator("#nowWhere")).to_contain_text("3 notes")
    expect(app_page.locator("#barPick")).to_be_hidden()
    app_page.locator("#fixOff").click()
    expect(app_page.locator("#fixOn")).to_be_hidden()
    expect(app_page.locator("#nowWhere")).to_contain_text("6 notes")
    expect(app_page.locator("#pTrainer")).not_to_be_checked()


def test_a_chart_in_another_key_and_with_a_capo(app_page):
    onboarded(app_page)
    go(app_page, "chart/new?key=1")
    txt = app_page.locator("#txt")
    txt.fill("title: Mine\nbpm: 80\n\nF | Bb | C | Gm\n")
    app_page.locator('[data-semi="-1"]').click()
    expect(txt).to_have_value(re.compile("E \\| A \\| B \\| F#m"))
    app_page.locator('[data-semi="1"]').click()
    expect(txt).to_have_value(re.compile("F \\| Bb \\| C \\| Gm"))
    app_page.locator("#capoGo").click()
    app_page.locator("[data-capo]").first.click()
    expect(txt).to_have_value(re.compile("capo: 3\n"))
    expect(txt).to_have_value(re.compile("D \\| G \\| A \\| Em"))
    expect(app_page.locator("#capoList")).to_contain_text("easiest chords")


def test_a_foot_pedal_runs_practice(app_page):
    """A MIDI pedal and a page-turner, learned in Settings; a held pedal counts once."""
    app_page.add_init_script("""
      const input = { name: "Foot", onmidimessage: null };
      window.fakeMidi = (...d) => input.onmidimessage({ data: d });
      navigator.requestMIDIAccess = async () => ({ inputs: new Map([["1", input]]) });""")
    onboarded(app_page)
    go(app_page, "settings")
    panel = app_page.locator("#pedalPanel")
    panel.locator("#pedalMidi").click()
    expect(panel).to_contain_text("Foot")
    panel.locator("[data-learn=slower]").click()
    app_page.evaluate("fakeMidi(0xB0, 64, 127)")
    expect(panel.locator("kbd")).to_have_text("control 64")
    panel.locator("[data-learn=faster]").click()
    app_page.keyboard.press("PageDown")
    expect(panel.locator("kbd")).to_have_text(["control 64", "PageDown"])
    panel.locator("[data-learn=toggle]").click()
    app_page.keyboard.press("Escape")
    expect(panel.locator("kbd")).to_have_count(2)
    _gp_song()
    app_page.reload()                                          # remembered, and connected again on its own
    go(app_page, "practice")
    expect(app_page.locator("#nowWhere")).to_contain_text("6 notes")
    app_page.evaluate("fakeMidi(0xB0, 64, 0); fakeMidi(0xB0, 64, 100); fakeMidi(0xB0, 64, 127)")
    expect(app_page.locator("#pSpeedVal")).to_have_text("95%")
    app_page.evaluate("fakeMidi(0xB0, 64, 0); fakeMidi(0xB0, 64, 100)")
    expect(app_page.locator("#pSpeedVal")).to_have_text("90%")
    app_page.locator("h1:visible").click()
    app_page.keyboard.press("PageDown")
    expect(app_page.locator("#pSpeedVal")).to_have_text("95%")


def test_the_app_opens_without_the_server_and_keeps_the_screen_on(page, server_url):
    page.add_init_script("""
      window.locks = 0;
      Object.defineProperty(navigator, "wakeLock", { value: { request: async () => { window.locks++; const l = new EventTarget(); l.release = async () => { window.locks--; }; return l; } } });""")
    page.goto(server_url + "/static/index.html")
    page.evaluate("localStorage.setItem('guitarr.onboarded', '1')")
    page.goto(server_url + "/#/home")
    page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
    page.wait_for_function("() => !!navigator.serviceWorker.controller")
    page.reload()
    expect(page.locator("#view h1")).to_be_visible()
    keep = "why => import('/static/lib/awake.js').then(m => m.keepAwake(why[0], why[1]))"
    page.evaluate(keep, ["a", True]); page.evaluate(keep, ["b", True]); page.evaluate(keep, ["a", False])
    page.wait_for_function("window.locks === 1")
    page.evaluate(keep, ["b", False])
    page.wait_for_function("window.locks === 0")
    page.context.set_offline(True)
    page.reload()
    expect(page.locator("#view")).to_contain_text("isn't answering")
    page.context.set_offline(False)


def test_guitars_and_teaching_the_judge(app_page):
    from guitarr import catalog, ear
    from tests.test_learning import SR, synth_strums
    onboarded(app_page)
    go(app_page, "settings")
    box = app_page.locator("#guitarsPanel")
    for name, kind in (("Red", "electric"), ("Nylon", "classical")):
        box.locator("#guitarAdd [name=name]").fill(name)
        box.locator("#guitarAdd [name=kind]").select_option(kind)
        box.locator("#guitarAdd button").click()
        expect(box.locator("li", has_text=name)).to_contain_text("in use")
    box.locator("#guitarAdd [name=name]").fill("Half a na")                 # nothing draws over what you're typing
    app_page.wait_for_timeout(400)
    expect(box.locator("#guitarAdd [name=name]")).to_have_value("Half a na")
    expect(app_page.locator("#sGateVal")).to_have_text("-48 dB")
    box.locator("li", has_text="Red").locator("[data-use]").click()
    expect(box.locator("li", has_text="Red")).to_contain_text("in use")
    expect(app_page.locator("#sGateVal")).to_have_text("-50 dB")

    def strum(played):
        ch = catalog.chart_from_chord(played)
        return synth_strums(dict(ch, bpm=60, bars=ch["bars"][:1], capo=0))
    for a, p in [("G", "G"), ("Am", "Am"), ("E", "E"), ("D", "D"), ("C", "C"), ("A", "A"), ("G", "A"), ("Am", "A"), ("E", "A"), ("D", "Dm")]:
        ear.keep(a, p, strum(p), SR)
    # the microphone, played by the server: the strum you're asked for
    app_page.route("**/api/live/start", lambda r: r.fulfill(json=dict(ok=True, session="s1")))
    calls = []

    def state(r):
        calls.append(1)
        if len(calls) == 1:
            ear.keep("Em", "Em", strum("Em"), SR)
        r.fulfill(json=dict(active=True, session="s1", report=dict(teach=dict(kept=len(calls) == 1, heard="ok"))))
    app_page.route("**/api/live/state", state)
    go(app_page, "ear")
    expect(app_page.locator(".ear-ask h2")).to_have_text("Play Em")
    app_page.locator("#earGo").click()
    expect(app_page.locator(".ear-ask .field-error")).to_contain_text("didn't hear")          # the second time, silence
    expect(app_page.locator(".ear-ask")).to_contain_text("Strum 10 of 24")
    expect(app_page.locator("#view")).to_contain_text("7 of your 7 right chords pass")
    app_page.locator("#earReset").click()
    app_page.locator("#earYes").click()
    expect(app_page.locator(".ear-ask")).to_contain_text("Strum 1 of 24")


def test_a_guitar_needs_a_name(page, server_url):
    """With the plain page: the browser logs the refused request."""
    page.base = server_url
    onboarded(page)
    go(page, "settings")
    page.locator("#guitarAdd button").click()
    expect(page.locator("#guitarsPanel .field-error")).to_have_text("Give it a name.")


def test_what_a_page_saves_while_closing_survives_the_service_worker(page, server_url):
    page.goto(server_url + "/static/index.html")
    page.evaluate("localStorage.setItem('guitarr.onboarded', '1')")
    page.goto(server_url + "/#/home")
    page.wait_for_function("() => !!navigator.serviceWorker.controller")
    for k in range(5):
        page.evaluate("""k => window.addEventListener("pagehide", () => fetch("/api/rig/current", { method: "PUT", keepalive: true,
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rig: { mark: k } }) }))""", k)
        page.reload()
        page.wait_for_function("async k => (await (await fetch('/api/rig')).json()).current?.mark === k", arg=k, timeout=3000)


def test_print_a_tab_and_a_chart(app_page, tmp_path):
    onboarded(app_page)
    _band_file(tmp_path / "trio.mid")
    from guitarr import config
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    (tmp_path / "trio.mid").rename(config.SONGS_DIR / "trio.mid")

    def on_paper():
        app_page.emulate_media(media="print")
        out = app_page.locator("body").inner_text(), app_page.locator("#sheetPrint").is_visible(), app_page.evaluate("getComputedStyle(document.body).backgroundColor")
        assert app_page.pdf()[:5] == b"%PDF-"
        app_page.emulate_media(media="screen")
        assert out[1:] == (False, "rgb(255, 255, 255)") and "Settings" not in out[0]
        return out[0]
    go(app_page, "song/trio.mid")
    app_page.get_by_role("link", name="Print or PDF").click()
    expect(app_page.locator(".tab-system").first).to_be_visible()
    lead = app_page.locator(".tab-system .fr").count()
    assert lead == 16 and "trio" in on_paper()
    app_page.locator("#sheetTrack").select_option(label="Low")
    expect(app_page.locator(".tab-system .fr")).to_have_count(8)
    go(app_page, "sheet/chart/06-blues-in-a")
    expect(app_page.locator(".sheet-chords .mini-chord")).to_have_count(3)
    assert "D7" in on_paper()
    app_page.evaluate("window.print = () => { window.printed = true; }")
    app_page.locator("#sheetPrint").click()
    assert app_page.evaluate("window.printed")


def test_a_take_mixed_with_the_band(app_page, tmp_path):
    """The rest of the band falls on the beats of the take, at the speed it was played (bars 3 and 4, at 80%)."""
    import numpy as np
    import soundfile as sf
    from guitarr import config
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    config.TAKES_DIR.mkdir(parents=True, exist_ok=True)
    _band_file(config.SONGS_DIR / "trio.mid")
    y = np.zeros(int(7 * 44100), "float32")
    y[int(1.3 * 44100):int(1.35 * 44100)] = 0.02 * np.sin(2 * np.pi * 3000 * np.arange(int(1.35 * 44100) - int(1.3 * 44100)) / 44100)
    sf.write(config.TAKES_DIR / "t.wav", y, 44100)
    onboarded(app_page)
    r = app_page.evaluate("""async () => {
      const { mixdown, mixHtml, bindMix } = await import('/static/lib/mixdown.js'), { Band } = await import('/static/lib/band.js');
      const band = new Band('trio.mid', await (await fetch('/api/songs/trio.mid/band')).json());
      const rep = { mode: 'tempo', audio: '/x/t.wav', spans: [{ bar: 3, from: 1, to: 3.5, speed: 0.8 }, { bar: 4, from: 3.5, to: 6, speed: 0.8 }] };
      const ab = await mixdown(rep, band), d = ab.getChannelData(0), e = [];
      for (let i = 0; i + 441 <= d.length; i += 441) { let s = 0; for (let k = 0; k < 441; k++) s += d[i + k] ** 2; e.push(Math.sqrt(s / 441)); }
      const box = document.createElement('div'); document.querySelector('#view').append(box);
      box.innerHTML = mixHtml(rep, band); bindMix(box, rep, band);
      return { e, seconds: ab.duration, wait: mixHtml({ ...rep, mode: 'wait' }, band) }; }""")
    e = np.array(r["e"])
    assert abs(r["seconds"] - 6.5) < 0.01 and r["wait"] == ""
    app_page.locator("[data-mix]").click()
    with app_page.expect_download() as got:
        app_page.locator("[data-mix-now] a").click()
    assert got.value.suggested_filename == "trio - my take with the band.wav"
    got.value.save_as(tmp_path / "mix.wav")
    wav = sf.info(tmp_path / "mix.wav")
    assert (wav.channels, wav.samplerate) == (2, 44100) and abs(wav.duration - 6.5) < 0.01
    for k in range(1, 8):                                      # each beat (0.625 s) is louder than the gap before it
        i = round(k * 62.5)
        assert e[i:i + 6].max() > 1.5 * e[i - 6:i - 1].max(), (k, e[i - 8:i + 8])


def test_import_a_folder_and_the_trash(page, server_url, tmp_path):
    """With the plain page: the browser logs the refused file."""
    page.base = server_url
    onboarded(page)
    folder = tmp_path / "MIDIs"
    (folder / "Rock").mkdir(parents=True)
    _band_file(folder / "one.mid")
    (folder / "Rock" / "copy.mid").write_bytes((folder / "one.mid").read_bytes())
    from tests.test_band import _save, _track
    _save(folder / "Rock" / "one.mid", _track("Lead", 0, 30, [60, 62]))
    (folder / "broken.mid").write_bytes(b"nope")
    (folder / "notes.docx").write_bytes(b"x")
    (folder / "riff.tab").write_text("e|--0--1--|\nB|--------|\nG|--------|\nD|--------|\nA|--------|\nE|--------|\n")
    go(page, "library")
    page.locator("#impFolder").set_input_files(str(folder))
    panel = page.locator("#impPanel")
    expect(panel).to_contain_text("4 MIDI files found")
    expect(panel).to_contain_text("1 other file is left out")
    panel.locator("#impGo").click()
    expect(panel).to_contain_text("2 songs added")
    expect(panel).to_contain_text("1 was already here")
    expect(panel).to_contain_text("MIDIs/broken.mid: That file can't be read")
    expect(page.locator(".lib-row")).to_have_count(2)
    page.locator("[data-del]").first.click()
    page.locator("[data-yes]").click()
    expect(page.locator(".lib-row")).to_have_count(1)
    go(page, "trash")
    page.locator("[data-back]").click()
    expect(page.locator("#view .empty")).to_have_text("The trash is empty.")
    go(page, "library")
    expect(page.locator(".lib-row")).to_have_count(2)


def test_the_pedal_works_on_every_page(app_page):
    app_page.add_init_script("localStorage.setItem('guitarr.pedal', JSON.stringify({ 'key:F7': 'toggle', 'key:F8': 'faster', 'key:PageDown': 'listen' }))")
    onboarded(app_page)
    go(app_page, "tools?tab=metronome")
    expect(app_page.locator("#play")).to_be_visible()
    app_page.keyboard.press("F8")
    expect(app_page.locator("#bpm")).to_have_text("95")
    app_page.keyboard.press("F7")
    expect(app_page.locator("#play")).to_contain_text("Stop")
    app_page.keyboard.press("F7")
    expect(app_page.locator("#play")).to_contain_text("Start")
    go(app_page, "stage?chart=06-blues-in-a")
    expect(app_page.locator("[data-a=scroll]")).to_have_attribute("aria-pressed", "false")
    app_page.keyboard.press("F7")
    expect(app_page.locator("[data-a=scroll]")).to_have_attribute("aria-pressed", "true")
    app_page.keyboard.press("PageDown")                        # yours wins over the page's own keys
    expect(app_page.locator("[data-a=click]")).to_have_attribute("aria-pressed", "true")
    app_page.keyboard.press("PageDown")


def test_the_original_recording(app_page, tmp_path):
    """Practice: attach the record of a song, hear it with the tab following, and remove it."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from test_recording import _performed, _song, _wav
    p = app_page
    midi, notes = _song(6)
    (tmp_path / "record.wav").write_bytes(_wav(_performed(notes, lambda s: 1 + s * 1.05)))
    p.request.post(f"{p.base}/api/songs", multipart={"file": dict(name="tune.mid", mimeType="audio/midi", buffer=midi)})
    p.goto(f"{p.base}/#/practice?song=tune.mid")
    p.set_input_files("#recFile", tmp_path / "record.wav")
    p.wait_for_selector("#recListen")
    assert "record.wav" in p.inner_text("#pRecording") and p.is_checked("#recOver") and p.is_disabled("#recNoGuitar")
    p.click("#recListen")
    p.wait_for_function("() => document.querySelector('#tabCanvas').getAttribute('aria-label').includes('6')")     # the tab moves with it
    p.click("#recListen")
    assert p.inner_text("#recListen") == "▶ Listen to the recording"
    p.fill("#recNudge", "30"); p.press("#recNudge", "Tab")
    p.wait_for_function("async () => (await (await fetch('/api/songs/tune.mid/recording')).json()).nudge_ms === 30")
    p.click("#recRemove"); p.click("#recRemoveBox .danger")
    p.wait_for_selector("#recFile", state="attached")


def test_versions_and_notation(app_page):
    """Practice: an easier version of a song keeps fewer strokes; its sheet shows notation, tab or both."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from test_simplify import _midi
    p = app_page
    p.request.post(f"{p.base}/api/songs", multipart={"file": dict(name="tune.mid", mimeType="audio/midi", buffer=_midi())})
    p.goto(f"{p.base}/#/practice?song=tune.mid")
    p.wait_for_function("() => document.querySelector('#nowWhere').textContent.includes('32')")
    p.select_option("#pLevel", "grow")
    p.wait_for_function("() => document.querySelector('#nowWhere').textContent.includes('16')")
    assert "16 of the song's 32" in p.inner_text("#pLevelHint") and p.is_hidden("#tabEditRow")
    p.goto(f"{p.base}/#/sheet/song/tune.mid")
    p.wait_for_selector(".staff-system")
    assert p.locator(".score-system .tab-system").count() == 2 * p.locator(".staff-system").count()
    p.select_option("#sheetWay", "staff")
    assert p.locator(".score-system").count() == 0 and p.locator(".staff-system ellipse").count() == 32
    p.select_option("#sheetWay", "tab")
    assert p.locator(".staff-system").count() == 0
    with p.expect_download() as d:
        p.click("text=MusicXML")
    assert d.value.suggested_filename == "tune.musicxml" and b"<score-partwise" in Path(d.value.path()).read_bytes()


TOUCH = """async () => {
  const { touchHtml } = await import('/static/lib/touch.js');
  const slots = [...'D.DU.UDU'].map((sign, i) => ({ sign, beat: (i >> 1) + 1, part: i % 2, per: 2, played: i === 3 ? 2 : i === 4 ? 5 : sign === '.' ? 0 : 8 }));
  document.querySelector('#view').innerHTML = `<div class="panel" id="touchBox">${touchHtml({ strumming: { bars: 8, slots, missed: [3], added: [4] }, touch: {
    loudness: { n: 40, spread_db: 4.6, out: [{ bar: 3, beat: 2, label: 'E3', db: 9 }], beat: null, accents: { n: 8, db: 0.4, ok: false } },
    muting: { n: 12, muted: 9, bars: [2, 5] }, ringing: [{ string: 4, note: 'D', times: 9, of: 20, bars: [1, 2] }] } })}</div>`;
}"""


def test_how_you_played_them(app_page):
    """A report says in words which strokes of the pattern are missing, what rang and what stuck out."""
    p = app_page
    p.goto(f"{p.base}/#/library")
    p.wait_for_selector("#view h1")
    p.evaluate(TOUCH)
    text = p.inner_text("#touchBox")
    for part in ("missing", "added", "2/8", "String 4 (D)", "E3 in bar 3 (+9 dB)", "3 of 12 kept ringing", "accents"):
        assert part in text
    assert "touch." not in text and "{{" not in text


DICTATION = """async () => {
  const { dictation } = await import('/static/views/dictation.js');
  const box = document.querySelector('#view'), real = window.fetch;
  const rep = { summary: { score: 60 }, award: { passed: false, xp: 0 }, dictation: { right: 2, extra: [57], notes: [
    { pitch: 57, heard: 57, off: 0, what: 'ok' }, { pitch: 60, heard: 61, off: 1, what: 'high' }, { pitch: 62, heard: null, off: null, what: 'missing' }, { pitch: 64, heard: 76, off: 12, what: 'octave' }] } };
  const json = x => new Response(JSON.stringify(x), { headers: { 'Content-Type': 'application/json' } });
  window.fetch = (u, o) => String(u).includes('/live/start') ? Promise.resolve(json({ session: 7 })) : String(u).includes('/live/state') ? Promise.resolve(json({ session: 7, report: rep })) : real(u, o);
  dictation(box, { level: 2 });
}"""


def test_dictation_corrects_each_note(app_page):
    """Hear a phrase, play it, and each note says what was wrong; the answer only when you ask for it."""
    p = app_page
    p.goto(f"{p.base}/#/tools?tab=ear&ear=dictation")
    p.wait_for_selector("#dcNew")
    assert p.locator("#dcWhat option").count() >= 5 and p.is_hidden("#dcGo")
    p.evaluate(DICTATION)
    p.click("#dcNew")
    p.wait_for_selector("#dcGo:visible")
    assert "4 notes" in p.inner_text("#dcStart")
    p.click("#dcGo")
    p.wait_for_selector(".dict-notes li")
    text = p.inner_text("#view")
    for part in ("2 of 4 notes right", "1 extra note", "1 fret too high", "missing", "right, in another octave"):
        assert part in text
    assert "D4" not in text.replace(p.inner_text("#dcStart"), "")            # (it may say that it starts on a D4)
    p.click("#dcShow")
    assert "D4" in p.inner_text(".dict-notes") and p.inner_text("#dcGo") == "Try again"


def test_a_date_for_a_song_and_the_checkup(app_page):
    """A chart gets a date, today's plan and the practice plan show it, and Practice opens on its bars and speed."""
    p = app_page
    p.goto(f"{p.base}/#/chart/02-d-a-e")
    p.wait_for_selector("#goalForm")
    p.click("#goalForm button")
    p.wait_for_selector(".goal")
    assert "On track" in p.inner_text(".goal")
    p.goto(f"{p.base}/#/home"); p.wait_for_selector(".today-steps")
    assert "at 60%" in p.inner_text(".today-steps") and "{{" not in p.inner_text(".today-steps")
    p.goto(f"{p.base}/#/plan"); p.wait_for_selector("#planGoals .goal")
    p.click("#planGoals .goal a")
    p.wait_for_function("() => document.querySelector('#pSpeed').value === '60' && document.querySelector('#pStart').value === '1'")
    p.goto(f"{p.base}/#/plan"); p.wait_for_selector("#planGoals .goal")
    p.click("[data-goal-remove]"); p.click("#planGoals [data-yes]")
    p.wait_for_selector("#planGoals .goal", state="detached")
    p.goto(f"{p.base}/#/checkup"); p.wait_for_selector(".checkup-part")
    assert p.locator(".checkup-part").count() == 5 and "checkup." not in p.inner_text("#view")


def test_what_you_play_is_written(app_page):
    """A take as notation and tab; the tempo and the bar line can be moved, and it's kept as a song with its files."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from test_riff import _take
    from guitarr.core import Note
    _take("take-riff.wav", [Note(1 + k * .5, 1.45 + k * .5, p, .8) for k, p in enumerate((45, 48, 50, 52, 50, 48, 45, 43))])
    p = app_page
    p.goto(f"{p.base}/#/tools?tab=riff")
    p.wait_for_selector("#rfTake")
    p.select_option("#rfTake", "take-riff.wav")
    p.wait_for_selector("#rfSheet .staff-system", timeout=60000)
    assert p.locator("#rfSheet .staff-system ellipse").count() == 8 and "riff." not in p.inner_text("#rfOut")
    bpm = int(p.input_value("#rfFix"))
    assert bpm in (60, 120)
    p.click(f'[data-bpm="{bpm * 2 if bpm == 60 else 60}"]')
    p.wait_for_function(f"() => document.querySelector('#rfFix')?.value === '{120 if bpm == 60 else 60}'")
    p.fill("#rfTitle", "My riff")
    p.select_option("#rfFirst", "2")
    p.wait_for_function("() => document.querySelector('#rfFirst')?.value === '2' && document.querySelector('#rfMsg').textContent === ''")
    assert p.input_value("#rfTitle") == "My riff"
    p.click("#rfSave button")
    p.wait_for_selector("#rfSaved")
    with p.expect_download() as d:
        p.click("#rfSaved >> text=MIDI")
    assert Path(d.value.path()).read_bytes()[:4] == b"MThd"
    p.click("#rfSaved .primary")
    p.wait_for_function("() => document.querySelector('#pSong').value === 'My riff.mid'")


FAKE_GUITAR = """() => { navigator.mediaDevices.getUserMedia = async () => {        // a note that never stops, 0.2 loud
    const c = window.fakeCtx = new AudioContext(), o = c.createOscillator(), g = c.createGain(), d = c.createMediaStreamDestination();
    o.frequency.value = 330; g.gain.value = .2; o.connect(g).connect(d); o.start(); return d.stream; }; }"""


def test_one_guitar_over_another(app_page):
    """Two tracks recorded over a chart's band, mixed, and downloaded."""
    import soundfile as sf
    p = app_page
    p.goto(f"{p.base}/#/tools?tab=layers")
    p.evaluate(FAKE_GUITAR)
    p.fill("#lyName", "Two guitars")
    p.select_option("#lyBase", "chart:02-d-a-e")
    p.select_option("#lyTimes", "1")
    p.click("#lyNew button")
    p.wait_for_selector("#lyRecord:enabled")
    p.uncheck("#lyCount")
    for n in (1, 2):
        p.click("#lyRecord")
        p.wait_for_function("() => /0:01/.test(document.querySelector('#lyMsg').textContent)")
        p.click("#lyRecord")
        expect(p.locator("#lyTracks [data-remove]")).to_have_count(n)
        p.wait_for_selector("#lyRecord:enabled")
    at = p.evaluate("""async () => { const l = await (await fetch('/api/layers')).json(); return l[0].tracks.map(x => [x.at, x.seconds]); }""")
    assert all(a == 0 and 1 <= s < 4 for a, s in at)
    p.locator("#lyTracks [data-mute]").nth(0).check()                  # only the guitars
    p.locator("#lyTracks [data-mute]").nth(1).check()
    p.click("#lyWav")
    with p.expect_download() as d:
        p.click("#lyFile a")
    audio, sr = sf.read(d.value.path())
    a = audio[int(.3 * sr):int(.9 * sr), 0]
    assert sr == 44100 and audio.shape[1] == 2 and abs(a).max() > .5
    crossings = ((a[:-1] < 0) & (a[1:] >= 0)).sum() / .6
    assert abs(crossings - 330) < 5                                       # the note that was played, at its pitch
    p.click("#lyPlay")
    expect(p.locator("#lyPlay")).to_contain_text("Stop")
    p.click("#lyPlay")
    assert "layers." not in p.inner_text("#content" if p.locator("#content").count() else "body")
    p.reload()
    expect(p.locator("#lyTracks [data-remove]")).to_have_count(2)


def test_an_input_that_is_unplugged_stays_chosen_and_says_what_happened(page, server_url, monkeypatch):
    import sys

    from guitarr import audio_io, config
    from tests.test_audio_devices import FakeSD
    page.base = server_url
    fake = FakeSD("Built-in Microphone", "out:Speakers")
    fake.blocks = 10 ** 9
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr(audio_io, "STALL_S", 0.5)
    plugged = "() => navigator.mediaDevices.dispatchEvent(new Event('devicechange'))"
    onboarded(page)
    page.evaluate("localStorage.setItem('guitarr.lang', 'es')")
    # plugged in during the setup, with the built-in microphone's meter running: it shows up and it's the one chosen
    go(page, "setup?step=input")
    expect(page.locator(".dev.on")).to_contain_text("Built-in Microphone")
    expect(page.locator("#db")).to_contain_text("dB")
    fake.plugged.append("Scarlett 2i2")
    page.evaluate(plugged)
    expect(page.locator(".dev.on")).to_contain_text("Scarlett 2i2")
    page.locator("#next").click()
    expect(page.locator("#deviceName")).to_have_text("Scarlett 2i2 · canal 1")
    assert config.load()["audio"]["device"] == "Scarlett 2i2"
    # plugged in after the app started, and before the other ones: it's still yours
    go(page, "settings")
    expect(page.locator("#sDevice option")).to_have_count(2)
    fake.plugged.insert(0, "Pedal USB")
    page.evaluate(plugged)
    expect(page.locator("#sDevice option")).to_have_count(3)
    expect(page.locator("#sDevice")).to_have_value("Scarlett 2i2")
    # it goes while you play: what you played is kept, and you're told why it ended
    fake.blocks = 60
    go(page, "practice?chart=01-em-am")
    page.locator("#pStartBtn").click()
    expect(page.locator("#toast")).to_contain_text("Tu entrada dejó de mandar sonido", timeout=15000)
    expect(page.locator("#liveReport h2")).to_be_visible()
    # not connected: another setting doesn't lose your choice
    fake.plugged.remove("Scarlett 2i2")
    go(page, "settings")
    page.reload()
    expect(page.locator("#deviceName")).to_have_text("Scarlett 2i2 (no conectada)")
    expect(page.locator("#sDevice")).to_have_value("Scarlett 2i2")
    page.locator("#sGate").evaluate("el => { el.value = -44; el.dispatchEvent(new Event('change')); }")
    expect(page.locator("#sState")).to_contain_text("✓")
    assert config.load()["audio"]["device"] == "Scarlett 2i2" and config.load()["audio"]["gate_db"] == -44
    go(page, "signal")
    expect(page.locator("#sgSource")).to_contain_text("La entrada elegida en Ajustes no está conectada")
    page.wait_for_timeout(300)                                                # closing it doesn't hide why
    expect(page.locator("#sgSource")).to_contain_text("La entrada elegida en Ajustes no está conectada")


def test_service_an_input_unplugged_while_you_play_ends_with_its_report(page, server_url, pg_url, monkeypatch):
    sent = _service(pg_url, monkeypatch)
    _sign_in(page, server_url, sent, "cable@example.com")
    assert any(c["name"] == "guitarr_zone" and "/" in c["value"] or c["value"] == "UTC" for c in page.context.cookies())
    page.locator("#pSong option").first.wait_for(state="attached")
    page.goto(f"{server_url}/#/practice?chart=01-em-am")
    page.evaluate(FAKE_GUITAR.replace("return d.stream;", "window.fakeTrack = d.stream.getAudioTracks()[0]; return d.stream;"))
    page.locator("#pStartBtn").click()
    expect(page.locator("#pStartBtn")).to_contain_text("Stop")
    page.wait_for_function("async () => ((await (await fetch('/api/live/state')).json()).state || {}).now > 1")
    page.evaluate("fakeTrack.dispatchEvent(new Event('ended'))")
    expect(page.locator("#toast")).to_contain_text("No sound comes from your input any more")
    expect(page.locator("#liveReport h2")).to_be_visible(timeout=10000)
    # the tuner says so too
    page.goto(f"{server_url}/#/tuner")
    page.locator("#tStart").click()
    expect(page.locator("#tNote")).not_to_have_text("—")
    page.evaluate("fakeTrack.dispatchEvent(new Event('ended'))")
    expect(page.locator("#tStart")).to_have_text("Turn the tuner on")
    page.goto("about:blank")                                # no more requests once its database is gone


def test_a_note_for_a_student_survives_adding_a_song(app_page):
    p = app_page
    onboarded(p)
    sid = p.evaluate("""async () => (await (await fetch('/api/setlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"name": "Gig"}' })).json()).id""")
    go(p, f"setlists?id={sid}")
    p.locator(".assign-share summary").click()
    p.fill("#assignNote", "Slowly first")
    p.select_option("#addChart", "01-em-am")
    expect(p.locator(".setlist-item")).to_have_count(1)
    expect(p.locator("#assignNote")).to_have_value("Slowly first")
    expect(p.locator("#assignDl")).to_have_attribute("href", re.compile("note=Slowly"))


def test_the_notes_of_a_long_take_are_drawn_wherever_you_look(app_page):
    """A canvas as wide as five minutes of music is more than a browser can draw."""
    p = app_page
    onboarded(p)
    go(p, "practice?demo=1")
    expect(p.locator("#toast")).to_contain_text("Demo")
    go(p, "analyze")
    p.route("**/api/analyze", lambda r: r.fulfill(json=dict(LONG_TAKE)))
    p.locator("#aRun").click()
    expect(p.locator("#rollCanvas")).to_be_visible()
    ink = """() => { const c = document.querySelector('#rollCanvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) n += d[i] > 0; return n; }"""
    for zoom in (120, 400):
        p.evaluate("z => { const e = document.querySelector('#rollZoom'); e.value = z; e.dispatchEvent(new Event('input')); }", zoom)
        for place in (0, 0.5, 1):
            p.evaluate("f => { const w = document.querySelector('#rollWrap'); w.scrollLeft = f * w.scrollWidth; }", place)
            p.wait_for_timeout(60)
            assert p.evaluate(ink) > 500


LONG_TAKE = dict(kind="file", take_name="demo-take.wav", take_info=None, bars=[], issues=[], downbeats=[2.0 * k for k in range(300)], reference=dict(path="demo-reference.mid"),
                 roll=dict(ref=[[0.5 * k, 0.5 * k + 0.4, 52 + k % 12, "ok"] for k in range(1200)], user=[[0.5 * k, 0.5 * k + 0.4, 52 + k % 12, "ok"] for k in range(1200)]),
                 summary=dict(score=100, correct=1200, ref_notes=1200, correct_pct=100, wrong=0, missing=0, extra=0, timing_loose=0, tempo_ratio=1, timing_mean_ms=0))


def test_a_song_that_cant_be_read_doesnt_show_the_one_before(page, server_url, midi_bytes):
    from guitarr import config
    page.base = server_url
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    (config.SONGS_DIR / "fine.mid").write_bytes(midi_bytes)
    onboarded(page)
    go(page, "practice?song=fine.mid")
    expect(page.locator("#nowWhere")).to_contain_text("4 notes")
    (config.SONGS_DIR / "broken.mid").write_bytes(b"nope")
    go(page, "practice?song=broken.mid")
    expect(page.locator("#nowWhere")).to_contain_text("it's damaged")
    expect(page.locator("#nowNote")).to_contain_text("—")


def test_what_is_wrong_with_a_chart_is_said_in_your_language(app_page):
    p = app_page
    onboarded(p)
    p.evaluate("localStorage.setItem('guitarr.lang', 'es')")
    go(p, "chart/new")
    for text, says in (("tuning: raro\n| G |", '"raro" no es una afinación'), ("bpm: 900\n| G |", "bpm va de 20 a 300"), ("| G | C |\n> a | b | c", "Renglón 2: 3 partes de letra para 2 compases"),
                       ("title: x", "Todavía no hay compases"), ("time: 0/4\n| G |", '"0/4" no es un compás')):
        p.fill("#txt", text)
        expect(p.locator("p.err").first).to_contain_text(says)


def test_leaving_right_after_choosing_a_favorite_sound(app_page):
    p = app_page
    onboarded(p)
    go(p, "rig")
    p.locator(".quick-fav").first.wait_for()
    p.route("**/api/rig/**", lambda r: (p.wait_for_timeout(300), r.continue_()))
    p.locator(".quick-fav").first.click()
    go(p, "theory")
    p.wait_for_timeout(700)                                   # app_page fails on an uncaught error


def slowly(p, pattern, ms=400):
    """Answers `pattern` late, as a slow server would."""
    p.route(pattern, lambda r: (p.wait_for_timeout(ms), r.continue_()))


SOUNDS_STARTED = "for (const k of [AudioBufferSourceNode, OscillatorNode]) { const f = k.prototype.start; k.prototype.start = function (...a) { window.sounds = (window.sounds || 0) + 1; return f.apply(this, a); }; }"


def test_the_stage_scrolls_at_its_slowest_speed_too(app_page):
    p = app_page
    onboarded(p)
    r = p.request.post(p.base + "/api/charts", data=dict(text="title: Long\n" + "\n".join(f"[Part {k}]\nG | C | D | G" for k in range(60)))).json()
    go(p, f"stage?chart={r['id']}")
    p.locator("#speed").fill("1")
    p.wait_for_timeout(1500)
    assert p.evaluate("document.querySelector('#stageBody').scrollTop") >= 8


def test_a_double_click_saves_a_chart_once(app_page):
    p = app_page
    onboarded(p)
    go(p, "chart/new")
    p.locator("#save").wait_for()
    slowly(p, "**/api/charts")
    p.locator("#save").dblclick()
    expect(p).to_have_url(re.compile("#/charts"))
    p.wait_for_timeout(600)
    assert len([c for c in p.request.get(p.base + "/api/charts").json() if c["mine"]]) == 1


def test_a_double_click_starts_the_interval_cycle_once(app_page):
    p = app_page
    onboarded(p)
    go(p, "tools?tab=ear&ear=cycle")
    p.locator("#cycBpm").fill("120")
    slowly(p, "**/api/ear/draw", 200)
    p.locator("#earGo").dblclick()
    p.wait_for_timeout(1500)
    p.locator("#earGo").click()                            # stops it; app_page fails if another one went on ticking
    p.wait_for_timeout(1300)


@pytest.mark.parametrize("ear", ["cycle", "interval"])
def test_leaving_right_after_starting_ear_training_is_silent(app_page, ear):
    p = app_page
    onboarded(p)
    p.add_init_script(SOUNDS_STARTED)
    go(p, f"tools?tab=ear&ear={ear}")
    p.locator("#earGo").wait_for()
    slowly(p, "**/api/ear/draw")
    p.locator("#earGo").click()
    go(p, "charts")
    p.wait_for_timeout(2000)
    assert not p.evaluate("window.sounds")


def test_leaving_stops_the_progression(app_page):
    p = app_page
    onboarded(p)
    p.add_init_script(SOUNDS_STARTED)
    go(p, "tools?tab=finder&mode=lead")
    p.locator("#cfPlayAll").click()
    go(p, "charts")
    p.wait_for_timeout(300)
    n = p.evaluate("window.sounds")
    p.wait_for_timeout(2500)
    assert p.evaluate("window.sounds") == n


def test_leaving_while_the_layers_open_the_input(app_page):
    p = app_page
    onboarded(p)
    p.add_init_script("navigator.mediaDevices.getUserMedia = () => new Promise(() => {})")
    r = p.request.post(p.base + "/api/layers", data=dict(name="x", base=dict(kind="click"), bpm=90, beats_per_bar=4)).json()
    go(p, f"tools?tab=layers&id={r['id']}")
    p.locator("#lyRecord:not([disabled])").click()
    go(p, "charts")
    p.locator(".card-grid").first.wait_for()               # app_page fails if leaving broke


def test_a_chart_ready_after_you_left_doesnt_take_you_there(app_page):
    from guitarr import config
    p = app_page
    onboarded(p)
    p.request.post(p.base + "/api/demo")
    name = next(f.name for f in config.SONGS_DIR.iterdir() if f.suffix == ".mid")
    (config.SONGS_DIR / "rec.wav").write_bytes(next((config.HOME / "demo").glob("*.wav")).read_bytes())
    assert name
    go(p, "song/rec.wav")
    p.route("**/api/songs/rec.wav/chart", lambda r: (p.wait_for_timeout(400), r.fulfill(json=dict(text="title: x\nG | C"))))
    p.locator("#toChart").click()
    go(p, "theory")
    p.wait_for_timeout(900)
    assert p.url.endswith("#/theory")


def test_everything_is_found_from_the_palette(app_page, midi_bytes):
    from guitarr import config, library
    p = app_page
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    (config.SONGS_DIR / "track07.mid").write_bytes(midi_bytes)
    library.set_details("song:track07.mid", dict(title="Blue Morning"))
    onboarded(p)
    go(p, "home")
    p.locator(".home-quick").wait_for()
    p.keyboard.press("Control+k")
    for typed, found in (("Write what I play", "tool"), ("Record in layers", "tool"), ("My songs", "page"), ("Blue Mor", "song"), ("track07", "song")):
        p.locator("#palInput").fill(typed)
        expect(p.locator("#palList [data-i]").first).to_contain_text("Blue Morning" if found == "song" else typed)


def test_the_library_keeps_what_you_were_writing_and_finds_other_alphabets(app_page, midi_bytes):
    from guitarr import config
    p = app_page
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    for n in ("one.mid", "two.mid", "Кино.mid"):
        (config.SONGS_DIR / n).write_bytes(midi_bytes)
    onboarded(p)
    go(p, "library")
    p.locator('[data-name="one.mid"] [data-edit]').click()
    p.locator(".lib-form [name=title]").fill("My new title")
    p.locator('[data-name="two.mid"] [data-fav]').click()
    expect(p.locator('[data-name="two.mid"] [data-fav]')).to_have_attribute("aria-pressed", "true")
    expect(p.locator(".lib-form [name=title]")).to_have_value("My new title")
    p.locator(".lib-form [data-cancel]").click()
    slowly(p, "**/details", 200)
    p.locator('[data-name="one.mid"] [data-fav]').dblclick()        # twice before it answers: what you see is what was kept
    p.wait_for_timeout(900)
    kept = next(s for s in p.request.get(p.base + "/api/library").json()["songs"] if s["name"] == "one.mid")["favorite"]
    expect(p.locator('[data-name="one.mid"] [data-fav]')).to_have_attribute("aria-pressed", str(kept).lower())
    p.locator("#libQ").fill("кин")
    expect(p.locator(".lib-row")).to_have_count(1)


def test_tone_match_listens_from_the_second_you_asked(app_page):
    from guitarr import config
    p = app_page
    onboarded(p)
    p.request.post(p.base + "/api/demo")
    go(p, "rig/tools")
    p.locator("#rigMore summary").click()
    p.locator("#mStart").fill("1")
    p.locator("#mFile").set_input_files(str(next((config.HOME / "demo").glob("*.wav"))))
    expect(p.locator(".match-table")).to_be_visible()
    expect(p.locator("#mStart")).to_have_value("1")


def test_a_strum_pattern_is_counted_in_its_beats(app_page):
    p = app_page
    onboarded(p)
    go(p, "chart/new")
    counts = "e => [...e.querySelectorAll('small')].map(x => x.textContent).join(' ').trim()"
    for strum, says in (("D.DDD.DDD.DDD.DD", "1 e & a 2 e & a 3 e & a 4 e & a"), ("DDDD", "1 2 3 4"), ("D.DU.UDU", "1 & 2 & 3 & 4 &")):
        p.fill("#txt", f"title: x\nstrum: {strum}\nG | C")
        expect(p.locator("#preview .strum span")).to_have_count(len(strum))
        assert p.locator("#preview .strum").evaluate(counts) == says


def test_a_built_in_chart_prints_with_its_title_in_your_language(app_page):
    p = app_page
    onboarded(p)
    p.evaluate("localStorage.setItem('guitarr.lang', 'es')")
    go(p, "charts")
    card = p.locator(".song-card").first
    title, cid = card.locator("header b").first.inner_text(), card.get_attribute("data-id")
    go(p, f"sheet/chart/{cid}")
    expect(p.locator(".sheet h1")).to_have_text(title)


def test_naming_a_shape_on_your_own_tuning(app_page):
    p = app_page
    onboarded(p)
    p.request.put(p.base + "/api/instrument", data=dict(tuning="drop_d"))
    go(p, "tools?tab=finder&mode=name")
    for s, f in ((6, 0), (5, 0), (4, 0), (3, 2), (2, 3), (1, 2)):      # D A D A D F#
        p.locator(f'#cfNeck .fb-pos[data-s="{s}"][data-f="{f}"]').click()
    expect(p.locator("#cfNames")).to_contain_text(re.compile(r"^D( |$)"))
    expect(p.locator("#cfNoteList")).to_contain_text("D A D A D F#")


def test_a_wide_shape_fits_in_its_diagram(app_page):
    p = app_page
    onboarded(p)
    go(p, "tools?tab=finder&mode=name")
    for s, f in ((6, 1), (1, 9)):
        p.locator(f'#cfNeck .fb-pos[data-s="{s}"][data-f="{f}"]').click()
    fits = """() => { const v = document.querySelector('#cfShape svg'), h = v.viewBox.baseVal.height;
        return [...v.querySelectorAll('circle')].every(c => +c.getAttribute('cy') < h) && v.querySelectorAll('circle').length >= 2; }"""
    p.wait_for_function(fits, timeout=3000)


def test_back_to_your_songs_stops_the_chart_you_were_hearing(app_page, tmp_path):
    p = app_page
    _band_file(tmp_path / "trio.mid")
    onboarded(p)
    go(p, "practice")
    expect(p.locator("#demoBtn")).to_be_visible()
    p.locator("#pEmpty .songUpload").set_input_files(str(tmp_path / "trio.mid"))
    expect(p.locator(".band-row")).to_have_count(3)
    chart = p.request.get(p.base + "/api/charts").json()[0]["id"]
    go(p, f"practice?chart={chart}")
    p.evaluate(SOUNDS_STARTED + "; 0")
    p.locator("#pListen").click()
    p.wait_for_function("() => window.sounds > 0")
    slowly(p, "**/api/preview", 600)                       # the band is there before the song's tab
    p.locator("#pChartClear").click()
    expect(p.locator(".band-row")).to_have_count(3)
    p.wait_for_timeout(1000)
    before = p.evaluate("window.sounds")
    p.wait_for_timeout(2500)
    assert p.evaluate("window.sounds") == before


def test_leaving_while_the_tone_match_listens(app_page):
    p = app_page
    onboarded(p)
    p.request.put(p.base + "/api/rig/current", data=dict(rig=dict(source=dict(kind="virtual"))))
    go(p, "rig/tools")
    p.locator("#rigPower").click()
    p.locator("#rigMore summary").click()
    p.locator("#mMine:not([disabled])").click()
    expect(p.locator("#mMsg")).to_contain_text(re.compile("[1-9]%"))
    go(p, "charts")
    p.wait_for_timeout(500)                                # app_page fails if it went on writing on a page that's gone


def test_a_tempo_goal_can_be_taken_off(app_page):
    p = app_page
    onboarded(p)
    cid = p.request.get(p.base + "/api/charts").json()[0]["id"]
    go(p, f"chart/{cid}")
    row = p.locator(".sec-row").first
    row.locator(".sec-more summary").click()
    for typed, kept in (("90", 90), ("", None)):
        box = p.locator(".sec-row [data-bpm]").first
        with p.expect_response(lambda r: r.url.endswith("/sections") and r.request.method == "POST"):
            box.fill(typed)
            box.blur()
        assert p.request.get(p.base + f"/api/charts/{cid}/sections").json()["sections"][0]["bpm"] == kept


def test_two_quick_clicks_raise_a_chart_two_semitones(app_page):
    p = app_page
    onboarded(p)
    go(p, "chart/new")
    p.fill("#txt", "title: x\nG | C")
    p.locator("details", has=p.locator('[data-semi="1"]')).locator("summary").first.click()
    slowly(p, "**/api/charts/transpose", 200)
    p.locator('[data-semi="1"]').dblclick()
    expect(p.locator("#txt")).to_have_value(re.compile("A"))
    expect(p.locator("#keyMoved")).to_contain_text("+2")


def test_the_warmup_is_heard_whatever_tempo_you_type(app_page):
    p = app_page
    onboarded(p)
    go(p, "tools?tab=warmup")
    p.fill("#wBpm", "-1")
    p.evaluate(SOUNDS_STARTED + "; 0")
    p.click("#wHear")                                      # app_page fails on an error in the page
    assert p.evaluate("window.sounds") > 4
