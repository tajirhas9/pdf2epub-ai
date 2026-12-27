"""pdf2epub command line."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from pdf2epub.config import Settings

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    rich_markup_mode="rich",
    help="Convert PDFs — scanned or digital — into clean, reflowable EPUB 3 books.",
    epilog=(
        "[dim]Quick start:[/]  pdf2epub init   →   pdf2epub run book.pdf -o ~/Books\n\n"
        "[dim]In the browser:[/]  pdf2epub ui   (setup, settings and conversions)\n\n"
        "[dim]Step by step:[/]  convert → dev (check pages in the browser) → review → build"
    ),
)
console = Console()


def _settings(
    langs: str | None = None,
    keep_work: bool | None = None,
    llm: bool | None = None,
    out_dir: Path | None = None,
    ocr_engine: str | None = None,
    page_numbers: bool | None = None,
) -> Settings:
    overrides: dict = {}
    if langs:
        overrides["langs"] = [x.strip() for x in langs.split(",") if x.strip()]
    if keep_work is not None:
        overrides["keep_work"] = keep_work
    if page_numbers is not None:
        overrides["page_numbers"] = page_numbers
    if out_dir is not None:
        overrides["out_dir"] = out_dir.expanduser().resolve()
    if ocr_engine:
        overrides["ocr_engine"] = ocr_engine
    settings = Settings(**overrides)
    if llm is not None:  # CLI flag wins over LLM_ENABLED
        settings.llm.enabled = llm
    return settings


KEEP_WORK_OPT = typer.Option(
    "--keep-work/--no-keep-work",
    help="Keep intermediates after a successful build (default: keep_work in `pdf2epub config`, off).",
)

PAGE_NUMBERS_OPT = typer.Option(
    "--page-numbers/--no-page-numbers",
    help="Show the original page numbers in the text, e.g. [42], for citing "
    "(default: page_numbers in `pdf2epub config`, off).",
)

LLM_OPT = typer.Option(
    "--llm/--no-llm",
    help="Have the LLM check every page against the scan (default: on, see `pdf2epub config`). "
    "--no-llm is fastest and fine for clean digital PDFs.",
    show_default=False,
)
OCR_OPT = typer.Option(
    "--ocr-engine",
    help="Text recognition: auto (Apple Vision on macOS, PaddleOCR elsewhere) | apple | paddle.",
    show_default=False,
)
RESTART_OPT = typer.Option(
    "--restart",
    help="Start over instead of continuing an unfinished (paused or interrupted) conversion of this file.",
)
OUTPUT_OPT = typer.Option(
    "-o",
    "--output",
    help="Folder for the EPUB (default: current folder; out/ in a git checkout). A path ending in .epub "
    "sets the exact file name.",
)


def _split_output(output: Path | None) -> tuple[Path | None, Path | None]:
    """-o value -> (exact epub path, output dir)."""
    if output is None:
        return None, None
    output = output.expanduser()
    return (output, None) if output.suffix.lower() == ".epub" else (None, output)


def _parse_pages(spec: str | None) -> set[int] | None:
    """'1-5,8' (1-based) -> {0,1,2,3,4,7}."""
    if not spec:
        return None
    out: set[int] = set()
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out.update(range(int(a) - 1, int(b or a)))
    return out


def _timings_table(stats: dict[str, float], pages: int) -> Table:
    from pdf2epub.ui import label

    t = Table(title="timings", show_header=True, header_style="dim", box=None)
    t.add_column("step")
    t.add_column("seconds", justify="right")
    t.add_column("ms/page", justify="right")
    for k, v in stats.items():
        t.add_row(label(k), f"{v:.2f}", f"{1000 * v / max(1, pages):.0f}")
    return t


VERBOSE = False


def _print_version(value: bool) -> None:
    if value:
        print(f"pdf2epub {_version()}")
        raise typer.Exit()


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Show library logs and timings")] = False,
    version: Annotated[
        bool, typer.Option("--version", callback=_print_version, is_eager=True, help="Show the version")
    ] = False,
) -> None:
    global VERBOSE
    VERBOSE = verbose
    if verbose:
        os.environ["PDF2EPUB_VERBOSE"] = "1"
        os.environ["GLOG_minloglevel"] = "0"
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s"
    )


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("pdf2epub")
    except Exception:
        return "dev"


def _header(title: str, details: list[str]) -> None:
    console.print(f"[bold]pdf2epub[/] [dim]{_version()}[/]  {title}", highlight=False)
    if details:
        console.print("[dim]" + " · ".join(d for d in details if d) + "[/]", highlight=False)
    console.print()


def _llm_line(settings: Settings) -> str:
    if not settings.llm.enabled:
        return "LLM off"
    from urllib.parse import urlparse

    host = urlparse(settings.llm.base_url).netloc or settings.llm.base_url
    return f"LLM {settings.llm.model or 'server default'} @ {host}"


def _source_details(source: Path, settings: Settings) -> list[str]:
    from pdf2epub.ingest import open_document

    try:
        n = len(open_document(source).pages)
        pages = f"{n} page{'s' if n != 1 else ''}"
    except Exception:
        pages = ""
    langs = "languages " + ", ".join(settings.langs) if settings.langs else "languages auto"
    return [pages, langs, _llm_line(settings)]


@contextmanager
def _reporting():
    from pdf2epub.ui import make_reporter

    rep = make_reporter(console)
    try:
        yield rep
    finally:
        rep.stop()


@contextmanager
def _pausable():
    """First Ctrl+C pauses after the pages in progress; a second one stops at once. Progress is kept
    either way and the next run of the same command continues from it."""
    import signal
    import threading

    flag = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield flag.is_set
        return
    previous = signal.getsignal(signal.SIGINT)

    def handler(signum, frame):
        if flag.is_set():
            signal.signal(signal.SIGINT, previous)
            raise KeyboardInterrupt
        flag.set()
        console.print("\n[yellow]Pausing after the current page…[/] [dim](Ctrl+C again to stop now)[/]")

    signal.signal(signal.SIGINT, handler)
    try:
        yield flag.is_set
    finally:
        signal.signal(signal.SIGINT, previous)


def _ensure_paddle() -> None:
    """First use: install the PaddlePaddle build that fits this computer (skip: PDF2EPUB_NO_AUTO_INSTALL=1)."""
    from pdf2epub import paddle_install as pi

    if pi.importable() or not pi.auto_install_enabled():
        return
    choice = pi.choose()
    console.print(
        f"[cyan]PaddlePaddle is not installed[/] — installing it once: {escape(choice.reason)}", highlight=False
    )
    with console.status("installing PaddlePaddle (a few hundred MB, one time)…") as status:
        build = pi.install(choice, lambda line: status.update(f"[dim]{escape(line[:110])}[/]"))
    console.print(f"[green]✓[/] PaddlePaddle {build.version} ({build.label}) installed", highlight=False)


def _convert_steps(
    settings: Settings, source: Path, pages: set[int] | None, from_stage: str | None, rep, restart: bool = False
):
    from pdf2epub import app as core
    from pdf2epub.resume import describe

    _ensure_paddle()

    def resuming(run: dict) -> None:
        console.print(f"[cyan]Resuming:[/] {describe(run)}", highlight=False)

    with _pausable() as pause_requested:
        return core.convert_and_review(
            settings,
            source,
            pages,
            from_stage,
            rep,
            resume=False if restart else None,
            pause_requested=pause_requested,
            on_resume=resuming,
        )


FROM_STAGE_HELP = (
    "Redo this step and every step after it, keeping the steps before it: "
    "rasterize, layout, text, running, figures, spreads, order, glyphs, codegen, review"
)


def _finish(settings: Settings, book_dir: Path, res, t0: float) -> None:
    """Result panel + cleanup line (shared by build and run)."""
    from pdf2epub.app import epub_chapters, latest_doc
    from pdf2epub.cleanup import cleanup_after_build
    from pdf2epub.ui import attention_items, result_panel

    doc = latest_doc(settings, book_dir)
    attention = attention_items(doc) if doc else []
    pages = len(doc.pages) if doc else 0
    console.print()
    console.print(
        result_panel(res.epub, res.valid, time.perf_counter() - t0, epub_chapters(res.epub), pages, attention)
    )
    if res.valid is False:
        console.print(f"[dim]epubcheck details: {res.report}[/]")
    if VERBOSE and doc:
        stats = book_dir / "stats.json"
        if stats.exists():
            console.print(_timings_table(json.loads(stats.read_text(encoding="utf-8")), pages))
    if cleanup_after_build(book_dir, res.valid is not False, settings.keep_work):
        console.print("[dim]intermediate files removed[/]")
    else:
        console.print(f"[dim]intermediate files kept: {book_dir}  (inspect with `pdf2epub dev`)[/]")
    if res.valid is False:
        raise typer.Exit(1)


def convert(
    source: Annotated[Path, typer.Argument(exists=True, metavar="PDF", help="PDF file (or a folder of page images)")],
    pages: Annotated[str | None, typer.Option(help="Only these pages, e.g. 1-5,9")] = None,
    from_stage: Annotated[str | None, typer.Option(help=FROM_STAGE_HELP)] = None,
    langs: Annotated[str | None, typer.Option(help="Language hints, e.g. en,ar (scripts are auto-detected)")] = None,
    llm: Annotated[bool | None, LLM_OPT] = None,
    restart: Annotated[bool, RESTART_OPT] = False,
    ocr_engine: Annotated[str | None, OCR_OPT] = None,
) -> None:
    """Extract pages and generate one Vue page per PDF page (then LLM review); no EPUB yet."""
    settings = _settings(langs, llm=llm, ocr_engine=ocr_engine)
    if from_stage in ("build", "validate"):
        raise typer.BadParameter("`convert` doesn't build the EPUB; use `pdf2epub run --from-stage build`")
    _header(source.name, _source_details(source, settings))
    t = time.perf_counter()
    with _reporting() as rep:
        doc, ctx = _convert_steps(settings, source, _parse_pages(pages), from_stage, rep, restart)
    console.print()
    console.print(
        f"[green]✓[/] Converted {len(doc.pages)} pages in {time.perf_counter() - t:.0f}s. Next:", highlight=False
    )
    console.print("  [bold]pdf2epub dev[/]     [dim]check pages side by side with the original[/]")
    console.print("  [bold]pdf2epub build[/]   [dim]make the EPUB[/]")
    if VERBOSE:
        console.print(_timings_table(ctx.stats, len(doc.pages)))


def review(
    book: Annotated[str | None, typer.Option(help="Book id or source path (default: latest)")] = None,
    pages: Annotated[str | None, typer.Option(help="Only these pages, e.g. 1-5")] = None,
    policy: Annotated[str | None, typer.Option(help="flagged | all")] = None,
    failed: Annotated[bool, typer.Option("--failed", help="Only the pages whose review failed last time")] = False,
) -> None:
    """LLM review: compares each page with its source image and applies validated fixes."""
    from pdf2epub import app as core
    from pdf2epub.review import review_failures

    settings = _settings()
    if policy:
        settings.llm.review_policy = policy
    _ensure_paddle()
    book_dir = core.resolve_book(settings, book)
    selected = _parse_pages(pages)
    if failed:
        fails = set(review_failures(book_dir))
        selected = fails if selected is None else fails & selected
        if not selected:
            console.print("[green]✓[/] no failed review pages to retry")
            return
    _header(f"review {book_dir.name}", [_llm_line(settings)])
    with _reporting() as rep, _pausable() as pause_requested:
        summary = core.review(settings, book_dir, selected, rep, pause_requested)
    console.print()
    console.print(f"[green]✓[/] {summary['text']}", highlight=False)


def _group_popen_kwargs() -> dict:
    """Start a child in its own process group, so _stop_group also stops what it starts (vite under npm)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _stop_group(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":  # no process groups to signal: end the whole tree
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return

    import signal

    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except (ProcessLookupError, PermissionError):
        pass
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)


