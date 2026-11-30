"""What the shared recorder needs to know about Distill."""
from distill import config
from distill.models import DistillDatabase
from distill.scripts.deploy_db import deploy_db, load_settings
from distill.scripts.pull_db import pull_db

DEFAULT_DB = config.DATABASE_PATH
MODES = ('summary',)
open_db = DistillDatabase


def books(db) -> list:
    return db.list_books()


def prepare(db_path, config_path, slugs) -> list:
    """Before a deployed recording: the live text of `slugs` (None: every live book), so the
    audio matches what readers see. Returns the live slugs: the local DB is only staging."""
    return pull_db(db_path, load_settings(config_path), slugs=slugs)['live']


def deploy(db_path, config_path) -> None:
    deploy_db(db_path, load_settings(config_path))
