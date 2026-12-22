"""Written scores as they're played: repeats, endings and jumps (the orders are the ones Guitar Pro 8 plays)."""
import io
import struct
import zipfile

import mido
import pytest

from guitarr import gp, score
from guitarr.score import Bar, Part, Score, ScoreNote


def bars(text):
    """"|: a | 1. :|2 | dc coda" → bars. Marks per bar: |:  :|n (n = times played)  1,3.  @segno  >coda  dc/ds/ds2 …"""
    out = []
    for cell in text.split("/"):
        b = Bar()
        for w in cell.split():
            if w == "|:":
                b.open = True
            elif w.startswith(":|"):
                b.close = int(w[2:] or 2) - 1
            elif w.endswith("."):
                b.endings = frozenset(int(x) for x in w[:-1].split(","))
            elif w[0] == "@":
                b.targets |= {w[1:]}
            elif w[0] == ">":
                b.to_coda = w[1:]
            elif w[0] == "!":
                b.jump = w[1:].replace("_", " ")
        out.append(b)
    return out


@pytest.mark.parametrize("text, order", [
    ("|: / :| / x", "01012"),
    ("|: / x / :| / |: :|3", "012012333"),
    ("|: / 1,3. / 2. / :|4 / x", "010230104"),
    ("|: 1. / 2. / 3. / x / 1. / 2. / 3. / x / 1,3. / 2. :|3", "04815923678"),
    ("x / |: / :| / x / x / :| / x / |: / :| / x", "0121234512123456" "78789"),
    ("|: / |: / :| / x / :| / x", "01212340121234" "5"),
    ("|: / 1. / 2. :| / |: / 1. / 2,3,4. :|4 / x", "0102343535356"),
    ("|: / 1. :| / 2. :| / x", "01023"),
    ("|: / 1. :|3 / 2. :|3 / 3. :|3 / x", "0102034"),
    ("|: / 1. :|3 / 2. :|3 / 3. / x", "0102034"),
    ("|: / 1,2. :|3 / 3. / x", "0101023"),
    ("|: / 1. / 1. :| / 2. / x", "012034"),
    ("|: / 1. / 2. / 3. :|3 / x", "0102034"),
    ("x / 1. :| / 2. / x", "01023"),
    ("|: / 1. / 2. / x", "0123"),
    ("|: / x / |: / :| / x", "0123234"),
    (":| / x", "001"),
    ("|: / :| / !dc / x", "010120123"),
    ("|: / :| / @fine / !dc_fine / x", "010123012"),
    ("|: / :| / >coda / !dc_coda / @coda", "0101230124"),
    ("|: / :| / @segno / |: :| / !ds / x", "010123342345"),
    ("|: / :| / @segno2 / |: :| / !ds2 / x", "010123342345"),
    ("|: / :| / x / !ds / x", "0101234"),                                        # no segno: the jump is ignored
    ("|: / >coda / :| !dc_coda / @coda", "012012013"),
    ("|: / :|3 !dc / x", "010101012"),
    ("|: / !dc / :| / x", "012010123"),
    ("|: / :| @fine / !dc_fine / x", "0101201"),
    ("x / |: / 1. :| !dc / 2. / x", "012134"),
    ("x / @coda / x / >coda / !dc_coda / x", "01234012312345"),
])
def test_bars_are_played_in_guitar_pros_order(text, order):
    assert "".join(map(str, score.play_order(bars(text)))) == order


def test_after_a_jump_repeats_come_back_at_the_coda():
    b = bars("|: / :| / x / @segno / |: :| / >coda / x / x / !ds_coda / x / @coda / x / |: :|")
    assert score.play_order(b) == [0, 1, 0, 1, 2, 3, 4, 4, 5, 6, 7, 8, 3, 4, 5, 10, 11, 12, 12]


def _song(text="|: / :|", notes=((0, 1, 0), (1, 1, 2), (2, 1, 3), (3, 1, 5)), **kw):
    b = bars(text)
    line = [ScoreNote(a, d, 64 + f, 1, f) for a, d, f in notes]
    return Score(b, [Part("Lead", [list(line) for _ in b], **kw)], "Tune", "Nobody", 120)


def test_the_tempo_of_a_repeated_bar_is_the_one_written_there():
    s = _song()
    s.bars[1].tempos = [(0, 60.0)]
    ref = score.reference(s, s.parts[0])
    assert [round(ref.grid.bar_time(k), 2) for k in range(1, 6)] == [0, 2, 6, 8, 12]
    assert len(ref.notes) == 16 and ref.notes[8].start == pytest.approx(6)


