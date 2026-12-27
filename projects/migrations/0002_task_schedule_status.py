import django.db.models.deletion
from django.db import migrations, models


def migrate_old_status(apps, schema_editor):
    Task = apps.get_model("projects", "Task")
    for task in Task.objects.all():
        changed = []
        if task.status == "DONE":
            task.completed_at = task.updated_at
            changed.append("completed_at")
        if task.status == "ARCHIVED":
            task.archived = True
            changed.append("archived")
        if changed:
            task.save(update_fields=changed)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("projects", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="start_date",
            field=models.DateField(
                blank=True, null=True, verbose_name="Start date"
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="due_date",
            field=models.DateField(
                blank=True, null=True, verbose_name="Due date"
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="estimated_hours",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=10, null=True,
                verbose_name="Estimated hours",
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="completed_at",
            field=models.DateTimeField(
                blank=True, null=True, verbose_name="Completed at"
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="completed_by",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="completed_tasks", to="core.employee",
                verbose_name="Completed by",
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="archived",
            field=models.BooleanField(default=False, verbose_name="Archived"),
        ),
        migrations.RunPython(
            migrate_old_status, migrations.RunPython.noop
        ),
        migrations.RemoveField(
            model_name="task",
            name="status",
        ),
    ]
