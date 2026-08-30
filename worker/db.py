"""Thin psycopg3 connection helper. Reads and writes the same tables Go's
migrations own (gateway/migrations) — this file never runs DDL."""

import os

import psycopg


def get_conn() -> psycopg.Connection:
    return psycopg.connect(os.environ["DATABASE_URL"])
