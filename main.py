"""CrawlMaster command-line and dashboard entry point.

Usage (Universal Crawl — default):
    python main.py https://example.com
    python main.py https://example.com --max-pages 500
    python main.py https://example.com --max-depth 3 --output ./reports
    python main.py https://example.com --resume

Usage (Web Dashboard Server):
    python main.py --mode server
"""

import asyncio
import argparse
import logging
import os
import sys
import ipaddress

from dotenv import load_dotenv

from backend.core.config import PipelineConfig, CrawlerConfig
from backend.paths import OUTPUT_DIR, migrate_legacy_cli_checkpoint
from backend.discovery.url_utils import extract_base_domain, normalize_url

load_dotenv()


def setup_logging(verbose: bool = False):
    """Configure logging."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%H:%M:%S",
    )


def parse_mode(value: str) -> str:
    """Parse a supported mode and explain the removal of the old job mode."""
    if value == "jobs":
        raise argparse.ArgumentTypeError(
            "The IT job mode was removed in v0.1.0. Use '--mode crawl' "
            "or check out tag pre-job-removal."
        )
    return value


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="CrawlMaster website crawler and dashboard"
    )
    parser.add_argument(
        "url",
        nargs="?",
        help="Website URL to crawl (required for crawl, ignored for server)",
    )

    # ── Mode selector ──
    parser.add_argument(
        "--mode",
        type=parse_mode,
        choices=["crawl", "server"],
        default="crawl",
        help="Execution mode: 'crawl' (default) or 'server' (Web UI)",
    )

    # ── Universal crawl options ──
    crawl_group = parser.add_argument_group("Universal Crawl Options")
    crawl_group.add_argument(
        "--max-pages",
        type=int,
        default=200,
        help="Maximum pages to crawl (default: 200)",
    )
    crawl_group.add_argument(
        "--max-discovered-urls",
        type=int,
        default=1000,
        help="Maximum unique URLs to discover/enqueue (default: 1000)",
    )
    crawl_group.add_argument(
        "--max-depth",
        type=int,
        default=5,
        help="Maximum link-follow depth (default: 5)",
    )
    crawl_group.add_argument(
        "--max-time",
        type=int,
        default=30,
        help="Time budget in minutes (default: 30)",
    )
    crawl_group.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="Delay between requests in seconds (default: 1.5)",
    )
    crawl_group.add_argument(
        "--concurrent",
        type=int,
        default=3,
        help="Max concurrent requests (default: 3)",
    )
    crawl_group.add_argument(
        "--no-robots",
        action="store_true",
        help="Ignore robots.txt restrictions",
    )
    crawl_group.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted crawl from checkpoint",
    )
    crawl_group.add_argument(
        "--output",
        dest="output_dir",
        default=str(OUTPUT_DIR),
        help="Output directory for reports (default: ./output)",
    )
    crawl_group.add_argument(
        "--format",
        nargs="+",
        choices=["markdown", "json"],
        default=["markdown", "json"],
        help="Output formats (default: markdown json)",
    )

    # ── Fetch pipeline options ──
    fetch_group = parser.add_argument_group("Fetch Pipeline Options")
    fetch_group.add_argument(
        "--disable-browser",
        action="store_true",
        help="Disable browser-based stages (Crawl4AI + Scrapling)",
    )
    fetch_group.add_argument(
        "--disable-jina",
        action="store_true",
        help="Disable the Jina reader proxy stage",
    )
    fetch_group.add_argument(
        "--jina-key",
        default="",
        help="Jina API key fallback; prefer JINA_API_KEY",
    )

    # ── Global options ──
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Timeout per page fetch in seconds (default: 30)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="[server mode, development only] Reload on source changes",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Server bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Server port (default: 8000)",
    )

    return parser.parse_args()


# ═══════════════════════════════════════════════════════════════════════
# Universal Crawl Mode
# ═══════════════════════════════════════════════════════════════════════


async def run_universal_crawl(args):
    """Run the universal website crawler."""
    from backend.crawler.orchestrator import CrawlOrchestrator
    from backend.exporters.markdown_report import generate_markdown_report
    from backend.exporters.json_export import export_json

    # Build pipeline config
    pipeline_config = PipelineConfig(
        timeout=args.timeout,
        enable_crawl4ai=not args.disable_browser,
        enable_scrapling=not args.disable_browser,
        enable_jina=not args.disable_jina,
        jina_api_key=os.getenv("JINA_API_KEY") or args.jina_key,
    )

    checkpoint_file = migrate_legacy_cli_checkpoint(
        extract_base_domain(normalize_url(args.url))
    )

    # Build crawler config
    crawler_config = CrawlerConfig(
        max_pages=args.max_pages,
        max_discovered_urls=args.max_discovered_urls,
        max_depth=args.max_depth,
        max_time_minutes=args.max_time,
        request_delay=args.delay,
        max_concurrent=args.concurrent,
        respect_robots=not args.no_robots,
        checkpoint_file=str(checkpoint_file),
        pipeline=pipeline_config,
    )

    # Create orchestrator
    orchestrator = CrawlOrchestrator(
        max_pages=crawler_config.max_pages,
        max_discovered_urls=crawler_config.max_discovered_urls,
        max_depth=crawler_config.max_depth,
        max_time_minutes=crawler_config.max_time_minutes,
        request_delay=crawler_config.request_delay,
        max_concurrent=crawler_config.max_concurrent,
        respect_robots=crawler_config.respect_robots,
        checkpoint_every=crawler_config.checkpoint_every,
        checkpoint_file=crawler_config.checkpoint_file,
        pipeline_config=pipeline_config,
    )

    # Progress display
    def show_progress(completed, total, current_url):
        url_display = current_url[:60] + "..." if len(current_url) > 60 else current_url
        print(f"\r  [{completed}/{total}] {url_display}        ", end="", flush=True)

    print(f"\n[*] Universal Crawler -- {args.url}")
    print(f"    Max pages: {args.max_pages} | Depth: {args.max_depth} | "
          f"Time limit: {args.max_time} min")
    print(f"    {'Ignoring' if args.no_robots else 'Respecting'} robots.txt")
    if args.resume:
        print(f"    Attempting to resume from checkpoint...")
    print()

    # Run crawl
    report = await orchestrator.crawl(
        url=args.url,
        resume=args.resume,
        progress_callback=show_progress,
    )

    print()  # newline after progress

    # Determine output directory
    output_dir = os.path.join(args.output_dir, report.domain)

    # Generate outputs
    generated_files = []

    if "markdown" in args.format:
        md_path = generate_markdown_report(report, output_dir)
        generated_files.append(md_path)

    if "json" in args.format:
        json_path = export_json(report, output_dir)
        generated_files.append(json_path)

    # Print summary
    print(f"\n{'='*60}")
    print(f"CRAWL SUMMARY -- {report.domain}")
    print(f"{'='*60}")
    print(f"  Pages crawled:  {report.total_pages_crawled}")
    print(f"  Failed pages:   {report.failed_pages}")
    print(f"  Total words:    {report.total_words:,}")
    print(f"  Total images:   {report.total_images}")
    print(f"  Emails found:   {len(report.all_emails)}")
    print(f"  Social links:   {len(report.social_media)}")
    print(f"{'='*60}")

    if generated_files:
        print(f"\nOutput files:")
        for fp in generated_files:
            size_kb = os.path.getsize(fp) / 1024
            print(f"   -> {fp} ({size_kb:.1f} KB)")

    print()


# ═══════════════════════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════════════════════


def run_server(reload: bool = False, host: str = "127.0.0.1", port: int = 8000):
    """Start the FastAPI Web Dashboard."""
    try:
        import uvicorn
    except ImportError:
        print("Error: uvicorn is not installed.")
        print("Please ensure you are using the 'crawl' virtual environment or run: pip install uvicorn fastapi")
        sys.exit(1)

    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host.lower() in {"localhost", "localhost.localdomain"}
    if not is_loopback and not os.getenv("CRAWLMASTER_TOKEN", "").strip():
        print("Error: non-loopback binding requires CRAWLMASTER_TOKEN.", file=sys.stderr)
        sys.exit(2)

    print("\n" + "="*60)
    print("🚀 Starting CrawlMaster Web Dashboard")
    print(f"🌐 Access the dashboard at: http://{host}:{port}")
    print("="*60 + "\n")

    # Fix for Playwright/asyncio NotImplementedError on Windows
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    # Run the FastAPI application from the backend API module
    uvicorn.run("backend.api.server:app", host=host, port=port, reload=reload)


def main():
    args = parse_args()
    setup_logging(args.verbose)

    if args.mode == "server":
        run_server(reload=args.reload, host=args.host, port=args.port)
    else:
        if not args.url:
            print("Error: URL is required for 'crawl' mode.")
            sys.exit(1)
        asyncio.run(run_universal_crawl(args))


if __name__ == "__main__":
    main()
