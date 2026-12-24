from alembic import context
from app.db import Base, maintenance_engine

def run(conn):
    context.configure(connection=conn, target_metadata=Base.metadata, transactional_ddl=True, render_as_batch=conn.dialect.name == "sqlite")
    with context.begin_transaction():
        context.run_migrations()

connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    with maintenance_engine().begin() as conn:
        run(conn)
