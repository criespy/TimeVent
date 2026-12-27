from django.db import migrations, models


def rename_default_app_name(apps, schema_editor):
    """Rows still on the old default get the new default name;
    a customised app name is left untouched."""
    WorkspaceSettings = apps.get_model("core", "WorkspaceSettings")
    WorkspaceSettings.objects.filter(app_name="TimeVent").update(
        app_name="expertpath.id TimeVent"
    )


def restore_old_default_app_name(apps, schema_editor):
    WorkspaceSettings = apps.get_model("core", "WorkspaceSettings")
    WorkspaceSettings.objects.filter(
        app_name="expertpath.id TimeVent"
    ).update(app_name="TimeVent")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_workspacesettings_approval_effective_from"),
    ]

    operations = [
        migrations.AlterField(
            model_name="workspacesettings",
            name="app_name",
            field=models.CharField(
                default="expertpath.id TimeVent",
                max_length=100,
                verbose_name="App name",
            ),
        ),
        migrations.RunPython(
            rename_default_app_name, restore_old_default_app_name
        ),
    ]