def _announce(
    url: str, port: int, open_browser: bool, title: str, note: str, query: str = "", host: str = "127.0.0.1"
) -> None:
    """Print the address (on WSL: the one Windows can reach) and open the browser."""
    from rich.panel import Panel

    from pdf2epub.browser import is_wsl, open_url, windows_reachable, wsl_ip

    lines = []
    if is_wsl():
        # the WSL address only answers when the server listens beyond loopback (--host 0.0.0.0)
        ip = wsl_ip() if host not in ("127.0.0.1", "localhost") else None
        candidates = [url] + ([f"http://{ip}:{port}/"] if ip else [])
        with console.status("checking which address Windows can reach…"):
            reachable = windows_reachable(candidates)
        if reachable:
            url = reachable
        alt = [c for c in candidates if c != url]
        lines.append(f"[bold]{url}{query}[/]")
        if reachable is None and alt:
            lines.append(f"[dim]if that doesn't load in Windows, try {alt[0]}{query}[/]")
        elif reachable is None and not ip:
            lines.append("[dim]WSL: if Windows can't load this, restart with --host 0.0.0.0[/]")
        elif reachable and reachable != candidates[0]:
            lines.append("[dim]WSL: localhost isn't forwarded to Windows here, so this is the WSL address[/]")
    else:
        lines.append(f"[bold]{url}{query}[/]")
    opened = open_browser and open_url(url + query)
    lines.append(
        "[dim]"
        + ("opened in your browser · " if opened else "open this link in your browser · ")
        + f"{note} · Ctrl+C to stop[/]"
    )
    console.print(
        Panel("\n".join(lines), title=f"[green]{title}[/]", title_align="left", border_style="green", expand=False)
    )


