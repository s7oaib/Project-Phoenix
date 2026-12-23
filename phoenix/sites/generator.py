# ruff: noqa: E501
"""Spec generation and edit planning: model first, deterministic fallback after.

The model is any ``async (system, user) -> text``; ``provider_model_fn`` adapts
the existing ModelProvider abstraction. Building never fails visibly: one retry
on a bad reply, then a spec from prompt keywords.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from phoenix.core.json_repair import close_brackets
from phoenix.models.provider import (
    GenerationRequest,
    MessageRole,
    ModelMessage,
    ModelProvider,
)
from phoenix.sites.editor import (
    COLORS,
    STYLES,
    apply_ops,
    new_section,
    rule_edit,
    style_named,
)
from phoenix.sites.prompts import SITE_EDIT_SYSTEM, SITE_SPEC_SYSTEM
from phoenix.sites.spec import SiteError, SiteSpec, from_model, validate_spec

ModelFn = Callable[[str, str], Awaitable[str]]
SITE_MODEL = "qwen3.5:4b"
MODEL_TIMEOUT_SECONDS = 60.0

PALETTES = {  # primary, bg, text, font
    "landing": ("#f0642a", "#0b0b0f", "#f4f4f5", "display"),
    "portfolio": ("#b4440f", "#f6f3ee", "#1a1a1a", "serif"),
    "business": ("#2563eb", "#ffffff", "#0f172a", "sans"),
}
TYPE_WORDS = {
    "portfolio": r"portfolio|photograph|designer|artist|illustrator|resume|\bcv\b|freelanc",
    "business": r"business|company|agency|shop|store|restaurant|cafe|clinic|studio|consult|firm|bakery|salon",
}
SECTIONS = {
    "landing": ("features", "testimonials", "pricing", "contact"),
    "portfolio": ("gallery", "features", "testimonials", "contact"),
    "business": ("features", "pricing", "testimonials", "contact"),
}
SECTION_TITLES = {
    "features": "What you get",
    "gallery": "Selected work",
    "testimonials": "Kind words",
    "pricing": "Simple plans",
    "contact": "Get in touch",
}


def provider_model_fn(providers: Sequence[ModelProvider]) -> ModelFn | None:
    """Adapt the first provider (the think=False structured twin) to a ModelFn.

    ponytail: GenerationRequest has no format/keep_alive fields, so "format json" and
    keep_alive 30m need a provider-side change; the prompts already demand bare JSON.
    """
    if not providers:
        return None
    provider = providers[0]

    async def call(system: str, user: str) -> str:
        request = GenerationRequest(
            model_id=SITE_MODEL,
            messages=(
                ModelMessage(role=MessageRole.SYSTEM, text=system),
                ModelMessage(role=MessageRole.USER, text=user),
            ),
            temperature=0.2,
            max_output_tokens=2000,
        )
        return (
            await asyncio.wait_for(provider.generate(request), MODEL_TIMEOUT_SECONDS)
        ).text

    return call


def parse_json(text: str) -> Any:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except ValueError:
        starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
        if not starts:
            raise
        start = min(starts)
        try:
            return json.loads(close_brackets(text[start:]))
        except ValueError:
            return json.loads(
                text[start : text.rfind("}" if text[start] == "{" else "]") + 1]
            )


def fallback_spec(prompt: str, slug: str) -> SiteSpec:
    """A complete, valid site from prompt keywords alone."""
    low = prompt.lower()
    kind = next((t for t, rx in TYPE_WORDS.items() if re.search(rx, low)), "landing")
    primary, bg, text, font = PALETTES[kind]
    for word, color in (
        ("blue", "#2563eb"),
        ("green", "#16a34a"),
        ("red", "#dc2626"),
        ("purple", "#9333ea"),
        ("pink", "#db2777"),
        ("orange", "#ea580c"),
    ):
        if word in low:
            primary = color
    if "dark" in low and kind != "landing":
        bg, text = "#0b0b0f", "#f4f4f5"
    elif "light" in low and kind == "landing":
        bg, text = "#fafaf9", "#18181b"
    found = re.search(
        r"\b(?:for|about|called|named)\s+(?:an?\s+|my\s+|the\s+|our\s+)?([^,.]{3,40})",
        prompt,
        re.I,
    )
    subject = " ".join((found[1] if found else prompt).split()[:4]).strip() or "My site"
    name = subject.title()[:80]
    offset = sum(map(ord, prompt)) % 3
    layouts = "abc"
    secs = [
        new_section(
            "hero",
            name,
            f"A clean, modern site for {subject.lower()}.",
            layouts[offset],
        )
    ]
    for n, k in enumerate(SECTIONS[kind]):
        secs.append(
            new_section(k, SECTION_TITLES[k], "", layouts[(offset + n + 1) % 3])
        )
    secs.append(new_section("footer", name, "Made with PHOENIX."))
    for n, s in enumerate(secs, 1):
        s["id"] = f"s{n}"
    return validate_spec(
        {
            "id": slug,
            "name": name,
            "type": kind,
            "theme": {"primary": primary, "bg": bg, "text": text, "font": font},
            "sections": secs,
        }
    )


STYLE_TOPICS = {
    "elegant": r"caf[eé]|coffee|restaurant|baker|wedding|hotel|jewel|perfume|spa\b|salon|florist|wine|tea\b|tea ?house|bookshop|museum|law\b|lawyer",
    "bold": r"gym|fitness|sport|music|band\b|festival|street|burger|pizza|gaming|\bgame|esport|motor|\bcar|fashion|sneaker|event",
}


# More hand-picked colors per look (primary, bg, text), so two sites differ.
STYLE_COLORS = {
    "elegant": (("#a8552f", "#faf5ec", "#2b1d14"), ("#9db38a", "#10150f", "#eef2e6")),
    "bold": (("#d7ff3e", "#0d0f0a", "#ffffff"), ("#ff2e63", "#0c0a12", "#ffffff")),
    "modern": (("#22c7a9", "#07130f", "#e9fbf6"), ("#2f6bff", "#f7f9ff", "#0d1530")),
}


def styled(spec: SiteSpec, prompt: str) -> SiteSpec:
    """Give the site the look its prompt names, else the one its topic suits.

    Look and colors are hand-designed; a small model picks poor pairs. A color
    or dark/light the prompt asks for keeps the colors made for that request.
    """
    named = style_named(prompt)
    topic = next(
        (s for s, rx in STYLE_TOPICS.items() if re.search(rx, prompt, re.I)), "modern"
    )
    font, *default = STYLES[named or topic]
    choices = (tuple(default), *STYLE_COLORS[named or topic])
    primary, bg, text = choices[sum(map(ord, prompt)) % len(choices)]
    data = spec.model_dump(mode="json")
    theme = data["theme"]
    asked = re.search(rf"\b(?:{'|'.join(COLORS)}|dark|light)\b", prompt, re.I)
    theme["font"] = font
    if data["sections"][0]["layout"] == "a":  # the small model always answers "a"
        data["sections"][0]["layout"] = "abc"[len(prompt) % 3]
    if not asked:
        theme.update(primary=primary, bg=bg, text=text)
    return validate_spec(data)


async def build_spec(prompt: str, slug: str, model: ModelFn | None) -> SiteSpec:
    prompt = prompt.strip()[:500]
    for _ in range(2 if model else 0):
        try:
            reply = parse_json(await model(SITE_SPEC_SYSTEM, prompt))  # type: ignore[misc]
            return styled(from_model(reply, slug), prompt)
        except Exception:  # bad JSON, bad spec, provider down or timeout: retry once
            continue
    return styled(fallback_spec(prompt, slug), prompt)


def _brief(spec: SiteSpec) -> dict[str, Any]:
    data = spec.model_dump(mode="json")
    return {
        "theme": data["theme"],
        "sections": [
            {k: s[k] for k in ("id", "kind", "layout", "title", "body")}
            for s in data["sections"]
        ],
    }


async def edit_spec(
    spec: SiteSpec,
    instruction: str,
    section_id: str | None,
    model: ModelFn | None,
    copy_image: Callable[[str], str] | None = None,
) -> tuple[SiteSpec | None, str]:
    """(new spec, message). New spec is None when nothing changed (message says why)."""
    problem = ""
    try:  # deterministic rules first: exact and instant (the 4B model misplaces moves)
        ops = rule_edit(spec, instruction, section_id)
        if ops:
            return apply_ops(spec, ops, copy_image), "Done."
        if ops == []:
            return None, "Nothing to change."
    except SiteError as exc:
        problem = str(exc)  # a rule matched but cannot apply: let the model try
    if model is not None:
        user = json.dumps(
            {
                "spec": _brief(spec),
                "instruction": instruction[:500],
                "selected_section_id": section_id,
            }
        )
        try:
            ops = parse_json(await model(SITE_EDIT_SYSTEM, user))
            if ops not in ([], {}):
                return apply_ops(spec, ops, copy_image), "Done."
        except SiteError as exc:
            problem = str(exc)
        except Exception:  # model down, timeout or bad JSON
            pass
    return None, problem or "I could not turn that into an edit."
