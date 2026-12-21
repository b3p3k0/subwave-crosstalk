# SPDX-License-Identifier: GPL-3.0-or-later
"""Script parsing: fact tags are stripped, and a bracket-only editor's note never reaches the voice engine."""
from crosstalk import render


def test_fact_tags_are_stripped_and_sentences_split():
    text = "# a comment line\n\nIMOGEN: Good afternoon to everyone listening [H1-1]. The House met on Monday morning [H1-2, H1-3].\n"
    out = render.sentences(text, {"IMOGEN"})
    assert [s["text"] for s in out] == ["Good afternoon to everyone listening.", "The House met on Monday morning."]
    assert out[0]["first_in_para"] and not out[1]["first_in_para"]


def test_bracket_only_note_is_skipped(capsys):
    text = "IMOGEN: The bill has gone to the president. [FARM BILL: fill in Tuesday morning.] UPI reports he will sign it.\n"
    out = render.sentences(text, {"IMOGEN"})
    assert [s["text"] for s in out] == ["The bill has gone to the president.", "UPI reports he will sign it."]
    assert "skipping a bracket-only note" in capsys.readouterr().err
