"""Command line. Commands and options are in Portuguese, like the rest of the interface."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from contrato_lens import adjustment, console
from contrato_lens.analysis.batch import Journal, run_batch
from contrato_lens.analysis.pipeline import analyse, run_sync
from contrato_lens.analysis.playbook import PlaybookError, load_playbook
from contrato_lens.analysis.report import Report
from contrato_lens.config import DEMO_NOTICE, Settings
from contrato_lens.contract.document import Document, DocumentError, from_bytes
from contrato_lens.contract.security import configure_logging
from contrato_lens.errors import AppError
from contrato_lens.llm.demo import SAMPLES_DIR, refuse_real_contract, sample_paths
from contrato_lens.llm.factory import create_batch_client, create_client
from contrato_lens.sources import pncp
from contrato_lens.sources.http import Provenance, PublicHttp

DEFAULT_SAMPLE = SAMPLES_DIR / "servicos-software.md"
CONTRACT_SUFFIXES = {".md", ".txt", ".pdf"}


def _show(lines: Iterable[str]) -> None:
    print("\n".join(lines))


def _load(args: argparse.Namespace, settings: Settings) -> tuple[Document, Provenance | None]:
    if args.pncp:
        if settings.demo:
            raise refuse_real_contract()
        found = pncp.import_contract(PublicHttp(settings.cache_dir), args.pncp)
        return found.value, found.provenance
    path = Path(args.arquivo) if args.arquivo else DEFAULT_SAMPLE
    if not path.is_file():
        raise DocumentError(f"Arquivo não encontrado: {path}")
    return from_bytes(path.name, path.read_bytes()), None


def _announce(settings: Settings) -> None:
    if settings.models:
        names = " e ".join(settings.models)
        print(f"O texto do contrato será enviado a: {names}.", file=sys.stderr)


def _analyse(args: argparse.Namespace, settings: Settings) -> int:
    client = create_client(settings)
    playbook = load_playbook(settings.playbook_path)
    document, source = _load(args, settings)
    _announce(settings)
    report = run_sync(analyse(document, playbook, settings, simulated=client.simulated), client)
    report.source = source
    if args.json:
        print(report.model_dump_json(indent=2))
        return 0
    _show(console.report_lines(report))
    if args.reajuste:
        _adjust_report(report, settings)
    return 0


def _adjust_report(report: Report, settings: Settings) -> None:
    """Runs after the report is on screen, so a source failure never hides the analysis."""
    found = adjustment.suggest(report)
    if found.missing:
        print(f"\nReajuste não calculado. O contrato não informa: {', '.join(found.missing)}.")
        return
    try:
        request = adjustment.AdjustmentRequest.model_validate(found.model_dump())
    except ValidationError as exc:
        print(f"\nReajuste não calculado: {exc.errors()[0]['msg']}")
        return
    result = adjustment.calculate(PublicHttp(settings.cache_dir), request)
    _show(console.adjustment_lines(result))


def _batch(args: argparse.Namespace, settings: Settings) -> int:
    paths = sample_paths()
    if args.pasta:
        paths = sorted(p for p in Path(args.pasta).iterdir() if p.suffix in CONTRACT_SUFFIXES)
    documents = []
    for path in paths:
        try:
            documents.append(from_bytes(path.name, path.read_bytes()))
        except DocumentError as exc:
            print(f"Ignorado {path.name}: {exc}", file=sys.stderr)
    if not documents:
        raise DocumentError("Nenhum contrato .md, .txt ou .pdf legível na pasta.")
    client = create_batch_client(settings)
    _announce(settings)
    result = run_batch(
        documents,
        load_playbook(settings.playbook_path),
        settings,
        client,
        journal=Journal(Path(args.diario) if client.resumable else None),
    )
    _show(console.batch_lines(result))
    if args.saida:
        out = Path(args.saida)
        out.mkdir(parents=True, exist_ok=True)
        for custom_id, report in result.reports.items():
            target = out / f"{custom_id}.json"
            target.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    for custom_id, error in result.errors.items():
        print(f"Falhou {custom_id}: {error.message}", file=sys.stderr)
    return 1 if result.errors else 0


def _adjust(args: argparse.Namespace, settings: Settings) -> int:
    try:
        request = adjustment.AdjustmentRequest(
            index=args.indice,
            amount=args.valor,
            start=args.inicio,
            end=args.fim,
            periodicity_months=args.meses,
        )
    except ValidationError as exc:
        print(f"Entrada inválida: {exc.errors()[0]['msg']}", file=sys.stderr)
        return 2
    result = adjustment.calculate(PublicHttp(settings.cache_dir), request)
    _show(console.adjustment_lines(result))
    return 0


def _search(args: argparse.Namespace, settings: Settings) -> int:
    http = PublicHttp(settings.cache_dir)
    found = pncp.search(http, args.desde, args.ate or args.desde, args.pagina)
    _show(console.search_lines(found.value, found.provenance, args.pagina))
    return 0


def _web(args: argparse.Namespace, settings: Settings) -> int:
    import uvicorn

    from contrato_lens.web.app import create_app

    app = create_app(settings)
    _announce(settings)
    uvicorn.run(app, host=args.host, port=args.porta)
    return 0


def _parser() -> argparse.ArgumentParser:
    model = argparse.ArgumentParser(add_help=False)
    choice = model.add_mutually_exclusive_group()
    choice.add_argument(
        "--modelo", metavar="FORNECEDOR/MODELO", help="padrão: variável CONTRATO_LENS_MODEL"
    )
    model.add_argument(
        "--revisor", metavar="FORNECEDOR/MODELO", help="modelo do segundo revisor, se for outro"
    )
    choice.add_argument(
        "--demo", action="store_true", help="usa respostas simuladas, sem chave e sem custo"
    )
    parser = argparse.ArgumentParser(
        prog="contrato-lens", description="Triagem de contratos com evidência verificada."
    )
    commands = parser.add_subparsers(required=True, metavar="comando")

    web = commands.add_parser("web", parents=[model], help="abre a interface no navegador")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--porta", type=int, default=8101)
    web.set_defaults(run=_web)

    one = commands.add_parser("analisar", parents=[model], help="analisa um contrato")
    source = one.add_mutually_exclusive_group()
    source.add_argument("arquivo", nargs="?", help=".pdf, .md ou .txt; sem ele, usa um exemplo")
    source.add_argument("--pncp", metavar="CONTROLE", help="baixa um contrato público do PNCP")
    one.add_argument(
        "--reajuste", action="store_true", help="calcula o reajuste com índices do Banco Central"
    )
    one.add_argument("--json", action="store_true", help="imprime só o relatório, em JSON")
    one.set_defaults(run=_analyse)

    batch = commands.add_parser("lote", parents=[model], help="analisa uma pasta em lote")
    batch.add_argument("pasta", nargs="?", help="sem ela, usa os contratos de exemplo")
    batch.add_argument("--saida", help="pasta para os relatórios em JSON")
    batch.add_argument(
        "--diario", default="lote.journal.json", help="arquivo que permite retomar o lote"
    )
    batch.set_defaults(run=_batch)

    adjust = commands.add_parser("reajuste", help="calcula um reajuste avulso")
    adjust.add_argument("indice", help="IPCA, IGP-M ou INPC")
    adjust.add_argument("valor", help="em reais, com ponto decimal: 10000.00")
    adjust.add_argument("inicio", type=date.fromisoformat, help="AAAA-MM-DD")
    adjust.add_argument("fim", type=date.fromisoformat, help="AAAA-MM-DD")
    adjust.add_argument("--meses", type=int, default=12, help="periodicidade (padrão: 12)")
    adjust.set_defaults(run=_adjust)

    search = commands.add_parser("pncp", help="lista contratos públicos por data de publicação")
    search.add_argument("--desde", type=date.fromisoformat, required=True, help="AAAA-MM-DD")
    search.add_argument("--ate", type=date.fromisoformat, help="padrão: o mesmo dia")
    search.add_argument("--pagina", type=int, default=1)
    search.set_defaults(run=_search)
    return parser


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings()
    if not hasattr(args, "demo"):
        return settings
    if args.demo:
        settings = replace(settings, demo=True)
    if args.modelo:
        # Also the reviewer: the environment must not add a provider the command does not name.
        settings = replace(settings, demo=False, model=args.modelo, review_model=args.modelo)
    if args.revisor:
        settings = replace(settings, review_model=args.revisor)
    if settings.demo:
        print(DEMO_NOTICE, file=sys.stderr)
    return settings


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles default to a legacy code page.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    configure_logging(logging.INFO if args.run is _web else logging.WARNING)
    try:
        settings = _settings(args)
        return args.run(args, settings)
    except AppError as exc:
        print(f"Erro ({exc.code}): {exc.message}", file=sys.stderr)
    except (DocumentError, PlaybookError, OSError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
    return 2
