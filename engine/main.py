import logging
import sys

from shared.config import load_config

from engine.scheduler import build_scheduler
from engine.startup_checks import run_startup_checks


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logger = logging.getLogger("engine")

    app_cfg = load_config()
    logger.info("Loaded config for SQL Server target '%s' (%s)", app_cfg.sql_server.name, app_cfg.sql_server.type)

    run_startup_checks(app_cfg)

    scheduler = build_scheduler(app_cfg)
    logger.info("Starting scheduler...")
    scheduler.start()


if __name__ == "__main__":
    main()

