from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0009_alter_infrastructure_unique_together_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='Application',
            fields=[
                ('id', models.CharField(max_length=255, primary_key=True, serialize=False)),
                ('infrastructure_id', models.CharField(db_index=True, max_length=255)),
                ('name', models.CharField(max_length=255)),
                ('user_id', models.CharField(max_length=255)),
            ],
            options={
                'db_table': 'applications',
            },
        ),
    ]
