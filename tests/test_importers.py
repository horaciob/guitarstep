"""Text tab and MusicXML import."""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from guitarr.core import TUNINGS
from guitarr.gui.server import app
from guitarr.importers import ImportError_, load_musicxml, looks_like_tab, parse_tab
from guitarr.reference import RefOptions, load_reference

TAB = """Intro (tab by me)
e|-----0---------|-------------|
B|---1---1-------|-----3-------|
G|-2-------2-----|---2---2-----|
D|---------------|-0---------12|
A|-3-------------|-------------|
E|---------------|-------------|
"""


def test_tab_notes_strings_and_frets():
    assert looks_like_tab(TAB) and not looks_like_tab("just some\nlyrics here\n")
    ref = parse_tab(TAB, bpm=60)
    t0 = min(n.start for n in ref.notes)
    first = [(n.string, n.fret, n.pitch) for n in ref.notes if n.start == t0]
    assert sorted(first) == [(3, 2, 57), (5, 3, 48)]                # C on A string + A on G string
    assert ref.tuning == TUNINGS["standard"]
    twelve = [n for n in ref.notes if n.fret == 12]
    assert len(twelve) == 1 and twelve[0].pitch == 50 + 12           # two-digit fret on D
    # two bars of 4 beats at 60 bpm → 8 s
    assert max(n.start for n in ref.notes) < 8 and ref.notes[-1].start >= 4


def test_drop_d_and_seven_string_tabs():
    drop = "\n".join(["E|---|", "B|---|", "G|---|", "D|---|", "A|---|", "D|-0-|"])
    assert parse_tab(drop).notes[0].pitch == 38
    seven = "\n".join(["e|---|", "B|---|", "G|---|", "D|---|", "A|---|", "E|---|", "B|-0-|"])
    n = parse_tab(seven).notes[0]
    assert n.pitch == 35 and n.string == 7


def test_bad_tabs():
    with pytest.raises(ImportError_):
        parse_tab("hello")
    with pytest.raises(ImportError_):
        parse_tab("\n".join(["e|---|", "B|---|", "G|---|", "D|---|", "A|---|", "E|---|"]))   # no notes


XML = """<?xml version="1.0"?>
<score-partwise version="3.1"><work><work-title>Little tune</work-title></work>
<part-list><score-part id="P1"><part-name>Guitar</part-name></score-part></part-list>
<part id="P1">
 <measure number="1">
  <attributes><divisions>2</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>
  <direction><sound tempo="120"/></direction>
  <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration>
    <notations><technical><string>1</string><fret>0</fret></technical></notations></note>
  <note><pitch><step>G</step><octave>3</octave></pitch><duration>2</duration></note>
  <note><chord/><pitch><step>B</step><alter>-1</alter><octave>3</octave></pitch><duration>2</duration></note>
  <note><rest/><duration>2</duration></note>
 </measure>
 <measure number="2">
  <note><pitch><step>A</step><octave>3</octave></pitch><duration>4</duration><tie type="start"/></note>
  <note><pitch><step>A</step><octave>3</octave></pitch><duration>2</duration><tie type="stop"/></note>
 </measure>
</part></score-partwise>"""


def test_musicxml(tmp_path):
    p = tmp_path / "tune.musicxml"
    p.write_text(XML)
    ref = load_musicxml(p)
    assert ref.name == "Little tune" and ref.grid.bpb == 3
    got = [(round(n.start, 2), round(n.end, 2), n.pitch, n.string) for n in ref.notes]
    assert got == [(0.0, 0.5, 64, 1), (0.5, 1.0, 55, None), (0.5, 1.0, 58, None), (1.5, 3.0, 57, None)]  # tie joined


def test_mxl_and_entities_are_handled(tmp_path):
    p = tmp_path / "tune.mxl"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>')
        z.writestr("score.xml", XML)
    p.write_bytes(buf.getvalue())
    assert len(load_musicxml(p).notes) == 4
    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><score-partwise/>')
    with pytest.raises(ImportError_):
        load_musicxml(bomb)


def test_references_and_upload(tmp_path):
    p = tmp_path / "t.musicxml"
    p.write_text(XML)
    ref = load_reference(RefOptions(path=p), log=lambda m: None)
    assert all(n.string for n in ref.notes)                       # fingered for the instrument
    c = TestClient(app)
    r = c.post("/api/songs", files=dict(file=("riff.txt", TAB.encode())))
    assert r.json()["name"] == "riff.tab"
    pv = c.post("/api/preview", json=dict(song="riff.tab")).json()
    assert len(pv["notes"]) > 5 and all(n["string"] for n in pv["notes"])
    assert c.post("/api/songs", files=dict(file=("notes.txt", b"buy milk"))).json()["detail"]["code"] == "bad_format"
    assert c.post("/api/songs", files=dict(file=("t.musicxml", XML.encode()))).status_code == 200


