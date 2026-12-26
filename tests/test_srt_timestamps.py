from core._6_gen_sub import convert_to_srt_format
from core._11_merge_audio import write_srt


def test_subtitle_timestamps_keep_milliseconds_after_a_minute():
    assert convert_to_srt_format(60.0, 60.001) == "00:01:00,000 --> 00:01:00,001"
    assert convert_to_srt_format(59.9999, 60.0009) == "00:01:00,000 --> 00:01:00,001"
    assert convert_to_srt_format(59.999, 3600.001) == "00:00:59,999 --> 01:00:00,001"


def test_dub_timestamps_keep_milliseconds(tmp_path):
    output = tmp_path / "dub.srt"
    write_srt(output, [(1.001, 60.001)], ["line"])

    assert output.read_text(encoding="utf-8") == (
        "1\n00:00:01,001 --> 00:01:00,001\nline\n\n"
    )
