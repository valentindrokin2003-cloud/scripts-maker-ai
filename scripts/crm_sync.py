#!/usr/bin/env python3
"""CLI for CRM-driven B2B script generation.

Three modes:

    python scripts/crm_sync.py list
        Show 20 most recent «Подбор контрагентов B2B» requests from CRM.

    python scripts/crm_sync.py show <record_id>
        Print details + file list for one request.

    python scripts/crm_sync.py process <record_id>
        Download brief from CRM, enrich it with CRM name + INN, run the
        full B2B pipeline, save notebook to output/crm/<record_id>/.

Requires:
    * ``~/.sbercrm/auth.json`` (run ``scripts/sbercrm_login.py`` first)
    * ``DEEPSEEK_API_KEY`` in .env (for actual generation)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src.crm_client import (
    CRMClient,
    CRMError,
    DEFAULT_AUTH_PATH,
)
from src.excel_enricher import enrich_brief_copy

logger = logging.getLogger(__name__)


def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def cmd_list(client: CRMClient, args: argparse.Namespace) -> int:
    limit = args.limit
    print(f"Fetching up to {limit} most recent B2B requests from CRM...\n")
    requests = client.list_b2b_requests(max_records=limit)
    if not requests:
        print("No B2B requests found.")
        return 0

    print(f"Found {len(requests)} requests:")
    print()
    for r in requests:
        print(f"  [{r.reg_number}] {r.name[:80]}")
        print(f"    state    : {r.state}")
        print(f"    owner    : {r.owner}")
        print(f"    org      : {r.organization_name}")
        print(f"    deadline : {r.deadline}")
        print(f"    id       : {r.record_id}")
        print(f"    url      : {r.web_url}")
        print()
    return 0


def cmd_show(client: CRMClient, args: argparse.Namespace) -> int:
    record_id = args.record_id
    request = client.get_request(record_id)
    print(f"=== {request.name} ===\n")
    print(f"  reg_number : {request.reg_number}")
    print(f"  state      : {request.state}")
    print(f"  owner      : {request.owner}")
    print(f"  org        : {request.organization_name}")
    print(f"  product    : {request.product} / {request.sub_product}")
    print(f"  bank       : {request.territorial_bank}")
    print(f"  segment    : {request.customer_segment}")
    print(f"  deadline   : {request.deadline}")
    print(f"  created    : {request.created_date}")
    print(f"  url        : {request.web_url}")
    print(f"  comment    : {(request.comment or '')[:200]}")
    print()

    inn = client.get_inn(record_id)
    print(f"  INN        : {inn}")

    print("\n  Files:")
    files = client.list_files(record_id)
    if not files:
        print("    (no files attached)")
    for f in files:
        print(f"    {_format_size(f.size):>10}  {f.type or '?':>5}  {f.name}")

    brief = client.find_brief_for_request(record_id)
    print()
    if brief:
        print(f"  Auto-detected brief: {brief.name}")
    else:
        print("  No Excel brief detected — pipeline won't run without one.")
    return 0


def cmd_process(client: CRMClient, args: argparse.Namespace) -> int:
    # Lazy imports — these pull in openai, sentence-transformers, etc.
    from dotenv import load_dotenv
    from src.llm_client import check_client_connection, create_openai_client
    from src.pipeline import run_pipeline
    from src.settings import AgentSettings

    record_id = args.record_id
    output_root = Path(args.output_dir)
    request_workspace = output_root / record_id
    request_workspace.mkdir(parents=True, exist_ok=True)

    print(f"[1/4] Fetching brief from CRM (record {record_id})...")
    bundle = client.fetch_brief_bundle(record_id, request_workspace / "downloads")
    request = bundle["request"]
    inn = bundle["inn"]
    raw_brief = bundle["brief_path"]
    print(f"      organization : {request.organization_name}")
    print(f"      INN          : {inn}")
    print(f"      brief file   : {raw_brief.name} ({_format_size(raw_brief.stat().st_size)})")

    print("\n[2/4] Enriching brief copy with CRM name + INN...")
    enriched_path = request_workspace / f"{request.name_safe}_enriched.xlsx"
    client_name = request.organization_name or request.name
    enrich_brief_copy(
        raw_brief,
        enriched_path,
        client_name=client_name,
        client_inn=inn,
    )
    print(f"      enriched file: {enriched_path.name}")

    print("\n[3/4] Initialising DeepSeek client...")
    load_dotenv()
    settings = AgentSettings.from_env()
    if not settings.api_key:
        print("ERROR: DEEPSEEK_API_KEY not set in environment.")
        return 1
    ds_client = create_openai_client(settings)
    if not args.skip_api_check:
        check_client_connection(ds_client, settings, logger)

    print("\n[4/4] Running B2B pipeline (this may take 30-90 seconds)...")
    result = run_pipeline(
        str(enriched_path),
        str(request_workspace),
        settings,
        ds_client,
        progress=lambda msg: print(f"      {msg}"),
    )

    if result.status == "needs_revision":
        print("\nBrief requires revision. Generation stopped.")
        if result.review:
            for i, issue in enumerate(result.review.issues, start=1):
                print(f"  {i}. [{issue.severity}] {issue.title}")
                print(f"     {issue.detail}")
        return 2

    print(f"\n✓ Done! Notebook saved to: {result.output_path}")
    print(f"  Workspace: {request_workspace}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="CRM-driven B2B script generation")
    parser.add_argument(
        "--auth-path",
        default=str(DEFAULT_AUTH_PATH),
        help=f"Auth state file (default: {DEFAULT_AUTH_PATH}).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List recent B2B requests from CRM.")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Show details of a single request.")
    p_show.add_argument("record_id")
    p_show.set_defaults(func=cmd_show)

    p_proc = sub.add_parser("process", help="Download brief and run pipeline.")
    p_proc.add_argument("record_id")
    p_proc.add_argument("--output-dir", default="output/crm")
    p_proc.add_argument("--skip-api-check", action="store_true")
    p_proc.set_defaults(func=cmd_process)

    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    try:
        client = CRMClient(auth_path=args.auth_path)
    except CRMError as exc:
        print(f"Cannot init CRM client: {exc}")
        print("Run: python scripts/sbercrm_login.py")
        return 1

    try:
        return args.func(client, args)
    except CRMError as exc:
        print(f"\nCRM error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
