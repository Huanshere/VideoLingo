"""Regression tests for dialogue in imported SRT files."""
import pytest

from core._2_import_subtitles import read_cues


@pytest.mark.parametrize(("dialogue", "expected"), [
    ("2 < 3 and 5 > 4", "2 < 3 and 5 > 4"),
    ("<i>x<y</i>", "x<y"),
    ("Score < 50\n<b>Try again.</b>", "Score < 50 Try again."),
])
def test_comparisons_are_not_formatting_tags(dialogue, expected):
    subtitle = f"1\n00:00:01,000 --> 00:00:02,000\n{dialogue}\n"

    assert read_cues(subtitle.encode()) == [(1.0, 2.0, expected)]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_timestamp_inside_dialogue_is_not_a_cue(encoding, newline):
    dialogue = "The example 00:00:03,000 --> 00:00:04,000 is part of this caption."
    subtitle = (
        "1\n00:00:01,000 --> 00:00:02,000\n"
        f"{dialogue}\n\n"
        "2\n00:00:05,000 --> 00:00:06,000\nNext caption.\n"
    )

    assert read_cues(subtitle.replace("\n", newline).encode(encoding)) == [
        (1.0, 2.0, dialogue),
        (5.0, 6.0, "Next caption."),
    ]


@pytest.mark.parametrize("prefix", ["", " ", "\t"])
def test_indented_timing_line_with_coordinates(prefix):
    subtitle = (
        f"1\n{prefix}00:00:01,000 --> 00:00:02,000 X1:0 X2:100 Y1:0 Y2:100\n"
        "Hello world.\n"
    )

    assert read_cues(subtitle.encode()) == [(1.0, 2.0, "Hello world.")]


def test_numeric_dialogue_before_a_number_on_the_timing_line():
    subtitle = "1 00:00:00,000 --> 00:00:01,000\n42\n2 00:00:02,000 --> 00:00:03,000\nOK\n"

    assert read_cues(subtitle.encode()) == [(0.0, 1.0, "42"), (2.0, 3.0, "OK")]


@pytest.mark.parametrize("mark", ["\u200e", "\u200f", "\ufeff"])
def test_invisible_mark_before_the_cue_number(mark):
    subtitle = (f"{mark}1\n{mark}00:00:01,000 --> 00:00:02,000\nHello\n\n"
                f"{mark}2\n{mark}00:00:03,000 --> 00:00:04,000\nBye\n")

    assert read_cues(subtitle.encode()) == [(1.0, 2.0, "Hello"), (3.0, 4.0, "Bye")]


@pytest.mark.parametrize("prefix", ["1 ", "\u200e", "\u200f", "\ufeff"])
def test_number_or_invisible_mark_before_the_time(prefix):
    subtitle = f"{prefix}00:00:01,000 --> 00:00:02,000\nHello world.\n"

    assert read_cues(subtitle.encode()) == [(1.0, 2.0, "Hello world.")]
