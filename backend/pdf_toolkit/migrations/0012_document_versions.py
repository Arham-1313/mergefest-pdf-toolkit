import django
import django.db.models.deletion
from django.db import migrations, models


def check_constraint(condition, name):
    # Django 5.1 renamed CheckConstraint(check=...) to condition=. CI runs 4.1 too.
    if django.VERSION >= (5, 1):
        return models.CheckConstraint(condition=condition, name=name)
    return models.CheckConstraint(check=condition, name=name)


class Migration(migrations.Migration):

    dependencies = [
        ('pdf_toolkit', '0011_search_line_break_indexes'),
    ]

    operations = [
        migrations.AddField(
            model_name='document',
            name='link_kind',
            field=models.CharField(blank=True, choices=[('duplicate', 'Duplicate'), ('revision', 'Revision')], max_length=16),
        ),
        migrations.AddField(
            model_name='document',
            name='link_source',
            field=models.CharField(blank=True, choices=[('auto', 'Found automatically'), ('inherited', 'Kept when a version was deleted'), ('admin', 'Set by an admin')], editable=False, max_length=16),
        ),
        migrations.AddField(
            model_name='document',
            name='replaced_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='replaces', to='pdf_toolkit.document'),
        ),
        migrations.AddField(
            model_name='document',
            name='signature',
            field=models.BinaryField(blank=True, default=bytes),
        ),
        migrations.AddField(
            model_name='document',
            name='text_sha256',
            field=models.CharField(blank=True, db_index=True, editable=False, max_length=64),
        ),
        migrations.AlterField(
            model_name='document',
            name='file_sha256',
            field=models.CharField(blank=True, db_index=True, max_length=64, verbose_name='SHA-256 of the indexed file'),
        ),
        migrations.CreateModel(
            name='DocumentBand',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('key', models.BigIntegerField()),
                ('document', models.ForeignKey(db_index=False, on_delete=django.db.models.deletion.CASCADE, related_name='bands', to='pdf_toolkit.document')),
            ],
            options={
                'indexes': [models.Index(fields=['key', '-document'], name='pdf_toolkit_band_lookup')],
                'constraints': [models.UniqueConstraint(fields=('document', 'key'), name='pdf_toolkit_unique_band')],
            },
        ),
        migrations.CreateModel(
            name='DocumentPair',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('possible', 'To check'), ('different', 'Not the same notice')], default='possible', max_length=16)),
                ('newer_is_second', models.BooleanField(default=True, editable=False)),
                ('link_kind', models.CharField(blank=True, choices=[('duplicate', 'Duplicate'), ('revision', 'Revision')], max_length=16)),
                ('similarity', models.FloatField(blank=True, null=True)),
                ('reason', models.CharField(blank=True, max_length=255)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('first', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='pdf_toolkit.document')),
                ('second', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='pdf_toolkit.document')),
            ],
            options={
                'verbose_name': 'possible duplicate',
                'ordering': ['-created_at', '-id'],
                'constraints': [models.UniqueConstraint(fields=('first', 'second'), name='pdf_toolkit_unique_pair'), check_constraint(models.Q(('first__lt', models.F('second'))), 'pdf_toolkit_pair_in_id_order')],
            },
        ),
    ]
