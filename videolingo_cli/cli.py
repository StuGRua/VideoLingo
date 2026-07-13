import argparse
import json
import sys
from contextlib import redirect_stdout

from .application import execute
from .models import CliResult, ExitCode, JobStatus, StructuredError
from .request import DEFAULT_CONFIG_PATH, DEFAULT_OUTPUT_DIR, DEFAULT_WORK_DIR, CliRequest, RequestValidationError
from .service import SubtitlePipeline


class ArgumentError(ValueError):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgumentError(message)


def build_parser():
    parser = JsonArgumentParser(description="Run the VideoLingo subtitle pipeline")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", help="Local media file")
    source.add_argument("--url", help="HTTP(S) video URL")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser


def run(argv=None, pipeline=None):
    try:
        args = build_parser().parse_args(argv)
        request = CliRequest.create(args.input, args.url, args.config, args.work_dir, args.output_dir)
        return execute(request, pipeline or SubtitlePipeline())
    except (ArgumentError, RequestValidationError) as exc:
        error = StructuredError("invalid_argument", str(exc))
        return CliResult(JobStatus.FAILED, ExitCode.INVALID_ARGUMENT, str(exc), error=error)
    except KeyboardInterrupt:
        error = StructuredError("interrupted", "Execution interrupted")
        return CliResult(JobStatus.INTERRUPTED, ExitCode.INTERRUPTED, error.message, error=error)


def main(argv=None, pipeline=None):
    with redirect_stdout(sys.stderr):
        result = run(argv, pipeline)
    print(json.dumps(result.to_dict(), ensure_ascii=False, separators=(",", ":")))
    return int(result.exit_code)