def dev(
    book: Annotated[str | None, typer.Option(help="Book id or source path (default: latest)")] = None,
    port: Annotated[int, typer.Option(help="Preferred port (the next free one is used if busy)")] = 5173,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the workbench in your browser")] = True,
    host: Annotated[
        str, typer.Option(help="Listen address (default: this computer only; 0.0.0.0 in WSL if Windows needs it)")
    ] = "127.0.0.1",
) -> None:
    from pdf2epub import app as core
    from pdf2epub.browser import free_port, wait_until_up
    from pdf2epub.runtime import npm_exe

    settings = _settings()
    book_dir = core.resolve_book(settings, book)
    _header(f"workbench · {book_dir.name}", [])
    with console.status("preparing the workbench…"):
        web = core.ensure_node_modules(settings)
    port = free_port(port, host)
    url = f"http://localhost:{port}/"
    proc = subprocess.Popen(
        [
            npm_exe(),
            "run",
            "--silent",
            "dev",
            "--",
            "--host",
            host,
            "--port",
            str(port),
            "--strictPort",
            "--clearScreen",
            "false",
            "--logLevel",
            "warn",
        ],
        cwd=web,
        env=core.web_env(settings, book_dir),
        **_group_popen_kwargs(),  # own process group: stopping it also stops vite under npm
        stdin=subprocess.DEVNULL,  # vite's key shortcuts would read the terminal and get SIGTTIN-stopped
    )
    try:
        with console.status("starting the dev server…"):
            up = wait_until_up(url, alive=lambda: proc.poll() is None)
        if not up:
            raise RuntimeError("the workbench server did not start (run with -v for details)")
        _announce(url, port, open_browser, "Workbench ready", "pages update live while convert/review run", host=host)
        proc.wait()
    except KeyboardInterrupt:
        console.print("[dim]workbench stopped[/]")
    finally:
        _stop_group(proc)


