# Slice A: skills move core -> team. State-only deletes; the
# core_* tables now belong to team models (see team 0001).

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_skills"),
        ("team", "0001_skills_from_core"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name="EmployeeSkill"),
                migrations.DeleteModel(name="Skill"),
                migrations.DeleteModel(name="SkillCategory"),
            ],
        ),
    ]
