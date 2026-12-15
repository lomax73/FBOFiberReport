from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models


def round_to_two_decimals(apps, schema_editor):
    """Le misure inserite con 3 decimali (migrazione 0010) vengono arrotondate
    a 2, altrimenti il form le rifiuterebbe al successivo salvataggio."""
    FiberMeasurement = apps.get_model('collaudi', 'FiberMeasurement')
    for m in FiberMeasurement.objects.exclude(measured_db__isnull=True):
        rounded = m.measured_db.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if rounded != m.measured_db:
            m.measured_db = rounded
            m.save(update_fields=['measured_db'])


class Migration(migrations.Migration):

    dependencies = [
        ('collaudi', '0010_measured_3_decimals_and_strand_attachments'),
    ]

    operations = [
        migrations.RunPython(round_to_two_decimals, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='fibermeasurement',
            name='measured_db',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, verbose_name='Attenuazione misurata (dB)'),
        ),
    ]