def ui(
    port: Annotated[int, typer.Option(help="Preferred port (the next free one is used if busy)")] = 8765,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open it in your browser")] = True,
    host: Annotated[
        str, typer.Option(help="Listen address (default: this computer only; 0.0.0.0 in Docker or WSL)")
    ] = "127.0.0.1",
) -> None:
    """Web app: first-run setup, settings, upload a PDF and convert it (same engine as the CLI)."""
    import threading

    from pdf2epub import paddle_install as pi
    from pdf2epub.browser import free_port
    from pdf2epub.webui.server import ensure_ui, make_server

    settings = _settings()
    _header("web app", [])
    with console.status("preparing the web app…"):
        dist = ensure_ui(settings)
    if not pi.importable() and pi.auto_install_enabled():
        started = pi.INSTALLER.start()
        console.print(
            f"[cyan]Installing PaddlePaddle in the background[/] — {escape(started['reason'])}"
            " (progress in the web app)",
            highlight=False,
        )
    port = free_port(port, host)
    server, web = make_server(host, port, dist, settings)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _announce(
            f"http://localhost:{port}/",
            port,
            open_browser,
            "pdf2epub is running",
            "the link carries a private access key",
            f"?t={web.token}",
            host=host,
        )
        thread.join()
    except KeyboardInterrupt:
        busy = any(j["status"] in ("running", "cancelling") for j in web.runner.list())
        console.print(
            "[dim]stopped"
            + (" · the running conversion is saved; resume it from the web app next time[/]" if busy else "[/]")
        )
    finally:
        server.shutdown()
        web.runner.clear_uploads()


