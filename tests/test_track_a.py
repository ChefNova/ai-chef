"""Scoring for the Track A pilot (validation/track_a/analyze.py)."""

import pytest

from validation.track_a.analyze import analyze, sus_score, to_markdown, umux_lite


def test_sus_scoring_matches_the_published_method():
    assert sus_score([5, 1] * 5) == 100
    assert sus_score([1, 5] * 5) == 0
    assert sus_score([3] * 10) == 50
    assert sus_score([4, 2, 4, 2, 4, 2, 4, 2, 4, 2]) == 75
    with pytest.raises(ValueError):
        sus_score([3] * 9)


def test_umux_lite_and_its_sus_equivalent():
    assert umux_lite(7, 7) == (100, pytest.approx(87.9))
    assert umux_lite(4, 4)[0] == 50
    with pytest.raises(ValueError):
        umux_lite(0, 7)


def write(path, text):
    path.write_text(text, encoding="utf-8")


def test_analysis_reports_per_participant_and_handles_gaps(tmp_path):
    write(tmp_path / "sessions.csv", "participant,build,task,success,seconds,ease,errors,note\n"
          "P1,live,T1 Add shopping,1,95,6,0,typed\n"
          "P2,live,T1 Add shopping,0.5,180,4,2,hint\n"
          "P1,live,T2 Fix pantry,1,60,7,0,\n")
    write(tmp_path / "questionnaires.csv", "participant,sus1,sus2,sus3,sus4,sus5,sus6,sus7,sus8,sus9,sus10,umux1,umux2,"
          "trust1,trust2,trust3,satisfaction,reuse\n"
          "P1,4,2,4,2,4,2,4,2,4,2,6,6,4,4,5,4,4\n"
          "P2,3,3,3,3,3,3,3,3,3,3,,,2,3,5,3,2\n")
    write(tmp_path / "themes.csv", "theme,participants,codes,quote\n"
          "Confirming felt like a chore,P1;P2,friction-effort,Why again?\n")
    result = analyze(tmp_path)
    assert result["participants"] == ["P1", "P2"]
    t1 = result["tasks"]["T1 Add shopping"]
    assert t1["success_rate"] == 0.75 and t1["median_seconds"] == 137.5
    assert result["people"]["P1"]["sus"] == 75 and "umux_lite" not in result["people"]["P2"]
    assert result["themes"][0]["n"] == 2
    text = to_markdown(result)
    assert "N = 2" in text and "| P1 | 75.0 |" in text and "(2 of 2)" in text


def test_simulated_output_is_labelled_and_never_called_results(tmp_path):
    write(tmp_path / "questionnaires.csv", "participant,sus1,sus2,sus3,sus4,sus5,sus6,sus7,sus8,sus9,sus10\n"
          "S1,4,2,4,2,4,2,4,2,3,2\n")
    text = to_markdown(analyze(tmp_path), simulated=True)
    assert "not participant data" in text and "pilot results" not in text
    assert "| S1 | 72.5 |" in text


def test_empty_sheets_say_there_is_no_data(tmp_path):
    assert "No data yet" in to_markdown(analyze(tmp_path))
