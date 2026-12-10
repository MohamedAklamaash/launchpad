import json

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from api.fields import encrypt_value, looks_like_json_quoted_token, multifernet
from api.models.application import Application

BATCH_SIZE = 500


class Command(BaseCommand):
    help = "Repair Application.envs rows corrupted by an old/new code deploy overlap"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report counts without writing anything")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        if not settings.APP_ENVS_ENCRYPTION_KEYS:
            raise CommandError("APP_ENVS_ENCRYPTION_KEYS is not configured")
        multi = multifernet()

        table = Application._meta.db_table
        ok = json_quoted = plaintext = empty = unrepairable = changed_concurrently = total = 0
        after_id = None

        while True:
            rows = self._fetch_batch(table, after_id)
            if not rows:
                break
            for row_id, raw in rows:
                total += 1
                after_id = row_id
                if raw is None:
                    empty += 1
                    continue

                shape = self._classify(raw, multi)
                if shape == "ok":
                    ok += 1
                    continue
                if shape == "unrepairable":
                    unrepairable += 1
                    self.stderr.write(
                        f"application {row_id}: envs is neither valid ciphertext, a "
                        "JSON-quoted token, nor plain JSON — left untouched"
                    )
                    continue

                outcome = self._repair_one(table, row_id, raw, shape, multi, dry_run)
                if outcome == "changed_concurrently":
                    changed_concurrently += 1
                elif shape == "json_quoted":
                    json_quoted += 1
                else:
                    plaintext += 1

        prefix = "[dry-run] " if dry_run else ""
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}ok={ok} json_quoted_repaired={json_quoted} plaintext_repaired={plaintext} "
            f"empty={empty} unrepairable={unrepairable} changed_concurrently={changed_concurrently} "
            f"total={total}"
        ))
        if changed_concurrently and not dry_run:
            self.stdout.write(self.style.WARNING(
                f"{changed_concurrently} row(s) were modified between read and write — "
                "re-run this command to pick them up."
            ))

    def _fetch_batch(self, table, after_id):
        with connection.cursor() as cursor:
            if after_id is None:
                cursor.execute(f"SELECT id, envs FROM {table} ORDER BY id LIMIT %s", [BATCH_SIZE])
            else:
                cursor.execute(
                    f"SELECT id, envs FROM {table} WHERE id > %s ORDER BY id LIMIT %s",
                    [after_id, BATCH_SIZE],
                )
            return cursor.fetchall()

    def _classify(self, raw, multi) -> str:
        if isinstance(raw, str) and looks_like_json_quoted_token(raw, multi):
            return "json_quoted"

        token = raw.encode("ascii") if isinstance(raw, str) else raw
        try:
            multi.decrypt(token)
            return "ok"
        except InvalidToken:
            pass

        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return "unrepairable"

        if isinstance(parsed, dict):
            return "plaintext"
        return "unrepairable"

    def _repair_one(self, table, row_id, raw, shape, multi, dry_run: bool) -> str:
        if shape == "json_quoted":
            inner = json.loads(raw)
            new_raw = multi.rotate(inner.encode("ascii")).decode("ascii")
        else:
            new_raw = encrypt_value(json.loads(raw))

        if dry_run:
            return "repaired"

        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {table} SET envs = %s WHERE id = %s AND envs = %s",
                [new_raw, row_id, raw],
            )
            if cursor.rowcount == 0:
                return "changed_concurrently"
        return "repaired"
