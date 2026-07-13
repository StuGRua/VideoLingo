import argparse
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

from .config_context import REPOSITORY_ROOT, use_config_path
from .integrity import ArtifactValidationError, sha256_file, validate_readable_file, validate_srt


VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv"}


def build_parser():
    parser = argparse.ArgumentParser(description="Internal isolated VideoLingo subtitle worker")
    parser.add_argument("--source-type", choices=("local", "url"), required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--workspace", required=True)
    return parser


def run_worker(source_type, source, config, workspace):
    workspace = Path(workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    os.chdir(workspace)
    _ensure_custom_terms(workspace)

    with use_config_path(config):
        from core import (
            _1_ytdlp,
            _2_asr,
            _3_1_split_nlp,
            _3_2_split_meaning,
            _4_1_summarize,
            _4_2_translate,
            _5_split_sub,
            _6_gen_sub,
        )
        from core.utils import load_key
        from core.utils.models import (
            _2_CLEANED_CHUNKS,
            _3_1_SPLIT_BY_NLP,
            _3_2_SPLIT_BY_MEANING,
            _4_1_TERMINOLOGY,
            _4_2_TRANSLATION,
            _5_REMERGED,
            _5_SPLIT_SUB,
        )

        _prepare_input(source_type, source, _1_ytdlp, load_key)
        stages = [
            ([_2_CLEANED_CHUNKS], _2_asr.transcribe),
            (
                [_3_1_SPLIT_BY_NLP, _3_2_SPLIT_BY_MEANING],
                lambda: (_3_1_split_nlp.split_by_spacy(), _3_2_split_meaning.split_sentences_by_meaning()),
            ),
            (
                [_4_1_TERMINOLOGY, _4_2_TRANSLATION],
                lambda: (_4_1_summarize.get_summary(), _4_2_translate.translate_all()),
            ),
            (
                [_5_SPLIT_SUB, _5_REMERGED, "output/src.srt", "output/trans.srt"],
                lambda: (
                    _5_split_sub.split_for_sub_main(),
                    _6_gen_sub.align_timestamp_main(include_audio=False),
                ),
            ),
        ]
        _resume_stages(stages)
        validate_srt("output/src.srt")
        validate_srt("output/trans.srt")


def _prepare_input(source_type, source, ytdlp, load_key):
    output = Path("output")
    output.mkdir(parents=True, exist_ok=True)
    if _valid_input_manifest(output):
        return
    if source_type == "url":
        ytdlp.download_video_ytdlp(
            source,
            resolution=load_key("ytb_resolution"),
            update=False,
        )
        return

    source_path = Path(source).resolve()
    destination = output / source_path.name
    if destination.exists() and sha256_file(destination) != sha256_file(source_path):
        raise RuntimeError("Existing worker input does not match the requested local video")
    if not destination.exists():
        shutil.copy2(source_path, destination)
    ytdlp.write_input_manifest(str(destination), "video")


def _valid_input_manifest(output):
    output = Path(output).resolve()
    manifest_path = output / "input_manifest.json"
    if not manifest_path.is_file():
        return False
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        media = Path(value["path"])
        if not media.is_absolute():
            media = Path.cwd() / media
        media = media.resolve()
        if media.parent != output:
            raise RuntimeError("Worker media path escapes its output directory")
        return (
            value.get("type") == "video"
            and media.suffix.lower() in VIDEO_SUFFIXES
            and validate_readable_file(media).is_file()
        )
    except (KeyError, OSError, ValueError, ArtifactValidationError):
        return False


def _resume_stages(stages):
    first_incomplete = next(
        (index for index, (paths, _) in enumerate(stages) if not _checkpoint_complete(paths)),
        len(stages),
    )
    for paths, _ in stages[first_incomplete:]:
        for path in paths:
            candidate = Path(path)
            if candidate.is_file():
                candidate.unlink()
    for paths, operation in stages[first_incomplete:]:
        operation()
        if not _checkpoint_complete(paths):
            raise RuntimeError("Subtitle stage did not produce a complete checkpoint")


def _checkpoint_complete(paths):
    try:
        for path in paths:
            if str(path).endswith(".srt"):
                validate_srt(path)
            else:
                validate_readable_file(path)
        return True
    except (ArtifactValidationError, OSError):
        return False


def _ensure_custom_terms(workspace):
    destination = workspace / "custom_terms.xlsx"
    source = REPOSITORY_ROOT / "custom_terms.xlsx"
    if not destination.exists() and source.is_file():
        shutil.copy2(source, destination)


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        run_worker(args.source_type, args.source, args.config, args.workspace)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