def build(
    book: Annotated[str | None, typer.Option(help="Book id or source path (default: latest)")] = None,
    output: Annotated[Path | None, OUTPUT_OPT] = None,
    keep_work: Annotated[bool | None, KEEP_WORK_OPT] = None,
    page_numbers: Annotated[bool | None, PAGE_NUMBERS_OPT] = None,
) -> None:
    """Compile the Vue pages into an EPUB (vite build), validate with epubcheck, clean up."""
    from pdf2epub import app as core

    out, out_dir = _split_output(output)
    settings = _settings(keep_work=keep_work, out_dir=out_dir, page_numbers=page_numbers)
    book_dir = core.resolve_book(settings, book)
    _header(f"build {book_dir.name}", [])
    t = time.perf_counter()
    with _reporting() as rep:
        res = core.build(settings, book_dir, out, reporter=rep)
    _finish(settings, book_dir, res, t)


def run(
    source: Annotated[Path, typer.Argument(exists=True, metavar="PDF", help="PDF file (or a folder of page images)")],
    langs: Annotated[str | None, typer.Option(help="Language hints, e.g. en,ar")] = None,
    output: Annotated[Path | None, OUTPUT_OPT] = None,
    llm: Annotated[bool | None, LLM_OPT] = None,
    keep_work: Annotated[bool | None, KEEP_WORK_OPT] = None,
    page_numbers: Annotated[bool | None, PAGE_NUMBERS_OPT] = None,
    restart: Annotated[bool, RESTART_OPT] = False,
    ocr_engine: Annotated[str | None, OCR_OPT] = None,
    from_stage: Annotated[str | None, typer.Option(help=FROM_STAGE_HELP + ", build")] = None,
) -> None:
    """One shot: convert → (LLM review) → build EPUB → validate → clean up."""
    from pdf2epub import app as core

    out, out_dir = _split_output(output)
    settings = _settings(
        langs, keep_work=keep_work, llm=llm, out_dir=out_dir, ocr_engine=ocr_engine, page_numbers=page_numbers
    )
    _header(source.name, _source_details(source, settings))
    t = time.perf_counter()
    with _reporting() as rep:
        _, ctx = _convert_steps(settings, source, None, from_stage, rep, restart)
        res = core.build(settings, ctx.book_dir, out, reporter=rep)
    _finish(settings, ctx.book_dir, res, t)


