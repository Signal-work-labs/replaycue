"""Shared entry point used by both the CLI and the HTTP API."""

from __future__ import annotations

from typing import Sequence

from .config import Settings
from .interfaces import LLM
from .models import CallReport, Transcript
from .pipeline import DEFAULT_ANALYZERS, DEFAULT_LLM_ANALYZERS, analyze, build_analyzers
from .registry import create, load_builtins


def build_llm(settings: Settings, *, create_fn=create) -> LLM | None:
    """Instantiate the configured LLM provider, or return None when LLM is disabled."""
    if settings.llm_provider == "none":
        return None
    load_builtins()
    if settings.llm_provider == "gemini":
        return create_fn("llm", "gemini", api_key=settings.gemini_api_key, model=settings.gemini_model)
    if settings.llm_provider == "ollama":
        return create_fn("llm", "ollama", base_url=settings.ollama_url, model=settings.ollama_model)
    return create_fn(
        "llm",
        settings.llm_provider,
        base_url=settings.ollama_url,
        model=settings.ollama_model,
        api_key=settings.gemini_api_key,
    )


def analyze_text(
    text: str,
    *,
    call_id: str = "adhoc",
    settings: Settings | None = None,
    extra_competitors: Sequence[str] = (),
) -> CallReport:
    return analyze_text_with_transcript(
        text, call_id=call_id, settings=settings, extra_competitors=extra_competitors
    )[1]


def analyze_text_with_transcript(
    text: str,
    *,
    call_id: str = "adhoc",
    settings: Settings | None = None,
    extra_competitors: Sequence[str] = (),
) -> tuple[Transcript, CallReport]:
    """Like analyze_text, but also returns the parsed transcript (needed to persist segments)."""
    load_builtins()
    transcript = create("asr", "text").transcribe(text, call_id)
    return transcript, analyze_transcript(transcript, settings=settings, extra_competitors=extra_competitors)


def analyze_transcript(
    transcript: Transcript,
    *,
    settings: Settings | None = None,
    extra_competitors: Sequence[str] = (),
    rep_speaker: str | None = None,
) -> CallReport:
    """Run the configured analyzers (and optional LLM summary) over an existing transcript.
    `rep_speaker` (set per call in the UI) overrides the CALLSIGHT_REP_NAMES / first-speaker guess."""
    settings = settings or Settings.from_env()
    load_builtins()
    competitors = tuple(dict.fromkeys((*settings.competitors, *extra_competitors)))
    if transcript.speaker_attribution_unverified or transcript.unclear_audio:
        names = settings.analyzers or DEFAULT_ANALYZERS
        analyzers = build_analyzers([name for name in names if name == "competitors"], competitors=competitors)
        return analyze(transcript, analyzers)
    llm = build_llm(settings)
    analyzers = build_analyzers(
        settings.analyzers or (DEFAULT_LLM_ANALYZERS if llm else DEFAULT_ANALYZERS),
        competitors=competitors, rep_names=(rep_speaker,) if rep_speaker else settings.rep_names, llm=llm,
    )
    return analyze(
        transcript, analyzers, llm, scorecard_weights=settings.scorecard_weights,
        scorecard_playbook=settings.scorecard_playbook,
    )
