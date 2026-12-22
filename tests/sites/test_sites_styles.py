"""The three looks, and the app preview's copy of the page stylesheet."""

import re
from pathlib import Path

import pytest

from phoenix.sites.editor import STYLES, apply_ops, rule_edit
from phoenix.sites.generator import fallback_spec, styled
from phoenix.sites.render import CSS, render
from phoenix.sites.spec import readable

ROOT = Path(__file__).resolve().parents[2]


def test_the_preview_uses_the_same_stylesheet() -> None:
    text = (ROOT / "apps/desktop/src/adapters/siteCss.ts").read_text("utf-8")
    body = text.split("`", 1)[1].rsplit("`", 1)[0]
    assert re.sub(r"\\(.)", r"\1", body) == CSS


@pytest.mark.parametrize(
    ("prompt", "font"),
    [
        ("design a landing page for a coffee shop", "serif"),
        ("make a website for my gym", "display"),
        ("build a website for a team planning app", "sans"),
        ("create a bold website for a cafe", "display"),
        ("create an elegant website for a gym", "serif"),
    ],
)
def test_the_topic_or_a_named_look_sets_the_design(prompt: str, font: str) -> None:
    assert styled(fallback_spec(prompt, "x"), prompt).theme.font == font


@pytest.mark.parametrize("style", STYLES)
def test_make_it_style_is_an_instant_edit(style: str) -> None:
    spec = fallback_spec("a site for tools", "x")
    for text in (f"make it {style}", f"Make it more {style}.", f"use a {style} style"):
        ops = rule_edit(spec, text)
        assert ops, text
        theme = apply_ops(spec, ops, None).theme
        assert (theme.font, theme.primary, theme.bg, theme.text) == STYLES[style]
    assert readable(STYLES[style][2], STYLES[style][3])


def test_an_asked_color_is_kept() -> None:
    prompt = "make a purple website for a cafe"
    assert styled(fallback_spec(prompt, "x"), prompt).theme.primary == "#9333ea"


def test_pages_have_motion_a_reduced_motion_rule_and_no_script() -> None:
    page = render(fallback_spec("a website for a gym", "x"))
    assert "animation-timeline:view()" in page
    assert "prefers-reduced-motion:reduce" in page
    assert "<script" not in page and "style=" not in page
