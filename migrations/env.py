"""Alembic environment. The URL comes from CADENCE_DATABASE_URL unless set by the caller."""

from alembic import context
from sqlalchemy import engine_from_config, pool

from cadence.store.tables import Base

config = context.config
if config.get_main_option("sqlalchemy.url") in (None, "", "sqlite:///data/cadence.db"):
    from cadence.settings import Settings

    config.set_main_option("sqlalchemy.url", Settings().database_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
