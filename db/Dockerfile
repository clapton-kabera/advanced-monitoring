# Postgres with the schema + seed data baked in.
# Baking (instead of bind-mounting init.sql) lets the exact same image run on
# ECS Fargate, which has no host folders to mount.
FROM postgres:16-alpine
COPY init.sql /docker-entrypoint-initdb.d/init.sql