def test_techniques_reach_the_tab_and_the_grading():
    n = [ScoreNote(0, 1, 67, 1, 3, hammer=True), ScoreNote(1, 1, 69, 1, 5, slide=True), ScoreNote(2, 0.5, 67, 1, 3, bend=2, marks=("~",)),
         ScoreNote(2.5, 0.5, 40, 6, 0, dead=True), ScoreNote(3, 1, 40, 6, 0, marks=("PM",)), ScoreNote(4, 1, 40, 6, 0, tie=True)]
    s = Score([Bar(5)], [Part("Lead", [n])])
    ref = score.reference(s, s.parts[0])
    assert [(x.pitch, x.glide_from, x.marks) for x in sorted(ref.notes, key=lambda x: x.start)] == \
        [(67, None, ()), (69, 67, ("h",)), (69, 67, ("b", "~")), (40, None, ("PM",))]          # the bend is graded at its top
    assert max(x.end for x in ref.notes) == pytest.approx(2.5)                                 # the tie holds the note
    assert [(m.string, m.marks) for m in ref.muted] == [(6, ("x",))]                           # muted: drawn, not graded


def test_a_tie_broken_by_a_repeat_is_played_again():
    s = _song("|: / :|")
    s.parts[0].bars = [[ScoreNote(0, 4, 64, 1, 0, tie=True)], [ScoreNote(0, 2, 64, 1, 0)]]       # nothing right before to go on from
    assert [round(n.start, 2) for n in score.reference(s, s.parts[0]).notes] == [0, 2, 4, 6]
    s.parts[0].bars[1][0].dur = 4                                    # now the second time it goes on from bar 2
    assert [round(n.start, 2) for n in score.reference(s, s.parts[0]).notes] == [0, 2, 6]


def test_sections_follow_the_bars_played():
    s = _song("|: / x / :| / x")
    s.bars[0].marker, s.bars[3].marker = "Verse", "End"
    assert [(x["key"], x["from"], x["to"]) for x in score.sections(s)] == [("Verse", 1, 6), ("End", 7, 7)]
    s.bars[1].marker = "Chorus"
    assert [x["key"] for x in score.sections(s)] == ["Verse", "Chorus", "Verse (2)", "Chorus (2)", "End"]


def test_midi_has_the_same_length_and_notes():
    s = _song()
    s.parts.append(Part("Kit", [[ScoreNote(0, 1, 36)], []], drum=True))
    s.parts.insert(0, Part("Silent", [[], []]))
    mid, numbers = score.midi(s)
    assert numbers == [1, 2]
    on = [(m.channel, m.note) for tr in mid.tracks for m in tr if m.type == "note_on"]
    assert len(on) == 16 + 2 and {c for c, _ in on} == {0, 9}
    assert mid.length == pytest.approx(8, abs=0.05)
    assert mido.MidiFile(file=_saved(mid)).length == mid.length


def _saved(mid):
    buf = io.BytesIO()
    mid.save(file=buf)
    buf.seek(0)
    return buf


# ---------------------------------------------------------------- Guitar Pro 6, 7 and 8
GPIF = """<GPIF><Score><Title>Tune</Title><Artist>Nobody</Artist></Score>
<MasterTrack><Tracks>0 1</Tracks><Automations><Automation><Type>Tempo</Type><Bar>0</Bar><Position>0</Position><Value>60 2</Value></Automation></Automations></MasterTrack>
<Tracks><Track id="0"><Name>Lead</Name><Staves><Staff><Properties><Property name="Tuning"><Pitches>38 45 50 55 59 64</Pitches></Property>
<Property name="CapoFret"><Fret>2</Fret></Property></Properties></Staff></Staves><Sounds><Sound><MIDI><Program>29</Program></MIDI></Sound></Sounds></Track>
<Track id="1"><Name>Kit</Name><InstrumentSet><Type>drumKit</Type><Elements><Element><Articulations><Articulation><OutputMidiNumber>38</OutputMidiNumber></Articulation>
</Articulations></Element></Elements></InstrumentSet></Track></Tracks>
<MasterBars><MasterBar><Key><AccidentalCount>1</AccidentalCount><Mode>Minor</Mode></Key><Time>3/4</Time><Repeat start="true" end="true" count="2"/>
<Section><Text>Riff</Text></Section><Bars>0 1</Bars></MasterBar></MasterBars>
<Bars><Bar id="0"><Voices>0 -1 -1 -1</Voices></Bar><Bar id="1"><Voices>1 -1 -1 -1</Voices></Bar></Bars>
<Voices><Voice id="0"><Beats>0 1 2</Beats></Voice><Voice id="1"><Beats>3</Beats></Voice></Voices>
<Beats><Beat id="0"><Rhythm ref="0"/><Notes>0</Notes></Beat><Beat id="1"><Rhythm ref="1"/><Notes>1</Notes></Beat>
<Beat id="2"><Rhythm ref="1"/><Notes>2 3</Notes></Beat><Beat id="3"><Rhythm ref="0"/><Notes>4</Notes></Beat></Beats>
<Notes><Note id="0"><Properties><Property name="String"><String>0</String></Property><Property name="Fret"><Fret>5</Fret></Property><Property name="PalmMuted"><Enable/></Property></Properties></Note>
<Note id="1"><Properties><Property name="String"><String>5</String></Property><Property name="Fret"><Fret>7</Fret></Property><Property name="Bended"><Enable/></Property>
<Property name="BendDestinationValue"><Float>100</Float></Property></Properties></Note>
<Note id="2"><Properties><Property name="String"><String>3</String></Property><Property name="Fret"><Fret>7</Fret></Property><Property name="HarmonicType"><HType>Natural</HType></Property>
<Property name="HarmonicFret"><HFret>7</HFret></Property></Properties></Note>
<Note id="3"><Properties><Property name="String"><String>4</String></Property><Property name="Fret"><Fret>0</Fret></Property><Property name="Muted"><Enable/></Property></Properties></Note>
<Note id="4"><InstrumentArticulation>0</InstrumentArticulation></Note></Notes>
<Rhythms><Rhythm id="0"><NoteValue>Quarter</NoteValue><AugmentationDot count="1"/></Rhythm><Rhythm id="1"><NoteValue>Quarter</NoteValue><PrimaryTuplet num="3" den="2"/></Rhythm></Rhythms>
</GPIF>"""


