from __future__ import annotations

import argparse
import asyncio
import getpass

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.academic import AcademicProgram, AcademicYear, Semester
from app.services.auth_service import create_or_promote_admin, ensure_default_university


async def _seed_admin(email: str, password: str, full_name: str) -> None:
    async with AsyncSessionLocal() as db:
        user = await create_or_promote_admin(
            db, email=email, password=password, full_name=full_name
        )
        print(f"Admin ready: {user.email} (id={user.id}, roles={[r.role for r in user.roles]})")


async def _seed_demo_hierarchy() -> None:
    async with AsyncSessionLocal() as db:
        uni = await ensure_default_university(db)
        program = await db.scalar(
            select(AcademicProgram).where(
                AcademicProgram.university_id == uni.id, AcademicProgram.code == "BTECH-CSE"
            )
        )
        if program is None:
            program = AcademicProgram(
                university_id=uni.id,
                name="B.Tech Computer Science and Engineering",
                code="BTECH-CSE",
                degree_type="B.Tech",
                duration_years=4,
            )
            db.add(program)
            await db.flush()

        year = await db.scalar(
            select(AcademicYear).where(
                AcademicYear.university_id == uni.id, AcademicYear.label == "2026-27"
            )
        )
        if year is None:
            year = AcademicYear(
                university_id=uni.id,
                label="2026-27",
                is_current=True,
            )
            db.add(year)
            await db.flush()

        sem = await db.scalar(
            select(Semester).where(
                Semester.program_id == program.id,
                Semester.academic_year_id == year.id,
                Semester.number == 5,
            )
        )
        if sem is None:
            sem = Semester(
                program_id=program.id,
                academic_year_id=year.id,
                number=5,
                label="Semester 5",
            )
            db.add(sem)

        await db.commit()
        print(
            f"Seeded university '{uni.name}', program '{program.code}', "
            f"year '{year.label}', semester 5."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="StudyOS administrative CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    admin_parser = subparsers.add_parser("seed-admin", help="Create or promote an admin user")
    admin_parser.add_argument("--email", required=True)
    admin_parser.add_argument("--name", required=True)
    admin_parser.add_argument("--password", required=False)

    subparsers.add_parser("seed-demo-hierarchy", help="Seed default program, year, and semester")

    args = parser.parse_args()
    if args.command == "seed-admin":
        password = args.password or getpass.getpass("Admin password: ")
        asyncio.run(_seed_admin(args.email, password, args.name))
    elif args.command == "seed-demo-hierarchy":
        asyncio.run(_seed_demo_hierarchy())


if __name__ == "__main__":
    main()
