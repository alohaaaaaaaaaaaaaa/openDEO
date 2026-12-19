"""Shared rules for sourcing pictures in the CLI and studio."""

DEFAULT_VISUAL_BUDGET_CNY = 6.0


def original_only(visual: dict | None) -> bool:
    """A per-shot source restriction, never inferred from the topic or prose."""
    return (visual or {}).get("original_only") is True


def generated_picture(take: dict) -> bool:
    """Use explicit provenance, never guess whether an unmarked local file is genuine."""
    generator = str(take.get("generator") or "").strip().lower()
    label = "".join(str(take.get("label") or "").split()).upper()
    return (take.get("origin") == "generated" or generator.startswith(("ai_", "animation:"))
            or generator in ("generated", "animation", "frame_still", "text_card", "quote_card")
            or label == "AI生成" or label.startswith("AI生成·"))
