from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.analysis import ModelVersion


async def activate_model_version(
    session: AsyncSession,
    *,
    name: str,
    version: str,
    task: str,
    artifact_uri: str | None = None,
    description: str | None = None,
    metrics: dict[str, Any] | None = None,
) -> ModelVersion:
    """Register (or find) a model version and make it the only active one for its task."""

    async def find() -> ModelVersion | None:
        stmt = select(ModelVersion).where(ModelVersion.name == name, ModelVersion.version == version)
        return (await session.scalars(stmt)).one_or_none()

    mv = await find()
    if mv is None:
        mv = ModelVersion(
            name=name, version=version, task=task, artifact_uri=artifact_uri,
            description=description, metrics=metrics or {}, is_active=True,
        )  # fmt: skip
        try:
            async with session.begin_nested():
                session.add(mv)
                await session.flush()
        except IntegrityError:  # another worker registered it first
            mv = await find()
            assert mv is not None
    mv.is_active = True
    await session.execute(
        update(ModelVersion)
        .where(ModelVersion.task == task, ModelVersion.id != mv.id)
        .values(is_active=False)
    )
    await session.flush()
    return mv
