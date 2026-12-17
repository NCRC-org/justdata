"""ai_provider reads the text blocks of a reply, wherever they are."""

from types import SimpleNamespace as NS

import pytest

from justdata.shared.analysis.ai_provider import response_text


def test_thinking_block_first():
    reply = NS(content=[NS(type="thinking", thinking="..."), NS(type="text", text="Narrative.")])
    assert response_text(reply) == "Narrative."


def test_several_text_blocks_join():
    assert response_text(NS(content=[NS(type="text", text="A "), NS(type="text", text="B")])) == "A B"


def test_no_text_is_an_error():
    with pytest.raises(Exception, match="no text"):
        response_text(NS(content=[NS(type="thinking", thinking="...")], stop_reason="end_turn"))


def test_cut_off_reply_is_an_error_not_half_a_sentence():
    with pytest.raises(Exception, match="cut off"):
        response_text(NS(content=[NS(type="text", text="Branches serving both LMI and MMCT")], stop_reason="max_tokens"))


def test_calls_disable_thinking():
    import inspect
    import justdata.shared.analysis.ai_provider as ap
    src = inspect.getsource(ap)
    # One call sends it directly; _call_ai sends it unless the caller names an
    # effort, for a model whose thinking cannot be turned off (Claude Opus 5.5,
    # the woven narrative, 2026-12-07).
    assert src.count("thinking=NO_THINKING") == 1 and ap.NO_THINKING == {"type": "disabled"}
    assert 'if effort else {"thinking": NO_THINKING}' in src
