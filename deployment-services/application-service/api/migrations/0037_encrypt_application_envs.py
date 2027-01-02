from django.db import migrations

import api.fields


def encrypt_existing_envs(apps, schema_editor):
    from api.fields import multifernet

    Application = apps.get_model("api", "Application")
    table = Application._meta.db_table
    fernet = multifernet()
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"SELECT id, envs FROM {table} WHERE envs IS NOT NULL")
        rows = cursor.fetchall()
        for row_id, raw_json_text in rows:
            token = fernet.encrypt(raw_json_text.encode("utf-8"))
            cursor.execute(f"UPDATE {table} SET envs = %s WHERE id = %s", [token.decode("ascii"), row_id])


def decrypt_existing_envs(apps, schema_editor):
    from api.fields import multifernet

    Application = apps.get_model("api", "Application")
    table = Application._meta.db_table
    fernet = multifernet()
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(f"SELECT id, envs FROM {table} WHERE envs IS NOT NULL")
        rows = cursor.fetchall()
        for row_id, ciphertext in rows:
            payload = fernet.decrypt(ciphertext.encode("ascii"))
            cursor.execute(f"UPDATE {table} SET envs = %s WHERE id = %s", [payload.decode("utf-8"), row_id])


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0036_infrastructure_exited_at"),
    ]

    operations = [
        migrations.AlterField(
            model_name="application",
            name="envs",
            field=api.fields.EncryptedJSONField(blank=True, default=dict, null=True),
        ),
        migrations.RunPython(encrypt_existing_envs, decrypt_existing_envs),
    ]