def write_gp7(path, xml=GPIF):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Content/score.gpif", xml)
    return path


def bcfs(xml: bytes) -> bytes:
    """A Guitar Pro 6 container: a header sector, the file's entry and its sectors."""
    n = -(-len(xml) // 0x1000)
    entry = bytearray(0x1000)
    struct.pack_into("<I", entry, 0, 2)
    entry[4:14] = b"score.gpif"
    struct.pack_into("<I", entry, 0x8C, len(xml))
    struct.pack_into(f"<{n}I", entry, 0x94, *range(2, 2 + n))
    return b"BCFS" + bytes(0x1000) + bytes(entry) + xml.ljust(n * 0x1000, b"\0")


def bcfz(raw: bytes) -> bytes:
    """Literal runs, and one copied run for the zeros at the start, as the real files have."""
    bits = []
    lsb = lambda v, n: bits.extend(v >> k & 1 for k in range(n))
    lit = lambda c: (bits.append(0), lsb(len(c), 2), [bits.extend(b >> k & 1 for k in range(7, -1, -1)) for b in c])
    lit(raw[:3])
    lit(raw[3:6])
    k, zeros = 6, 6 + len(raw[6:]) - len(raw[6:].lstrip(b"\0"))
    while k < zeros and zeros - k >= 2:                          # copies of the two zeros just written
        bits.append(1)
        bits.extend((0, 0, 1, 0))
        lsb(2, 2)
        lsb(2, 2)
        k += 2
    for a in range(k, len(raw), 3):
        lit(raw[a:a + 3])
    bits += [0] * (-len(bits) % 8)
    return b"BCFZ" + struct.pack("<I", len(raw)) + bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


@pytest.mark.parametrize("make", [None, bcfs, lambda x: bcfz(bcfs(x))], ids=["7", "6", "6-compressed"])
def test_guitar_pro_6_to_8(tmp_path, make):
    p = tmp_path / ("t.gpx" if make else "t.gp")
    p.write_bytes(make(GPIF.encode())) if make else write_gp7(p)
    s = gp.load(p)
    assert (s.title, s.artist, s.bpm, s.key) == ("Tune", "Nobody", 60, (1, True))
    ref = score.reference(s, s.parts[0])
    assert ref.tuning == [66, 61, 57, 52, 47, 40] and ref.program == 29            # drop D with a capo on 2
    first = [n for n in ref.notes if n.start < 2.9]
    assert [(n.string, n.fret, n.pitch) for n in first] == [(6, 5, 45), (1, 7, 75), (3, 7, 57 + 19)]
    assert [n.marks for n in first] == [("PM",), ("b",), ("harm",)] and first[1].glide_from == 73
    assert [round(n.start, 3) for n in first] == [0, 1.5, 2.167] and len(ref.notes) == 6          # the repeat is played
    assert len(ref.muted) == 2 and [n.pitch for n in s.parts[1].bars[0]] == [38] and s.parts[1].drum


@pytest.mark.parametrize("data", [b"PK\x03\x04junk", b"BCFZ\x10\0\0\0\xff\xff", b"BCFS123", b"nothing", b""])
def test_broken_files_say_so(tmp_path, data):
    p = tmp_path / "bad.gp"
    p.write_bytes(data)
    with pytest.raises(gp.GpError):
        gp.load(p)
