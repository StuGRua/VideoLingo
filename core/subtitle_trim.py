import re

from rich.panel import Panel

from core.prompts import get_subtitle_trim_prompt
from core.utils import ask_gpt, load_key, rprint


_ESTIMATOR = None


def check_len_then_trim(text, duration):
    """Shorten display subtitles without importing the dubbing pipeline."""
    global _ESTIMATOR
    if _ESTIMATOR is None:
        from core.tts_backend.estimate_duration import init_estimator

        _ESTIMATOR = init_estimator()
    from core.tts_backend.estimate_duration import estimate_duration

    speed_factor = load_key("speed_factor")
    estimated_duration = estimate_duration(text, _ESTIMATOR) / speed_factor["max"]

    rprint(
        f"Subtitle text: {text}, "
        f"[bold green]Estimated reading duration: {estimated_duration:.2f} seconds[/bold green]"
    )
    if estimated_duration <= duration:
        return text

    rprint(
        Panel(
            f"Estimated reading duration {estimated_duration:.2f} seconds exceeds "
            f"given duration {duration:.2f} seconds, shortening...",
            title="Processing",
            border_style="yellow",
        )
    )
    prompt = get_subtitle_trim_prompt(text, duration)

    def valid_trim(response):
        if "result" not in response:
            return {"status": "error", "message": "No result in response"}
        return {"status": "success", "message": ""}

    try:
        response = ask_gpt(
            prompt,
            resp_type="json",
            log_title="sub_trim",
            valid_def=valid_trim,
        )
        shortened_text = response["result"]
    except Exception:
        rprint(
            "[bold red]🚫 AI refused to answer due to sensitivity, "
            "so manually remove punctuation[/bold red]"
        )
        shortened_text = re.sub(r"[,.!?;:，。！？；：]", " ", text).strip()
    rprint(
        Panel(
            f"Subtitle before shortening: {text}\nSubtitle after shortening: {shortened_text}",
            title="Subtitle Shortening Result",
            border_style="green",
        )
    )
    return shortened_text
