"""What the shared recorder needs to know about Distill."""
from distill import config
from distill.models import DistillDatabase
from distill.scripts import live_record as live  # make_audio --deploy records straight from the live site

DEFAULT_DB = config.DATABASE_PATH
MODES = ('summary',)
open_db = DistillDatabase


def books(db) -> list:
    return db.list_books()
