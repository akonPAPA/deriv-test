"""Run the supplied files without a web server, identity provider, or model key."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from ticket_service.cache import Database
from ticket_service.pipeline import Pipeline, load_data

ROOT = Path(__file__).resolve().parent

def write_results(results, debug, output):
    output.mkdir(parents=True, exist_ok=True)
    staged = []
    try:
        # Stage both fully validated documents before replacing either destination.
        for name, value in [('results.json', results), ('debug_report.json', debug)]:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=output, delete=False) as f:
                staged.append((Path(f.name), output / name))
                json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
                f.write('\n'); f.flush(); os.fsync(f.fileno())
        for source, target in staged:
            source.replace(target)
    finally:
        for source, _ in staged:
            source.unlink(missing_ok=True)

def run(data_dir=ROOT, output_dir=ROOT, mode='auto', cache_path=None, refresh=False):
    tickets, articles = load_data(data_dir)
    pipeline = Pipeline(articles, Database(cache_path or ROOT / '.runtime/cache.sqlite3'), mode=mode)
    processed = [pipeline.process(ticket, refresh=refresh) for ticket in tickets]
    results = [result.model_dump() for result, _ in processed]
    debug = [trace for _, trace in processed]
    write_results(results, debug, Path(output_dir))
    return results, debug

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['auto', 'offline'], default='auto')
    parser.add_argument('--data-dir', type=Path, default=ROOT)
    parser.add_argument('--output-dir', type=Path, default=ROOT)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--refresh-cache', action='store_true')
    args = parser.parse_args()
    try:
        results, _ = run(args.data_dir, args.output_dir, args.mode, args.cache, args.refresh_cache)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'Input/output validation failed: {exc}\n')
    print(f'Wrote {len(results)} validated results and debug_report.json to {args.output_dir}')
