# Migrations

Go/golang-migrate owns the schema — this is the **only** place DDL runs.
Python (worker/) reads and writes these tables via handwritten SQLAlchemy Core
table defs or plain asyncpg queries; it never runs Alembic or any other
migration tool against this database. Two migration tools on one schema is
the fastest way to corrupt it.

```
migrate -path gateway/migrations -database "$DATABASE_URL" up
migrate -path gateway/migrations -database "$DATABASE_URL" down 1
migrate create -ext sql -dir gateway/migrations -seq <name>
```