def test_tab_with_the_6th_string_on_top():
    """The same music written low string first reads the same (string names decide the order)."""
    flipped = "\n".join(reversed([ln for ln in TAB.splitlines() if "|" in ln]))
    a, b = parse_tab(TAB, bpm=60), parse_tab(flipped, bpm=60)
    assert [(n.string, n.fret, n.pitch) for n in a.notes] == [(n.string, n.fret, n.pitch) for n in b.notes]
    upper = "\n".join(["E|---|", "A|-3-|", "D|---|", "G|---|", "B|---|", "E|---|"])     # no lowercase e
    n = parse_tab(upper).notes[0]
    assert (n.string, n.pitch) == (5, 48)
    drop = "\n".join(["D|-0-|", "A|---|", "D|---|", "G|---|", "B|---|", "e|---|"])
    assert parse_tab(drop).notes[0].pitch == 38


@pytest.mark.parametrize("b_line", ["B|--9-|", "B|---9|"])
def test_a_one_digit_fret_beside_a_two_digit_one_is_kept(b_line):
    row = b_line[2:]
    ref = parse_tab("\n".join(["e|-12-|" if row == "--9-|" else "e|--12|", f"B|{row}", "G|----|", "D|----|", "A|----|", "E|----|"]))
    assert sorted((n.string, n.fret) for n in ref.notes) == [(1, 12), (2, 9)]
    assert len({n.start for n in ref.notes}) == 1                   # the same moment


def test_a_broken_score_is_a_reference_error(tmp_path):
    from guitarr.reference import ReferenceError
    p = tmp_path / "broken.mxl"
    p.write_bytes(b"not a zip at all")
    with pytest.raises(ReferenceError):
        load_reference(RefOptions(path=p), log=lambda m: None)


def _xml(measures: str) -> str:
    return f'<score-partwise><work><work-title>T</work-title></work><part id="P1">{measures}</part></score-partwise>'


def _n(step, dur=4, more="", octave=4):
    return f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{dur}</duration>{more}</note>"


def test_musicxml_is_played_out(tmp_path):
    """A pickup, a time change, two endings, a tempo change and a grace note."""
    p = tmp_path / "t.musicxml"
    p.write_text(_xml(
        f'<measure number="0" implicit="yes"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
        f'<sound tempo="60"/>{_n("C", 1)}</measure>'
        f'<measure><barline location="left"><repeat direction="forward"/></barline>{_n("D")}</measure>'
        f'<measure><barline location="left"><ending number="1" type="start"/></barline>{_n("E")}'
        f'<barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline></measure>'
        f'<measure><attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes><barline location="left"><ending number="2" type="start"/></barline>'
        f'<direction><direction-type><words>faster</words></direction-type><sound tempo="120"/></direction>'
        f'<note><grace/><pitch><step>E</step><octave>4</octave></pitch></note>{_n("F", 3)}<barline><ending number="2" type="discontinue"/></barline></measure>'))
    ref = load_musicxml(p)
    assert [(n.pitch, round(n.start, 2)) for n in ref.notes] == [(60, 0), (62, 1), (64, 5), (62, 9), (65, 13)]
    assert ref.notes[-1].glide_from == 64 and ref.notes[-1].end == pytest.approx(14.5)          # three beats at 120
    assert [ref.grid.beats_in_bar(k) for k in range(1, 6)] == [1, 4, 4, 4, 3]


def test_musicxml_jumps_and_techniques(tmp_path):
    p = tmp_path / "t.musicxml"
    tab = lambda s, f, x="": f"<notations><technical><string>{s}</string><fret>{f}</fret>{x}</technical></notations>"
    p.write_text(_xml(
        f'<measure><attributes><divisions>1</divisions></attributes>{_n("E", 2, tab(1, 0, "<hammer-on type=%sstart%s/>" % (chr(34), chr(34))))}{_n("G", 2, tab(1, 3))}'
        f'<sound tocoda="coda"/></measure>'
        f'<measure>{_n("A", 4, tab(1, 5, "<bend><bend-alter>2</bend-alter></bend>"))}<direction><direction-type><words>D.C. al Coda</words></direction-type><sound dacapo="yes"/></direction></measure>'
        f'<measure><direction><direction-type><coda/></direction-type></direction>{_n("C")}</measure>'))
    ref = load_musicxml(p)
    assert [n.pitch for n in ref.notes] == [64, 67, 71, 64, 67, 60]
    assert ref.notes[1].marks == ("h",) and ref.notes[2].marks == ("b",) and ref.notes[2].glide_from == 69


