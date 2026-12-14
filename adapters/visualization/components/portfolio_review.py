"""Pointer line for the portfolio tab: actions live on Home."""

from __future__ import annotations


def build_home_pointer_html() -> str:
    """My Portfolio has no verdict of its own; Home is the one source of actions."""
    return (
        '<div style="border:1px solid #E2E8F0;background:#F8FAFC;border-radius:10px;'
        'padding:12px 16px;font-size:.88rem;color:#334155;">'
        "Actions and research for this week are on Home."
        "</div>"
    )
