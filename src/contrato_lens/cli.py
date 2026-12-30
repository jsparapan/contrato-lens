"""Starts the web interface. Every analysis happens there."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace

import uvicorn

from contrato_lens.analysis.playbook import PlaybookError
from contrato_lens.config import DEMO_NOTICE, Settings
from contrato_lens.contract.security import configure_logging
from contrato_lens.errors import AppError
from contrato_lens.web.app import create_app


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contrato-lens",
        description="Inicia a interface de triagem de contratos. Abra o endereço mostrado no navegador.",
    )
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument(
        "--modelo", metavar="FORNECEDOR/MODELO", help="padrão: variável CONTRATO_LENS_MODEL"
    )
    choice.add_argument(
        "--demo", action="store_true", help="usa respostas simuladas, sem chave e sem custo"
    )
    parser.add_argument(
        "--revisor", metavar="FORNECEDOR/MODELO", help="modelo do segundo revisor, se for outro"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--porta", type=int, default=8101)
    return parser


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings()
    if args.demo:
        settings = replace(settings, demo=True)
    if args.modelo:
        # Also the reviewer: the environment must not add a provider the command does not name.
        settings = replace(settings, demo=False, model=args.modelo, review_model=args.modelo)
    if args.revisor:
        settings = replace(settings, review_model=args.revisor)
    return settings


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles default to a legacy code page.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    configure_logging(logging.INFO)
    try:
        settings = _settings(args)
        app = create_app(settings)
    except AppError as exc:
        print(f"Erro ({exc.code}): {exc.message}", file=sys.stderr)
        return 2
    except (PlaybookError, OSError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    if settings.demo:
        print(DEMO_NOTICE, file=sys.stderr)
    else:
        names = " e ".join(settings.models)
        print(f"O texto de cada contrato será enviado a: {names}.", file=sys.stderr)
    uvicorn.run(app, host=args.host, port=args.porta)
    return 0