# ---------------------------------------------------------------- damaged files
def _opens(name, data):
    """Every page of a song with this file: an answer or an error that says so, never a crash."""
    from fastapi.testclient import TestClient

    from guitarr import config
    from guitarr.gui.server import app
    config.SONGS_DIR.mkdir(parents=True, exist_ok=True)
    (config.SONGS_DIR / name).write_bytes(data)
    c, out = TestClient(app), {}
    for u in ("tracks", "facts", "sections", "band", "band.mid", "theory", "edits", "score.musicxml", "part.mid"):
        r = c.get(f"/api/songs/{name}/{u}")
        assert r.status_code in (200, 400) or r.json()["detail"]["code"] == "not_midi", (u, r.text)
        out[u] = r
    r = c.post("/api/preview", json=dict(song=name))
    assert r.status_code in (200, 400), r.text
    return dict(out, preview=r)


def _midi(*first, notes=(60, 64)):
    import io

    import mido
    mid = mido.MidiFile(ticks_per_beat=480)
    mid.tracks.append(mido.MidiTrack(first))
    mid.tracks.append(mido.MidiTrack([m for p in notes for m in (mido.Message("note_on", note=p, velocity=90, time=0), mido.Message("note_off", note=p, time=480))]))
    b = io.BytesIO()
    mid.save(file=b)
    return b.getvalue()


def test_a_damaged_midi_file_says_so_everywhere():
    import mido
    good = _midi()
    for data in (b"", b"not a midi file", good[:30], good[:-9]):
        r = _opens("broken.mid", data)
        assert r["band"].status_code == 400 and r["band"].json()["detail"]["code"] == "song_unreadable"
    days = _midi(mido.MetaMessage("set_tempo", tempo=500000, time=2 ** 27))                 # it would last for days
    assert "make no sense" in _opens("days.mid", days)["preview"].json()["detail"]["message"]


def test_impossible_tempos_and_signatures_are_left_out():
    import mido
    odd = _midi(mido.MetaMessage("set_tempo", tempo=0, time=0), mido.MetaMessage("set_tempo", tempo=1, time=0),
                mido.MetaMessage("time_signature", numerator=0, denominator=4, time=0), mido.MetaMessage("set_tempo", tempo=600000, time=0))
    r = _opens("odd.mid", odd)
    assert r["preview"].json()["bpm"] == 100 and len(r["preview"].json()["notes"]) == 2
    assert all(x.status_code == 200 for x in r.values())


@pytest.mark.parametrize("old, new", [("<octave>4<", "<octave>99<"), ("<duration>4<", "<duration>inf<"), ("<duration>4<", "<duration>nan<"),
                                      ("<beats>4<", "<beats>0<"), ("<beats>4<", "<beats>999999999<"), ("<beat-type>4<", "<beat-type>5<"), ('tempo="100"', 'tempo="1e400"')])
def test_a_score_with_impossible_numbers_still_opens(old, new):
    note = lambda s: f"<note><pitch><step>{s}</step><octave>4</octave></pitch><duration>4</duration></note>"
    xml = ('<score-partwise><part id="P1"><measure number="1"><attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
           '<direction><sound tempo="100"/></direction>' + "".join(map(note, "CDEF")) + "</measure></part></score-partwise>")
    assert old in xml
    r = _opens("odd.musicxml", xml.replace(old, new, 1).encode())
    assert r["preview"].status_code == 200 and r["score.musicxml"].status_code == 200 and len(r["preview"].json()["notes"]) >= 3


def test_a_tab_with_notes_written_together_and_odd_digits():
    ref = parse_tab("e|--99--12--|\nB|----------|\nG|---\u00b2------|\nD|----------|\nA|----------|\nE|----------|")
    assert [n.fret for n in ref.notes] == [9, 9, 12]


def test_more_instruments_than_midi_channels(tmp_path):
    from guitarr import band
    from tests.test_band import _save, _track
    p = _save(tmp_path / "big.mid", *[_track(f"T{k}", k % 9, 30, [50 + k % 20]) for k in range(40)])
    assert len(band.describe(p)["tracks"]) == 40 and band.whole_midi(p)[:4] == b"MThd"
