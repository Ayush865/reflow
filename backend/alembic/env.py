from alembic import context

from reflow.persistence.db import make_engine
from reflow.persistence.models import Base
from reflow.settings import get_settings

with make_engine(get_settings().database_url).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