def clean(
    book: Annotated[str | None, typer.Argument(help="Book id (omit with --all)")] = None,
    all_: Annotated[bool, typer.Option("--all")] = False,
) -> None:
    """Delete intermediates of one book or all books."""
    import shutil

    from pdf2epub.cleanup import dir_size, human

    settings = _settings()
    targets = list(settings.work_dir.glob("*")) if all_ else ([settings.book_dir(book)] if book else [])
    if not targets:
        raise typer.BadParameter("give a book id or --all")
    for t in targets:
        if t.exists():
            size = dir_size(t)
            shutil.rmtree(t)
            console.print(f"removed {t} ({human(size)})")


def uninstall(yes: Annotated[bool, typer.Option("--yes", "-y")] = False) -> None:
    """Remove downloaded models/browser/epubcheck/node deps, work files, config and the stored API key."""
    from pdf2epub.cleanup import dir_size, human, remove, uninstall_targets
    from pdf2epub.config import keyring_delete
    from pdf2epub.paths import locations

    targets = uninstall_targets()
    for t in targets:
        console.print(f"  {t}  {human(dir_size(t))}")
    if not targets:
        console.print("nothing to remove")
        return
    if yes or typer.confirm("Delete all of the above?"):
        keyring_delete(_settings().llm.base_url)
        remove(targets)
        if locations().checkout:
            console.print("[green]removed[/]. Reinstall with scripts/setup.sh")
        else:
            console.print("[green]removed[/]. Remove the program with: uv tool uninstall pdf2epub  (or pipx uninstall)")


def schema(out: Path | None = None) -> None:
    """Print the IR JSON schema (used to generate TypeScript types for the workbench)."""
    from pdf2epub.ir import Document

    text = json.dumps(Document.model_json_schema(), indent=1)
    if out:
        out.write_text(text, encoding="utf-8")
    else:
        print(text)


def eval_(
    llm: Annotated[bool, typer.Option(help="Include the LLM review (slower, costs tokens)")] = False,
    doc: Annotated[str | None, typer.Option(help="Only this corpus entry")] = None,
) -> None:
    """Run the evaluation corpus (eval/corpus/*.json) and report regressions vs the last run."""
    from pdf2epub.evaluate import regressions, run_eval

    results, prev = run_eval(_settings(), llm, doc)
    t = Table(title="eval")
    for col in ("doc", "pages", "epubcheck", "text_recall", "leaked", "spreads P/R", "rtl", "s/page"):
        t.add_column(col)
    for r in results:
        if "skipped" in r:
            t.add_row(r["doc"], r["skipped"], "", "", "", "", "", "")
            continue
        t.add_row(
            r["doc"],
            str(r["pages"]),
            str(r["epubcheck"]),
            str(r["text_recall"]),
            ", ".join(r["leaked"]) or "-",
            f"{r['spread_precision']}/{r['spread_recall']}",
            f"{r['rtl_blocks']} ({'ok' if r['rtl_ok'] else 'low'})",
            str(r["seconds_per_page"]),
        )
    console.print(t)
    for r in results:
        for m in r.get("missing_text", []):
            console.print(f"  [yellow]{r['doc']} missing:[/] {m}")
    regs = regressions(results, prev)
    if regs:
        console.print("[red]regressions vs previous run:[/]\n  " + "\n  ".join(regs))
        raise typer.Exit(1)
    console.print("[green]no regressions[/]" if prev else "baseline recorded")


