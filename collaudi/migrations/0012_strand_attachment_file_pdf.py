import collaudi.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('collaudi', '0011_measured_back_to_2_decimals'),
    ]

    operations = [
        migrations.RenameField(
            model_name='fiberstrandattachment',
            old_name='image',
            new_name='file',
        ),
        migrations.AlterField(
            model_name='fiberstrandattachment',
            name='file',
            field=models.FileField(
                upload_to='strand_attachments/',
                validators=[collaudi.models.validate_attachment],
                verbose_name='File',
            ),
        ),
    ]
