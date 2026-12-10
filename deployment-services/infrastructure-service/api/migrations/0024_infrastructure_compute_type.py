from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0023_backfill_dns_label'),
    ]

    operations = [
        migrations.AddField(
            model_name='infrastructure',
            name='compute_type',
            field=models.CharField(choices=[('ecs_fargate', 'Ecs Fargate'), ('eks', 'Eks')], default='ecs_fargate', max_length=30),
        ),
    ]