def init(
    provider: Annotated[
        str | None, typer.Option(help="llamacpp|lmstudio|ollama|openai|gemini|openrouter|deepseek|custom|none")
    ] = None,
    base_url: Annotated[str | None, typer.Option(help="Endpoint URL (default per provider)")] = None,
    model: Annotated[str | None, typer.Option(help="Model id (vision-capable)")] = None,
    api_key_env: Annotated[
        str | None, typer.Option(help="Read the API key from this env var (non-interactive)")
    ] = None,
    keyring: Annotated[bool, typer.Option(help="Store the API key in the OS keyring")] = True,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Non-interactive: accept defaults")] = False,
    check: Annotated[bool, typer.Option(help="Test the endpoint afterwards")] = True,
) -> None:
    """First-run setup: choose the LLM endpoint, model, API key and defaults; writes the user config."""
    import os

    from pdf2epub.setup_wizard import run_wizard

    key = os.environ.get(api_key_env) if api_key_env else None
    data = run_wizard(console, provider, base_url, model, key, keyring, yes)
    if check and data.get("llm", {}).get("enabled", True):
        llm_check()


config_app = typer.Typer(help="Show or change settings (flags and env vars still win).")


@config_app.command("path")
def config_path_cmd() -> None:
    """Print the config file location."""
    from pdf2epub.config_store import config_path

    print(config_path())


@config_app.command("show")
def config_show(all_: Annotated[bool, typer.Option("--all", help="Effective value of every setting")] = False) -> None:
    """Config file contents (secrets hidden), or with --all the effective settings from every source."""
    import tomli_w

    from pdf2epub import config_store
    from pdf2epub.paths import locations

    loc = locations()
    console.print(
        f"[dim]layout: {'git checkout' if loc.checkout else 'installed'} · config: {config_store.config_path()}[/]"
    )
    if not all_:
        data = config_store.redacted(config_store.read())
        print(tomli_w.dumps(data) if data else "(empty — run `pdf2epub init`)")
        return
    s = _settings()
    eff = s.model_dump(mode="json", exclude={"llm"})
    llm = s.llm.model_dump(mode="json")
    llm["api_key"] = "set" if s.llm.api_key else "none"
    eff["llm"] = llm
    print(tomli_w.dumps({k: v for k, v in eff.items() if v is not None}))


@config_app.command("set")
def config_set(key: str, value: str) -> None:
    """Set a value, e.g. `pdf2epub config set llm.model <model-id>` or `config set langs en,ar`."""
    from pdf2epub import config_store
    from pdf2epub.config import keyring_set

    if key == "llm.api_key":
        base = _settings().llm.base_url
        if keyring_set(base, value):
            console.print(f"API key for {base} stored in the OS keyring.")
            return
    try:
        path = config_store.set_value(key, value)
    except (KeyError, ValueError) as e:
        raise typer.BadParameter(str(e)) from e
    console.print(f"{key} updated in {path}")


@config_app.command("unset")
def config_unset(key: str) -> None:
    """Remove a value (falls back to the default)."""
    from pdf2epub import config_store
    from pdf2epub.config import keyring_delete

    if key == "llm.api_key":
        keyring_delete(_settings().llm.base_url)
    console.print(f"{key} removed from {config_store.unset_value(key)}")


def llm_check() -> None:
    """Verify the configured OpenAI-compatible endpoint (key, model, vision, JSON)."""
    import asyncio

    from pdf2epub.llm.probe import probe

    settings = _settings()
    _header("llm-check", [_llm_line(settings), "api key " + ("set" if settings.llm.api_key else "none")])
    with console.status("asking the model to read a test image…"):
        result = asyncio.run(probe(settings.llm))
    console.print(result)
    if result.startswith("[red]"):
        raise typer.Exit(1)


