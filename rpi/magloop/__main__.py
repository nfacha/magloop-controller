"""Entry point: python -m magloop [--config PATH] [--host H] [--port P] [--mock]"""
import argparse
import os


def main() -> None:
    p = argparse.ArgumentParser(prog="magloop", description="MagLoop tuner web controller")
    p.add_argument("--config", help="path to config.yaml (default: $MAGLOOP_CONFIG or ./config.yaml)")
    p.add_argument("--host", help="override server.host")
    p.add_argument("--port", type=int, help="override server.port")
    p.add_argument("--mock", action="store_true", help="force the simulated GPIO backend")
    args = p.parse_args()
    if args.config:
        os.environ["MAGLOOP_CONFIG"] = args.config
    if args.mock:
        os.environ["MAGLOOP_BACKEND"] = "mock"

    import logging
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
    from .config import load_config
    from .app import create_app

    cfg = load_config()
    app = create_app(cfg)
    uvicorn.run(app, host=args.host or cfg.server.host, port=args.port or cfg.server.port,
                log_level="info", proxy_headers=True)


if __name__ == "__main__":
    main()
