# Slice A: skills move core -> team. State-only; tables keep
# their core_* names, production data untouched.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_skills"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name="SkillCategory",
                    fields=[
                        ("id", models.BigAutoField(
                            auto_created=True, primary_key=True,
                            serialize=False, verbose_name="ID")),
                        ("name", models.CharField(
                            max_length=120, unique=True,
                            verbose_name="Name")),
                        ("sort_order", models.PositiveIntegerField(
                            default=0, verbose_name="Sort order")),
                        ("active", models.BooleanField(
                            default=True, verbose_name="Active")),
                        ("created_at", models.DateTimeField(
                            auto_now_add=True)),
                        ("updated_at", models.DateTimeField(
                            auto_now=True)),
                    ],
                    options={
                        "verbose_name": "Skill category",
                        "verbose_name_plural": "Skill categories",
                        "ordering": ["sort_order", "name"],
                        "db_table": "core_skillcategory",
                    },
                ),
                migrations.CreateModel(
                    name="Skill",
                    fields=[
                        ("id", models.BigAutoField(
                            auto_created=True, primary_key=True,
                            serialize=False, verbose_name="ID")),
                        ("name", models.CharField(
                            max_length=160, verbose_name="Name")),
                        ("description", models.CharField(
                            blank=True, max_length=300,
                            verbose_name="Description")),
                        ("active", models.BooleanField(
                            default=True, verbose_name="Active")),
                        ("created_at", models.DateTimeField(
                            auto_now_add=True)),
                        ("updated_at", models.DateTimeField(
                            auto_now=True)),
                        ("category", models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name="skills",
                            to="team.skillcategory",
                            verbose_name="Category")),
                    ],
                    options={
                        "verbose_name": "Skill",
                        "verbose_name_plural": "Skills",
                        "ordering": [
                            "category__sort_order", "category__name",
                            "name",
                        ],
                        "db_table": "core_skill",
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("category", "name"),
                                name="unique_skill_name_per_category",
                            )
                        ],
                    },
                ),
                migrations.CreateModel(
                    name="EmployeeSkill",
                    fields=[
                        ("id", models.BigAutoField(
                            auto_created=True, primary_key=True,
                            serialize=False, verbose_name="ID")),
                        ("score", models.PositiveSmallIntegerField(
                            choices=[
                                (1, "1 · Beginner"), (2, "2 · Basic"),
                                (3, "3 · Intermediate"),
                                (4, "4 · Advanced"), (5, "5 · Expert"),
                            ],
                            verbose_name="Score")),
                        ("note", models.CharField(
                            blank=True, max_length=300,
                            verbose_name="Note")),
                        ("created_at", models.DateTimeField(
                            auto_now_add=True)),
                        ("updated_at", models.DateTimeField(
                            auto_now=True)),
                        ("assessed_by", models.ForeignKey(
                            blank=True, null=True,
                            on_delete=django.db.models.deletion.SET_NULL,
                            related_name="skill_assessments",
                            to="core.employee",
                            verbose_name="Assessed by")),
                        ("employee", models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name="employee_skills",
                            to="core.employee",
                            verbose_name="Employee")),
                        ("skill", models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name="employee_skills",
                            to="team.skill", verbose_name="Skill")),
                    ],
                    options={
                        "verbose_name": "Employee skill",
                        "verbose_name_plural": "Employee skills",
                        "ordering": ["-score", "skill__name"],
                        "db_table": "core_employeeskill",
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("employee", "skill"),
                                name="unique_employee_skill",
                            ),
                            models.CheckConstraint(
                                condition=models.Q(
                                    ("score__gte", 1),
                                    ("score__lte", 5),
                                ),
                                name="employee_skill_score_1_to_5",
                            ),
                        ],
                    },
                ),
            ],
        ),
    ]