def install_paddle(
    cpu: Annotated[bool, typer.Option("--cpu", help="CPU build even if a GPU is present")] = False,
    gpu: Annotated[bool, typer.Option("--gpu", help="GPU build only (fail instead of falling back to CPU)")] = False,
    reinstall: Annotated[bool, typer.Option("--reinstall", help="Pick and install again even if installed")] = False,
) -> None:
    """Detect the hardware, pick the best PaddlePaddle build (NVIDIA CUDA version or CPU) and install it."""
    from pdf2epub import paddle_install as pi
    from pdf2epub.hardware import probe

    hw = probe()
    gpus = ", ".join(g.name for g in hw.gpus) or "none"
    current = pi.installed()
    _header(
        "install-paddle",
        [
            f"{hw.os} {hw.arch} · {hw.cpu_count} cores · {hw.ram_mb // 1024} GB RAM",
            f"GPU: {gpus}",
            "installed: " + (f"{current[0]} {current[1]}" if current else "nothing"),
        ],
    )
    choice = pi.choose(hw, "cpu" if cpu else "gpu" if gpu else "auto")
    console.print(escape(choice.reason), highlight=False)
    best = choice.build
    if current and best and not reinstall and current == (best.package, best.version):
        console.print("[green]✓[/] Already installed. Use --reinstall to install it again.")
        return
    try:
        build = pi.install(choice, lambda line: console.print(f"[dim]{escape(line)}[/]", highlight=False))
    except pi.InstallError as e:
        console.print(f"[red]✗[/] {e}", highlight=False)
        raise typer.Exit(1) from None
    console.print(f"[green]✓[/] PaddlePaddle {build.version} ({build.label}) is ready.", highlight=False)


# Registration order = order in `pdf2epub --help` (panels: Convert, Setup, Maintenance, Development).
app.command(rich_help_panel="Convert", help="Convert a PDF to EPUB in one go: convert → review → build.")(run)
app.command(rich_help_panel="Convert", help="Open the web app: setup, settings, upload and convert in the browser.")(ui)
app.command(rich_help_panel="Convert", help="Prepare a PDF for checking: pages, text, pictures (no EPUB yet).")(convert)
app.command(rich_help_panel="Convert", help="Open the browser workbench: original, phone, tablet and two-page views.")(
    dev
)
app.command(rich_help_panel="Convert", help="Let the LLM compare each page with the scan and fix mistakes.")(review)
app.command(rich_help_panel="Convert", help="Make the EPUB from a converted book and validate it.")(build)
app.command(rich_help_panel="Setup", help="First-run setup: LLM provider, model, API key and defaults.")(init)
app.command(rich_help_panel="Setup", help="Test the LLM connection, image reading and structured output.")(llm_check)
app.command(rich_help_panel="Setup", help="Install the best PaddlePaddle build (OCR engine) for this computer.")(
    install_paddle
)
app.add_typer(config_app, name="config", rich_help_panel="Setup")
app.command(rich_help_panel="Maintenance", help="Delete intermediate files of one book (or --all).")(clean)
app.command(rich_help_panel="Maintenance", help="Remove downloaded models, caches, settings and the stored API key.")(
    uninstall
)
app.command(
    name="eval", rich_help_panel="Development", help="Measure quality on the evaluation corpus; flags regressions."
)(eval_)
app.command(rich_help_panel="Development", help="Print the IR JSON schema (TypeScript types for the workbench).")(
    schema
)


# ---- entry point: friendly errors instead of tracebacks -------------------------------------


def entry() -> None:
    from pdf2epub.resume import Paused
    from pdf2epub.ui import error_panel

    try:
        app()
    except KeyboardInterrupt:
        console.print(
            "\n[yellow]Stopped.[/] Nothing was written to the output; the progress is kept — "
            "run the same command again to continue."
        )
        raise SystemExit(130) from None
    except Paused as exc:
        from pdf2epub.app import pause_text

        console.print(f"\n[yellow]{pause_text(exc.reason)}.[/] Progress is saved.", highlight=False)
        console.print("Run the same command again to continue where it stopped.")
        raise SystemExit(75) from None  # EX_TEMPFAIL
    except Exception as exc:  # noqa: BLE001 - top-level presentation
        if VERBOSE:
            console.print_exception(show_locals=False)
        from pdf2epub.app import explain_error

        msg, hint = explain_error(exc)
        if VERBOSE and hint.startswith("Run with -v"):
            hint = ""
        console.print(error_panel(msg, hint))
        raise SystemExit(1) from None


if __name__ == "__main__":
    entry()
