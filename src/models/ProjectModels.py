from .BaseDataModel import BaseDataModel
from .db_schemes import Project
from .enums.DataBaseEnum import DataBaseEnum
from sqlalchemy.future import select
from sqlalchemy import func, text
from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

class ProjectModel(BaseDataModel):

    def __init__(self, db_client: object):
        super().__init__(db_client=db_client)
        self.db_client = self.db_client

    @classmethod
    async def create_instance(cls, db_client: object):
        instance = cls(db_client)
        return instance

    async def create_project(self, project: Project):
        async with self.db_client() as session:
            async with session.begin():
                session.add(project)
            await session.commit()
            await session.refresh(project)
        return project

    async def get_project_or_create_one(self, project_id: int):
        async with self.db_client() as session:
            async with session.begin():
                project = await session.get(Project, project_id)
                if project is not None:
                    return project
                if session.get_bind().dialect.name == "sqlite" and await session.scalar(
                    text("SELECT 1 FROM retired_projects WHERE project_id=:id"), {"id": project_id}
                ):
                    raise HTTPException(404, "Project deleted")
                insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
                stmt = insert(Project).values(project_id=project_id).on_conflict_do_nothing(
                    index_elements=[Project.project_id]
                )
                await session.execute(stmt)
                return await session.get(Project, project_id)
                    
    async def get_all_projects(self, page: int=1, page_size: int=10):

        async with self.db_client() as session:
            async with session.begin():

                total_documents = await session.execute(select(
                    func.count( Project.project_id )
                ))

                total_documents = total_documents.scalar_one()

                total_pages = total_documents // page_size
                if total_documents % page_size > 0:
                    total_pages += 1

                query = select(Project).order_by(Project.project_id).offset((page - 1) * page_size).limit(page_size)
                projects = (await session.scalars(query)).all()

                return projects, total_pages
